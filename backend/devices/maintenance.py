"""Versioned maintenance coordination. Pending plans never occupy a GPU."""
from datetime import datetime, timedelta
from types import SimpleNamespace
from time import sleep

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, connection, transaction
from django.db.models import F, Q
from django.utils.timezone import now

from . import intake, maintenance_preview, reservations
from .application import parse_request_id, same_payload
from .availability import period_data, current_use_at, effective_issue_at, valid_hold_at, overlap_data, overlapping_period
from .models import (Device, DeviceIssue, Reservation, ClaimHold, DeviceUse, MaintenancePlan,
    MaintenanceVersion, MaintenanceAdjustment, MaintenanceDecision, MaintenanceDecisionHistory,
    MaintenanceActivation, MaintenanceFeedback)
from .search import parse_memory


class CoordinationError(ValueError):
    def __init__(self, code, message, status=409, **fields):
        self.code, self.status = code, status
        self.result = {"code": code, "message": message, **fields}
        super().__init__(message)


def fail(code, message, status=409, **fields):
    raise CoordinationError(code, message, status, **fields)


def identity(actor, role):
    if not actor.is_active or not actor.groups.filter(name=role).exists():
        fail("FORBIDDEN", "当前账号已无操作资格", 403)


def request_uuid(payload):
    value = parse_request_id(payload.get("request_id"))
    if value is None:
        fail("INVALID_INPUT", "请提供有效请求编号（UUID）", 400)
    return value


def expected_number(payload, field="expected_version", allow_zero=False):
    value = payload.get(field)
    if type(value) is not int or value < (0 if allow_zero else 1) or value > 9_223_372_036_854_775_807:
        fail("INVALID_INPUT", "请提供有效版本或意见序号", 400)
    return value


def device_snapshot(device):
    return {"id": device.pk, "server": device.server.name, "gpu_identifier": device.gpu_identifier,
            "model": device.model, "memory_gb": device.memory_gb}


def parse_content(payload):
    raw = {k: v for k, v in payload.items() if k in maintenance_preview.FIELDS}
    adjustments = raw.get("adjustments", [])
    if isinstance(adjustments, list):
        raw["adjustments"] = [{k: v for k, v in row.items() if k != "min_memory_gb"}
                              if isinstance(row, dict) else row for row in adjustments]
    return maintenance_preview.validate(raw)


def save_plan(payload, actor_id, plan_id=None):
    request_id = request_uuid(payload)
    device_id, start, end, reason, parsed = parse_content(payload)
    for row in payload.get("adjustments", []):
        if row.keys() - {"reservation_id", "device_id", "start_at", "end_at", "min_memory_gb"}:
            fail("INVALID_INPUT", "拟调整包含不支持的字段", 400)
    expected = expected_number(payload) if plan_id else None
    # Save does not reserve anything; GPU/account locks only protect authoritative
    # before snapshots and identity while the immutable version is constructed.
    while True:
        seeds = list(Reservation.objects.filter(pk__in=[r[0] for r in parsed]).values("id", "device_id", "user_id"))
        gpu_ids = {device_id, *(r[1] for r in parsed), *(r["device_id"] for r in seeds)}
        with transaction.atomic():
            devices = reservations.lock_devices(gpu_ids)
            users = {u.pk: u for u in get_user_model().objects.filter(
                pk__in={actor_id, *(r["user_id"] for r in seeds)}).order_by("pk").select_for_update(no_key=True)}
            identity(users[actor_id], "admin")
            previous = MaintenanceVersion.objects.filter(author_id=actor_id, request_id=request_id).first()
            if previous is not None:
                if (not same_payload(previous.original_payload, payload)
                        or plan_id is not None and previous.plan_id != plan_id
                        or plan_id is None and previous.number != 1):
                    fail("REQUEST_ID_ALREADY_USED", "该请求编号已用于其他内容")
                return previous.plan_id
            plan = MaintenancePlan.objects.select_for_update().get(pk=plan_id) if plan_id else None
            if plan and plan.issue_id:
                fail("PLAN_ALREADY_ACTIVE", "维护已经生效，无法改版")
            if plan and plan.current_version != expected:
                fail("STALE_VERSION", "方案已有新版，请核对后明确重新提交")
            originals = {r.pk: r for r in Reservation.objects.filter(pk__in=[r[0] for r in parsed])
                         .order_by("pk").select_for_update(no_key=True, of=("self",)).select_related("device__server", "scheduledapplication")}
            if any(r.device_id not in gpu_ids or r.user_id not in users for r in originals.values()):
                continue
            if device_id not in devices:
                raise Device.DoesNotExist()
            snapshots = []
            for index, (rid, target, after_start, after_end) in enumerate(parsed):
                record = originals.get(rid)
                if record is None or record.device_id != device_id or record.status != Reservation.Status.CONFIRMED:
                    fail("RESERVATION_NOT_FOUND", "找不到本卡已确认原预约", 404)
                if target not in devices:
                    raise Device.DoesNotExist()
                original_min = reservations.reservation_minimum(record)
                supplied = payload["adjustments"][index].get("min_memory_gb")
                minimum = parse_memory(supplied) if supplied is not None else original_min
                if minimum is None:
                    fail("INVALID_INPUT", "原最低显存缺失，请补填并提交成员确认", 400,
                         field_errors={f"adjustments.{index}.min_memory_gb": "请补填原最低显存"})
                if original_min is not None and minimum != original_min:
                    fail("INVALID_INPUT", "须沿用原申请最低显存，仅缺失时可补填", 400)
                before = {"device": device_snapshot(record.device), "version": record.version,
                          "status": record.status, "min_memory_gb": format(original_min, "f") if original_min else None,
                          **period_data(record.start_at, record.end_at)}
                after = {"device": device_snapshot(devices[target]), "min_memory_gb": format(minimum, "f"),
                         **period_data(after_start, after_end)}
                changed = (record.device_id, record.start_at, record.end_at) != (target, after_start, after_end)
                # A supplied missing minimum is also a material member-approved change.
                changed = changed or minimum != original_min
                snapshots.append((record, before, after, changed))
            if plan is None:
                plan = MaintenancePlan.objects.create(created_by_id=actor_id, created_at=now())
            else:
                plan.current_version += 1
                plan.save(update_fields=["current_version"])
            version = MaintenanceVersion.objects.create(plan=plan, number=plan.current_version, author_id=actor_id,
                request_id=request_id, original_payload=payload, created_at=now(), device_id=device_id,
                start_at=start, end_at=end, reason=reason)
            for record, before, after, changed in snapshots:
                MaintenanceAdjustment.objects.create(version=version, reservation=record, owner_id=record.user_id,
                    original_version=record.version, before=before, after=after, requires_confirmation=changed)
            MaintenanceDecision.objects.bulk_create([MaintenanceDecision(version=version, member_id=uid)
                for uid in sorted({r.user_id for r, _, _, changed in snapshots if changed})])
            return plan.pk


def version_data(version, member_id=None):
    changes = version.adjustments.all().order_by("pk")
    if member_id is not None:
        changes = changes.filter(owner_id=member_id)
    data = {"version": version.number, "device": device_snapshot(version.device),
        **period_data(version.start_at, version.end_at), "reason": version.reason,
        "created_at": version.created_at.isoformat(), "adjustments": [
            {"reservation_id": r.reservation_id, "owner_id": r.owner_id, "original_version": r.original_version,
             "before": r.before, "after": r.after, "requires_confirmation": r.requires_confirmation} for r in changes]}
    decisions = version.decisions.order_by("member_id")
    if member_id is not None:
        decisions = decisions.filter(member_id=member_id)
    data["decisions"] = [{"member_id": d.member_id, "decision": d.decision, "decision_revision": d.revision}
                         for d in decisions]
    return data


def plan_data(plan, member_id=None, history=False):
    version = plan.versions.select_related("device__server").get(number=plan.current_version)
    if member_id is not None and not version.decisions.filter(member_id=member_id).exists():
        fail("PLAN_NOT_FOUND", "找不到本人的维护确认", 404)
    visible_decisions = version.decisions.all() if member_id is None else version.decisions.filter(member_id=member_id)
    states = list(visible_decisions.values_list("decision", flat=True))
    state = "ACTIVE" if plan.issue_id else "DISPUTED" if "DISAGREE" in states else "PENDING" if "PENDING" in states else "READY"
    data = {"id": plan.pk, "status": state, "server_time": now().isoformat(), "current": version_data(version, member_id),
            "issue_id": plan.issue_id}
    if member_id is None:
        data["activation_result"] = plan.activation_result
        data["feedback"] = [{"checked_at": f.checked_at.isoformat(), "kind": f.kind, **f.result}
                            for f in version.feedback.order_by("pk")]
        if history:
            data["history"] = [version_data(v) for v in plan.versions.select_related("device__server").order_by("number")]
            data["decision_history"] = list(MaintenanceDecisionHistory.objects.filter(decision__version__plan=plan)
                .order_by("pk").values("decision__version__number", "decision__member_id", "revision", "value", "created_at"))
    return data


def decide(plan_id, payload, member_id):
    expected = expected_number(payload)
    revision = expected_number(payload, "decision_revision", True)
    value = payload.get("decision")
    if not isinstance(value, str) or value not in {"PENDING", "AGREE", "DISAGREE"}:
        fail("INVALID_INPUT", "请选择同意、不同意或撤回", 400)
    with transaction.atomic():
        member = get_user_model().objects.select_for_update(no_key=True).get(pk=member_id)
        identity(member, "member")
        plan = MaintenancePlan.objects.select_for_update().get(pk=plan_id)
        if plan.current_version != expected:
            fail("STALE_VERSION", "方案已有新版，请查看新版后重新提交")
        decision = MaintenanceDecision.objects.select_for_update().filter(
            version__plan=plan, version__number=expected, member_id=member_id).first()
        if decision is None:
            fail("PLAN_NOT_FOUND", "找不到本人的维护确认", 404)
        if plan.issue_id:
            fail("PLAN_ALREADY_ACTIVE", "维护已生效，不能修改意见")
        if decision.revision != revision:
            fail("STALE_DECISION", "本人意见已更新，请核对后重新提交")
        decision.revision += 1
        decision.decision = value
        decision.save(update_fields=["revision", "decision"])
        MaintenanceDecisionHistory.objects.create(decision=decision, revision=decision.revision, value=value, created_at=now())
    return plan_id


def due_feedback(version, checked_at):
    result = {"code": "MAINTENANCE_START_PASSED", "message": "拟开始已到，重新确认可执行时段"}
    MaintenanceFeedback.objects.get_or_create(version=version, kind="DUE", defaults={"checked_at": checked_at, "result": result})
    return result


def scan_due():
    checked_at = now()
    ids = list(MaintenanceVersion.objects.filter(start_at__lte=checked_at, plan__issue__isnull=True,
        number=F("plan__current_version")).exclude(pk__in=MaintenanceFeedback.objects.filter(
            kind="DUE").values("version_id")).values_list("plan_id", "pk"))
    for plan_id, version_id in ids:
        with transaction.atomic():
            plan = MaintenancePlan.objects.select_for_update(skip_locked=True).filter(pk=plan_id).first()
            if plan is None:
                continue
            version = MaintenanceVersion.objects.get(pk=version_id)
            if plan.issue_id is None and plan.current_version == version.number and version.start_at <= now():
                due_feedback(version, now())
    # Expired receipts remain discoverable, but can never be executed late.
    for attempt in MaintenanceActivation.objects.filter(result__isnull=True, deadline__lte=checked_at):
        with transaction.atomic():
            locked = MaintenanceActivation.objects.select_for_update(skip_locked=True).filter(pk=attempt.pk, result__isnull=True).first()
            if locked:
                version = locked.plan.versions.get(number=locked.expected_version)
                locked.result = ({"code": "MAINTENANCE_START_PASSED", "message": "拟开始已到，重新确认可执行时段"}
                    if version.start_at <= checked_at else
                    {"code": "ACTIVATION_TIMEOUT", "message": "生效请求处理超时，请核对方案后用新编号重提"})
                locked.result.update(request_id=str(locked.request_id), sequence=locked.entry_id,
                                     received_at=locked.received_at.isoformat())
                MaintenanceFeedback.objects.create(version=version, checked_at=checked_at, kind="ACTIVATION", result=locked.result)
                locked.save(update_fields=["result"])
    from .claims import scan_claims
    results = scan_claims(disruptions_only=True, clock=now)
    failed = [str(row["device_id"]) for row in results if row["code"] == "CLAIM_SETTLEMENT_FAILED"]
    if failed:
        raise DatabaseError("以下 GPU 维护到点结案失败，请重新补扫：" + "、".join(failed))
    return len(ids)


def activation_periods(version):
    periods = [(version.device_id, version.start_at, version.end_at)]
    changes = list(version.adjustments.all())
    originals = {record.pk: record for record in Reservation.objects.filter(
        pk__in=[change.reservation_id for change in changes]).only("id", "device_id", "start_at", "end_at")}
    for change in changes:
        for data in (change.before, change.after):
            periods.append((data["device"]["id"], datetime.fromisoformat(data["start_at"]), datetime.fromisoformat(data["end_at"])))
        current = originals.get(change.reservation_id)
        if current is None:
            raise Reservation.DoesNotExist()
        periods.append((current.device_id, current.start_at, current.end_at))
    return periods


def bound_activation_transaction(deadline):
    remaining = max(1, int((deadline - now()).total_seconds() * 1000))
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('statement_timeout', %s, true), set_config('transaction_timeout', %s, true)",
                       [str(remaining), str(remaining)])


def receive_activation(plan_id, payload, actor_id, received_at):
    rid = request_uuid(payload)
    expected = expected_number(payload)
    # A replay is a read of its original receipt, including long after expiry.
    # It must not wait for the global new-admission gate or get a 1ms old budget.
    old = MaintenanceActivation.objects.filter(actor_id=actor_id, request_id=rid).first()
    if old is not None:
        if old.plan_id != plan_id or not same_payload(old.original_payload, payload):
            fail("REQUEST_ID_ALREADY_USED", "该请求编号已用于其他生效内容")
        return old
    deadline = received_at + settings.APPLICATION_RECOVERY_WINDOW
    if deadline <= now():
        fail("ACTIVATION_TIMEOUT", "生效请求处理超时，请核对方案后用新编号重提")
    with transaction.atomic():
        bound_activation_transaction(deadline)
        intake.admission_lock()
        old = MaintenanceActivation.objects.filter(actor_id=actor_id, request_id=rid).first()
        if old:
            if old.plan_id != plan_id or not same_payload(old.original_payload, payload):
                fail("REQUEST_ID_ALREADY_USED", "该请求编号已用于其他生效内容")
            return old
        plan = MaintenancePlan.objects.get(pk=plan_id)
        if plan.current_version != expected:
            fail("STALE_VERSION", "方案已有新版，请核对后重新提交")
        version = plan.versions.get(number=expected)
        entry = intake.register(activation_periods(version), received_at)
        return MaintenanceActivation.objects.create(plan=plan, actor_id=actor_id, request_id=rid,
            expected_version=expected, original_payload=payload, entry=entry, received_at=received_at,
            deadline=deadline)


def batch_conflicts(version, changes, originals, checked_at):
    excluded = [c.reservation_id for c in changes if c.requires_confirmation]
    periods = [(None, version.device_id, None, version.start_at, version.end_at)]
    periods += [(c.reservation_id, c.after["device"]["id"], c.owner_id,
        datetime.fromisoformat(c.after["start_at"]), datetime.fromisoformat(c.after["end_at"]))
        for c in changes if c.requires_confirmation]
    conflicts = []
    for rid, device_id, owner, start, end in periods:
        target = Q(device_id=device_id)
        owned = Q(user_id=owner) if owner is not None else Q(pk__in=[])
        sources = [
            (DeviceIssue.objects.filter(target, effective_issue_at(checked_at)), "DEVICE_ISSUE"),
            (Reservation.objects.filter(target | owned, status="CONFIRMED").exclude(pk__in=excluded), "RESERVATION_OVERLAP"),
            (ClaimHold.objects.filter(target | owned, valid_hold_at(checked_at)), "HOLD_OVERLAP"),
            (DeviceUse.objects.filter(target | owned, current_use_at(checked_at)), "USE_OVERLAP"),
        ]
        for records, code in sources:
            for record in records.filter(overlapping_period(start, end)).order_by("pk"):
                conflicts.append({"code": record.kind if code == "DEVICE_ISSUE" else code,
                    "reservation_id": rid, "source": {"type": record._meta.model_name, "id": record.pk, "device_id": record.device_id},
                    "overlap": overlap_data(record, start, end)["overlap"]})
        # Every proposed interval also checks the complete final batch.
        for other_rid, other_device, other_owner, other_start, other_end in periods:
            if rid == other_rid or not (device_id == other_device or owner is not None and owner == other_owner):
                continue
            if start < other_end and end > other_start:
                conflicts.append({"code": "BATCH_OVERLAP", "reservation_id": rid,
                    "source": {"type": "proposed", "id": other_rid, "device_id": other_device},
                    "overlap": period_data(max(start, other_start), min(end, other_end))})
    return conflicts


def settle_activation(attempt):
    # Always rebuild the complete GPU/account lock set before entering the final
    # transaction, retrying from the beginning if an authoritative source moved.
    while True:
        version = MaintenanceVersion.objects.get(plan_id=attempt.plan_id, number=attempt.expected_version)
        changes = list(version.adjustments.all().order_by("reservation_id"))
        seeds = list(Reservation.objects.filter(pk__in=[c.reservation_id for c in changes]).values("pk", "device_id", "user_id"))
        gpu_ids = {version.device_id, *(c.after["device"]["id"] for c in changes), *(s["device_id"] for s in seeds)}
        account_ids = {attempt.actor_id, *(c.owner_id for c in changes), *(s["user_id"] for s in seeds)}
        with transaction.atomic():
            bound_activation_transaction(attempt.deadline)
            devices = reservations.lock_devices(gpu_ids)
            users = {u.pk: u for u in get_user_model().objects.filter(pk__in=account_ids).order_by("pk").select_for_update(no_key=True)}
            identity(users[attempt.actor_id], "admin")
            plan = MaintenancePlan.objects.select_for_update().get(pk=attempt.plan_id)
            locked = MaintenanceActivation.objects.select_for_update().get(pk=attempt.pk)
            if locked.result is not None:
                return locked.result
            if plan.current_version != attempt.expected_version:
                result = {"code": "STALE_VERSION", "message": "方案已有新版，请重新核对"}
            elif plan.issue_id:
                result = plan.activation_result
            else:
                result = None
            if result is not None:
                locked.result = {**result, "request_id": str(locked.request_id), "sequence": locked.entry_id,
                                 "received_at": locked.received_at.isoformat()}
                locked.save(update_fields=["result"])
                return locked.result
            originals = {r.pk: r for r in Reservation.objects.filter(pk__in=[c.reservation_id for c in changes])
                .order_by("pk").select_for_update(no_key=True, of=("self",)).select_related("scheduledapplication")}
            if any(r.device_id not in gpu_ids or r.user_id not in account_ids for r in originals.values()):
                continue
            decisions = list(version.decisions.order_by("member_id").select_for_update())
            checked_at = now()
            identity(users[attempt.actor_id], "admin")
            if version.start_at <= checked_at:
                result = due_feedback(version, checked_at)
            elif checked_at >= locked.deadline:
                result = {"code": "ACTIVATION_TIMEOUT", "message": "生效请求处理超时，请核对后重新提交"}
            elif intake.has_predecessor(locked.entry, checked_at):
                return None
            elif any(d.decision != "AGREE" for d in decisions):
                result = {"code": "CONFIRMATIONS_REQUIRED", "message": "当前版仍有待确认或争议意见"}
            elif attempt.actor_id in {c.owner_id for c in changes if c.requires_confirmation} and get_user_model().objects.filter(
                is_active=True, groups__name="admin").exclude(pk=attempt.actor_id).exists():
                result = {"code": "ADMIN_RECUSAL_REQUIRED", "message": "本人涉及调整，请转交其他管理员协调"}
            else:
                result = None
            if result is None:
                for c in changes:
                    if not c.requires_confirmation:
                        continue
                    r = originals[c.reservation_id]
                    start, end = datetime.fromisoformat(c.after["start_at"]), datetime.fromisoformat(c.after["end_at"])
                    minimum = parse_memory(c.after["min_memory_gb"])
                    original_min = reservations.reservation_minimum(r)
                    device = devices.get(c.after["device"]["id"])
                    duration = (end - start).total_seconds() / 60
                    if (r.version != c.original_version or r.user_id != c.owner_id or r.device_id != c.before["device"]["id"]
                            or r.start_at != datetime.fromisoformat(c.before["start_at"])
                            or r.end_at != datetime.fromisoformat(c.before["end_at"])):
                        result = {"code": "STALE_RESERVATION", "message": "原预约已变化，请保存新版并重新确认"}
                    elif r.status != "CONFIRMED" or r.started_at is not None or r.start_at <= checked_at:
                        result = {"code": "RESERVATION_NOT_EDITABLE", "message": "原预约已到点或开始，不能改排"}
                    elif start <= checked_at or start > locked.received_at + settings.APPLICATION_ADVANCE_WINDOW:
                        result = {"code": "INVALID_CHANGE_WINDOW", "message": "拟改开始须为未来且在生效请求收到起 7 天内"}
                    elif duration != int(duration) or not 1 <= duration <= settings.APPLICATION_MAX_DURATION_MINUTES:
                        result = {"code": "INVALID_CHANGE_DURATION", "message": "拟改时长须为 1–480 整数分钟"}
                    elif minimum is None or original_min is not None and minimum < original_min or device is None or device.memory_gb is None or device.memory_gb < minimum:
                        result = {"code": "INSUFFICIENT_MEMORY", "message": "目标 GPU 资料或最低显存不符合已确认方案"}
                    if result:
                        break
            if result is None:
                conflicts = batch_conflicts(version, changes, originals, checked_at)
                if conflicts:
                    result = {"code": "MAINTENANCE_CONFLICT", "message": "最新复检发现冲突，方案继续挂起", "conflicts": conflicts}
            if result is None:
                changed = []
                for c in changes:
                    if not c.requires_confirmation:
                        continue
                    proposed = SimpleNamespace(start_at=datetime.fromisoformat(c.after["start_at"]),
                        end_at=datetime.fromisoformat(c.after["end_at"]))
                    changed.append(reservations.confirm_change(proposed, devices[c.after["device"]["id"]],
                        originals[c.reservation_id], parse_memory(c.after["min_memory_gb"]), checked_at)["reservation"])
                # A late transaction cannot create a maintenance in the past.
                if now() >= version.start_at or now() >= locked.deadline:
                    raise LateActivation()
                issue = DeviceIssue.objects.create(device_id=version.device_id, kind="MAINTENANCE", status="ACTIVE",
                    start_at=version.start_at, end_at=version.end_at, detail=version.reason)
                result = {"code": "MAINTENANCE_ACTIVE", "message": "维护与整批改排已一起生效", "issue_id": issue.pk,
                    "version": version.number, "changed_reservations": changed, "activated_at": checked_at.isoformat()}
                plan.issue, plan.activation_result = issue, result
                plan.save(update_fields=["issue", "activation_result"])
            else:
                MaintenanceFeedback.objects.create(version=version, checked_at=checked_at, kind="ACTIVATION", result=result)
            locked.result = {**result, "request_id": str(locked.request_id), "sequence": locked.entry_id,
                             "received_at": locked.received_at.isoformat()}
            locked.save(update_fields=["result"])
            if result["code"] == "MAINTENANCE_ACTIVE" and (now() >= version.start_at or now() >= locked.deadline):
                raise LateActivation()
            return locked.result


class LateActivation(Exception):
    pass


def activate(plan_id, payload, actor_id, received_at):
    attempt = receive_activation(plan_id, payload, actor_id, received_at)
    while True:
        attempt.refresh_from_db()
        if attempt.result is not None:
            return attempt.result
        if now() >= attempt.deadline:
            scan_due()
            attempt.refresh_from_db()
            if attempt.result is not None:
                return attempt.result
            fail("ACTIVATION_TIMEOUT", "生效请求处理超时，请核对后重新提交")
        if intake.has_predecessor(attempt.entry):
            sleep(0.05)
            continue
        try:
            result = settle_activation(attempt)
        except LateActivation:
            # Shared reservation updates and issue creation were fully rolled back.
            continue
        if result is not None:
            return result
