"""Allocation-scoped intake, latest-fact confirmation and immutable settlement.

Slow work never owns business locks. Every final operation serializes on GPU,
account and local business rows. Other GPU arrangements are read under the
account lock, never locked in reverse GPU order.
"""
from datetime import UTC, datetime, timedelta
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import OperationalError, close_old_connections, connection, transaction
from django.db.models import Q
from django.utils.timezone import now

from .availability import REASON_MESSAGES, can_handoff, issue_end, overlapping_period, period_data, recorded_issues
from .models import (ClaimAllocation, ClaimConflictSuppression, ClaimHold, Device,
                     DeviceIssue, DeviceUse, DeviceWait, Reservation, WaitIssueImpact)
from .starts import active_member, usage_data


GATE, SECONDS, MICROS = 34100, 34101, 34102
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MESSAGES = {
    "CLAIMED": "已领取并登记开始，请自行启动服务器任务；通过『结束使用』登记释放",
    "CANCELLED": "已取消等待",
    "CLAIM_EXPIRED": "领取超时，等待已结束，名额已释放；需要时请重新加入等待",
    "CLAIM_PROCESSING_TIMEOUT": "领取处理已超时，已保留原顺序回到等待队列",
    "MAINTENANCE": "设备维护，领取资格已结束，保留原顺序及名额",
    "FAULT": "设备故障，领取资格已结束，保留原顺序及名额",
    "CLAIM_CONFLICT": "完整用卡时段存在冲突，已保留原顺序回到等待队列",
    "HANDOFF_BLOCKED": "设备暂无法交接，已保留原顺序回到等待队列",
    "CLAIM_CLOCK_CHANGED": "服务器时间暂不能确认领取时刻，已保留原顺序回到等待队列",
    "CLAIM_ELIGIBILITY_LOST": "账号已不具备领取资格，已保留原顺序回到等待队列",
}


def response(allocation):
    if allocation.result is not None:
        return (200 if allocation.outcome == "CLAIMED" else 409), allocation.result
    return 202, {"code": "CLAIM_PENDING", "allocation_id": allocation.pk,
                 "message": "领取处理中", "received_at": allocation.received_at.isoformat(),
                 "processing_deadline": allocation.processing_deadline.isoformat()}


def lock_ingress(allocation_id, *, received_at=None):
    # Three two-int keys make this domain independent of reservation starts and
    # request-identity locks. Publish gate and receive clock in one SQL statement.
    with connection.cursor() as cursor:
        cursor.execute("""/* claim_ingress */
            WITH gate AS MATERIALIZED (
                SELECT pg_advisory_xact_lock_shared(%s::integer, %s::integer)
            ), receipt AS MATERIALIZED (
                SELECT COALESCE(%s::timestamptz, clock_timestamp()) AS at FROM gate
            ), seconds AS MATERIALIZED (
                SELECT at, pg_advisory_xact_lock_shared(%s::integer,
                    FLOOR(EXTRACT(EPOCH FROM at))::integer) FROM receipt
            ) SELECT at, pg_advisory_xact_lock_shared(%s::integer,
                (EXTRACT(MICROSECONDS FROM at)::bigint %% 1000000)::integer) FROM seconds
            """, [GATE, allocation_id % 2147483647, received_at, SECONDS, MICROS])
        return cursor.fetchone()[0]


def ingress_clocks(allocation):
    with connection.cursor() as cursor:
        cursor.execute("""
            WITH locks AS MATERIALIZED (
                SELECT pid, classid, objid FROM pg_locks WHERE locktype='advisory'
                  AND objsubid=2 AND mode='ShareLock' AND granted
                  AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
            ) SELECT seconds.objid::bigint, micros.objid::bigint,
                clock_timestamp()-holder.query_start < %s::interval
            FROM locks gate
            LEFT JOIN locks seconds ON seconds.pid=gate.pid AND seconds.classid=%s::oid
            LEFT JOIN locks micros ON micros.pid=gate.pid AND micros.classid=%s::oid
            LEFT JOIN pg_stat_activity holder ON holder.pid=gate.pid
            WHERE gate.classid=%s::oid AND gate.objid=%s::oid
        """, [settings.CLAIM_PROCESSING, SECONDS, MICROS, GATE, allocation.pk % 2147483647])
        clocks = cursor.fetchall()
    receipts, publishing = [], False
    for seconds, micros, recent in clocks:
        if seconds is None or micros is None:
            if recent:
                publishing = True
            continue
        received = EPOCH + timedelta(seconds=seconds, microseconds=micros)
        if allocation.visible_at <= received < allocation.expires_at:
            receipts.append(received)
    return receipts, publishing


def timely_ingress(allocation, checked_at):
    receipts, publishing = ingress_clocks(allocation)
    return publishing or any(received <= checked_at < received + settings.CLAIM_PROCESSING for received in receipts)


def _lock(allocation_id, *, account_id=None, skip_locked=False):
    seed = ClaimAllocation.objects.select_related("wait").get(pk=allocation_id,
        **({"wait__user_id": account_id} if account_id is not None else {}))
    device = Device.objects.select_for_update(of=("self",), no_key=True, skip_locked=skip_locked).select_related(
        "server").filter(pk=seed.wait.device_id).first()
    if device is None:
        return None, None
    account = get_user_model().objects.select_for_update(no_key=True, skip_locked=skip_locked).filter(
        pk=seed.wait.user_id).first()
    if account is None:
        return None, None
    # Local rows only. The GPU lock protects conflicts against local writers.
    hold = ClaimHold.objects.select_for_update(no_key=True, skip_locked=skip_locked).filter(pk=seed.hold_id).first()
    waiting = DeviceWait.objects.select_for_update(skip_locked=skip_locked).filter(pk=seed.wait_id).first()
    allocation = ClaimAllocation.objects.select_for_update(skip_locked=skip_locked).filter(pk=seed.pk).first()
    if hold is None or waiting is None or allocation is None:
        return None, None
    allocation.wait, allocation.hold = waiting, hold
    waiting.device = device
    return account, allocation


def _rematch(device_id):
    # Callback reacquires the COMPLETE candidate account set after settlement
    # commits, rather than adding another account behind business-row locks.
    from .matching import MatchHandoff, refresh_handoff
    handoff, _ = MatchHandoff.objects.get_or_create(device_id=device_id,
        release_event=None, cancellation_event=None, application_event=None, wait_cancellation_event=None)
    return refresh_handoff(handoff.pk, nowait=True)


def _settle(allocation, outcome, checked_at, *, conflicts=None, usage=None, issue=None, rematch=True):
    if not allocation.active:
        return response(allocation)
    waiting = allocation.wait
    status = {"CLAIMED": "CLAIMED", "CANCELLED": "CANCELLED", "CLAIM_EXPIRED": "CLOSED",
              "MAINTENANCE": "AFFECTED", "FAULT": "AFFECTED"}.get(outcome, "WAITING")
    result = {"code": "CLAIM_CONFIRMED" if outcome == "CLAIMED" else "CLAIM_REJECTED",
              "allocation_id": allocation.pk, "outcome": outcome, "message": MESSAGES[outcome],
              "decided_at": checked_at.isoformat(), "wait_id": waiting.pk, "wait_status": status}
    if conflicts:
        result["conflicts"] = conflicts
    if usage is not None:
        result["usage"] = usage_data(usage, waiting.device)
    if issue is not None:
        WaitIssueImpact.objects.get_or_create(wait=waiting, issue=issue)
        result.update(issue_id=issue.pk, interrupted_at=max(issue.start_at, allocation.visible_at).isoformat())
    ClaimHold.objects.filter(pk=allocation.hold_id).exclude(status="CLOSED").update(status="CLOSED")
    DeviceWait.objects.filter(pk=waiting.pk).update(status=status)
    allocation.active, allocation.outcome, allocation.decided_at, allocation.result = False, outcome, checked_at, result
    allocation.save(update_fields=["active", "outcome", "decided_at", "result"])
    if rematch and status in {"WAITING", "CANCELLED", "CLOSED"}:
        transaction.on_commit(lambda: _rematch(waiting.device_id), robust=True)
    return response(allocation)


def allocation_issues(allocation):
    return recorded_issues(allocation.wait.device_id).filter(
        Q(end_at__isnull=True) | Q(end_at__gt=allocation.visible_at),
        Q(recovered_at__isnull=True) | Q(recovered_at__gt=allocation.visible_at),
    ).order_by("start_at", "pk")


def interruption(allocation, issues, checked_at):
    for issue in issues:
        start = max(issue.start_at, allocation.visible_at)
        end = issue_end(issue)
        deadline = (allocation.processing_deadline if allocation.received_at is not None
                    and allocation.received_at <= start else allocation.expires_at)
        if start <= checked_at and start < deadline and (end is None or start < end):
            return issue
    return None


def _advance(allocation, checked_at, *, clock=None):
    if not allocation.active:
        return response(allocation)
    # Cancellation chooses its actual decision only after the fact queries and
    # receipt adoption writes. Include scheduled active issues in that snapshot
    # so crossing their start while SQL runs still gives maintenance priority.
    issues = list(allocation_issues(allocation))
    receipts, publishing = ingress_clocks(allocation)
    earliest = min(receipts + ([allocation.received_at] if allocation.received_at is not None else []), default=None)
    # The GPU lock serializes adoption of the earliest already-published valid
    # receive clock. A retry cannot replace it, extend its bound or expire it.
    if earliest is not None and earliest != allocation.received_at:
        allocation.received_at = earliest
        allocation.processing_deadline = earliest + settings.CLAIM_PROCESSING
        allocation.save(update_fields=["received_at", "processing_deadline"])
        allocation.hold.status = "PROCESSING"
        allocation.hold.processing_started_at = earliest
        allocation.hold.processing_deadline_at = allocation.processing_deadline
        allocation.hold.save(update_fields=["status", "processing_started_at", "processing_deadline_at"])
        DeviceWait.objects.filter(pk=allocation.wait_id).update(status="PROCESSING")
    if clock is not None:
        checked_at = clock()
        issue = _current_issue((issues,), checked_at)
    else:
        issue = interruption(allocation, issues, checked_at)
    if issue is not None:
        return _settle(allocation, issue.kind, checked_at, issue=issue)
    if allocation.received_at is not None:
        if checked_at >= allocation.processing_deadline:
            return _settle(allocation, "CLAIM_PROCESSING_TIMEOUT", checked_at)
    elif checked_at >= allocation.expires_at:
        if publishing:
            return None
        return _settle(allocation, "CLAIM_EXPIRED", checked_at)
    return None


def receive_claim(allocation_id, *, account_id, received_at=None):
    # Validate ownership BEFORE publishing any gate. No foreign ID clocks leak.
    ClaimAllocation.objects.get(pk=allocation_id, wait__user_id=account_id)
    with transaction.atomic():
        received_at = lock_ingress(allocation_id, received_at=received_at)
        account, allocation = _lock(allocation_id, account_id=account_id)
        if not active_member(account):
            raise PermissionError("仅当前有效组员可领取")
        if not allocation.active:
            return response(allocation)
        advanced = _advance(allocation, now())
        if advanced is not None:
            return advanced
        if allocation.received_at is not None:
            return allocation if allocation.received_at == received_at else response(allocation)
        return 409, {"code": "CLAIM_CLOCK_CHANGED", "allocation_id": allocation.pk,
                     "message": "原领取请求或服务端时间尚未核对，请核查原分配"}


def perform_claim_recheck(allocation):
    """Hook for potentially slow integration checks; final transaction rereads."""
    return None


def _snapshot(allocation):
    device_id, account_id = allocation.wait.device_id, allocation.wait.user_id
    issues = list(allocation_issues(allocation))
    reservations = list(Reservation.objects.filter(Q(device_id=device_id) | Q(user_id=account_id),
        status="CONFIRMED").order_by("start_at", "pk"))
    holds = list(ClaimHold.objects.filter(device_id=device_id).exclude(pk=allocation.hold_id).select_related("allocation"))
    ingress = {}
    for hold in holds:
        if hold.status == "READY" and getattr(hold, "allocation", None) is not None:
            ingress[hold.pk] = ingress_clocks(hold.allocation)
    uses = list(DeviceUse.objects.filter(Q(device_id=device_id) | Q(user_id=account_id)).order_by("start_at", "pk"))
    return issues, reservations, holds, uses, ingress


def _effective_issue(item, checked_at):
    return (item.status == "ACTIVE" and (item.recovered_at is None or item.recovered_at > checked_at)
        and (item.kind == "MAINTENANCE" or item.start_at <= checked_at))


def _current_issue(snapshot, checked_at):
    return next((item for item in snapshot[0] if _effective_issue(item, checked_at)
        and item.start_at <= checked_at and (item.end_at is None or item.end_at > checked_at)), None)


def _conflicts(allocation, checked_at, snapshot):
    """Evaluate committed locked facts AFTER all SQL has completed, at the one
    actual confirmation instant. No second query can make that instant stale.
    """
    end = checked_at + timedelta(minutes=allocation.wait.duration_minutes)
    issues, reservations, holds, uses, ingress = snapshot
    def live_hold(item):
        if item.visible_at > checked_at:
            return False
        if item.status == "PROCESSING":
            return (item.processing_started_at is not None and item.processing_deadline_at is not None
                and item.visible_at <= item.processing_started_at < item.expires_at
                and item.processing_started_at <= checked_at < item.processing_deadline_at)
        if item.status != "READY":
            return False
        clocks, publishing = ingress.get(item.pk, ([], False))
        return item.expires_at > checked_at or publishing or any(
            at <= checked_at < at+settings.CLAIM_PROCESSING for at in clocks)
    sources = [(item, item.kind) for item in issues if _effective_issue(item, checked_at)]
    sources += [(item, "RESERVATION_OVERLAP" if item.device_id == allocation.wait.device_id else "OWN_RESERVATION_OVERLAP")
                for item in reservations]
    sources += [(item, "HOLD_OVERLAP") for item in holds if live_hold(item)]
    sources += [(item, "USE_OVERLAP" if item.device_id == allocation.wait.device_id else "OWN_USE_OVERLAP")
                for item in uses if item.released_at is None or item.released_at > checked_at]
    messages = {"OWN_RESERVATION_OVERLAP": "与本人在另一张 GPU 上的已确认预约重叠",
                "OWN_USE_OVERLAP": "与本人在另一张 GPU 上的确认用卡时段重叠"}
    return [{"code": code, "message": messages.get(code) or REASON_MESSAGES[code],
             "overlap": period_data(max(checked_at, item.start_at), min(end, item.end_at) if item.end_at else end),
             "source": {"type": item._meta.model_name, "id": item.pk, "device_id": item.device_id}}
            for item, code in sources if item.start_at < end and (item.end_at is None or item.end_at > checked_at)]


def _handoff_blocked(snapshot, device_id, checked_at):
    return _current_issue(snapshot, checked_at) is not None or any(item.device_id == device_id
        and item.start_at <= checked_at and (item.released_at is None or item.released_at > checked_at
            or item.release_pending_verification) for item in snapshot[3])


def opportunity_key(device_id, checked_at):
    # Holds (including this failed hold) and future cancellations never create
    # a new continuous handoff opportunity. Only actual occupancy/obstacles do.
    facts = []
    for item in DeviceUse.objects.filter(device_id=device_id, start_at__lte=checked_at):
        facts.append(["use", item.pk, item.start_at.isoformat(),
            item.released_at.isoformat() if item.released_at else None,
            item.release_verified_at.isoformat() if item.release_verified_at else None,
            item.release_pending_verification])
    for item in DeviceIssue.objects.filter(device_id=device_id, start_at__lte=checked_at):
        if item.status == "INACTIVE" and item.recovered_at is None:
            continue
        if item.recovered_at is not None and item.recovered_at <= item.start_at:
            continue
        facts.append(["issue", item.pk, item.status, item.start_at.isoformat(),
            item.end_at.isoformat() if item.end_at else None,
            item.recovered_at.isoformat() if item.recovered_at else None])
    for item in Reservation.objects.filter(device_id=device_id, start_at__lte=checked_at):
        if item.status == "CANCELLED" and (item.cancelled_at is None or item.cancelled_at < item.start_at):
            continue
        facts.append(["reservation", item.pk, item.status, item.start_at.isoformat(), item.end_at.isoformat()])
    return sorted(facts)


def _causal_conflicts(allocation, conflicts):
    result = []
    for conflict in conflicts:
        if conflict["code"] not in {"OWN_RESERVATION_OVERLAP", "OWN_USE_OVERLAP"}:
            continue
        source = conflict["source"]
        model = Reservation if source["type"] == "reservation" else DeviceUse
        item = model.objects.get(pk=source["id"])
        result.append({"type": source["type"], "id": item.pk, "start_at": item.start_at.isoformat(),
                       "end_at": item.end_at.isoformat(), "device_id": item.device_id})
    return result


def suppressed(wait, checked_at):
    suppressions = list(wait.claim_suppressions.all())
    if not suppressions:
        return False
    key = opportunity_key(wait.device_id, checked_at)
    end = checked_at + timedelta(minutes=wait.duration_minutes)
    for suppression in suppressions:
        if suppression.opportunity_key != key:
            continue
        for source in suppression.conflicts:
            model = Reservation if source["type"] == "reservation" else DeviceUse
            query = model.objects.filter(pk=source["id"], user_id=wait.user_id).filter(overlapping_period(checked_at, end))
            query = query.filter(status="CONFIRMED") if model is Reservation else query.filter(
                Q(released_at__isnull=True) | Q(released_at__gt=checked_at))
            if query.exists():
                return True
    return False


class WriteOutsideDeadline(Exception):
    def __init__(self, outcome, conflicts=None, checked_at=None):
        self.outcome = outcome
        self.conflicts = conflicts
        self.checked_at = checked_at


def _settle_conflict(allocation, checked_at, conflicts):
    causal = _causal_conflicts(allocation, conflicts)
    if causal:
        ClaimConflictSuppression.objects.create(wait=allocation.wait, created_at=checked_at,
            opportunity_key=opportunity_key(allocation.wait.device_id, checked_at), conflicts=causal)
    return _settle(allocation, "CLAIM_CONFLICT", checked_at, conflicts=conflicts)


def settle_claim(allocation_id):
    with transaction.atomic():
        account, allocation = _lock(allocation_id)
        advanced = _advance(allocation, now())
        if advanced is not None:
            return advanced
        if allocation.received_at is None:
            raise ValueError("领取请求尚未受理")
        eligible = active_member(account)
        # Load SQL facts under the complete lock set, then evaluate all timed
        # transitions in memory at the actual confirmation timestamp.
        snapshot = _snapshot(allocation)
        checked_at = now()
        issue = interruption(allocation, snapshot[0], checked_at)
        if issue is not None:
            return _settle(allocation, issue.kind, checked_at, issue=issue)
        if checked_at >= allocation.processing_deadline:
            return _settle(allocation, "CLAIM_PROCESSING_TIMEOUT", checked_at)
        conflicts = _conflicts(allocation, checked_at, snapshot)
        if checked_at < max(allocation.received_at, allocation.visible_at):
            return _settle(allocation, "CLAIM_CLOCK_CHANGED", checked_at)
        if not eligible:
            return _settle(allocation, "CLAIM_ELIGIBILITY_LOST", checked_at)
        if conflicts:
            return _settle_conflict(allocation, checked_at, conflicts)
        if _handoff_blocked(snapshot, allocation.wait.device_id, checked_at):
            return _settle(allocation, "HANDOFF_BLOCKED", checked_at)
        try:
            with transaction.atomic():
                remaining = allocation.processing_deadline - checked_at
                timeout_ms = max(1, (remaining + timedelta(microseconds=999)) // timedelta(milliseconds=1))
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('lock_timeout', %s, true)", [f"{timeout_ms}ms"])
                usage = DeviceUse.objects.create(allocation=allocation, device_id=allocation.wait.device_id,
                    user_id=allocation.wait.user_id, start_at=checked_at,
                    end_at=checked_at + timedelta(minutes=allocation.wait.duration_minutes))
                result = _settle(allocation, "CLAIMED", checked_at, usage=usage)
                # The provisional writes acquire every INSERT/state-write lock
                # without becoming visible outside this transaction. Only now
                # choose the confirmation clock and recheck its shifted tail.
                written_at = now()
                issue = interruption(allocation, snapshot[0], written_at)
                if issue is not None:
                    raise WriteOutsideDeadline(issue.kind)
                if written_at >= allocation.processing_deadline or written_at < checked_at:
                    raise WriteOutsideDeadline("CLAIM_PROCESSING_TIMEOUT" if written_at >= allocation.processing_deadline
                                               else "CLAIM_CLOCK_CHANGED")
                conflicts = _conflicts(allocation, written_at, snapshot)
                if conflicts:
                    raise WriteOutsideDeadline("CLAIM_CONFLICT", conflicts, written_at)
                if written_at != checked_at:
                    usage.start_at = written_at
                    usage.end_at = written_at + timedelta(minutes=allocation.wait.duration_minutes)
                    usage.save(update_fields=["start_at", "end_at"])
                    status, payload = result
                    payload = payload | {"decided_at": written_at.isoformat(), "usage": usage_data(usage, allocation.wait.device)}
                    result = status, payload
                    allocation.decided_at, allocation.result = written_at, payload
                    allocation.save(update_fields=["decided_at", "result"])
                final_at = now()
                issue = interruption(allocation, snapshot[0], final_at)
                if issue is not None:
                    raise WriteOutsideDeadline(issue.kind)
                if final_at >= allocation.processing_deadline or final_at < written_at:
                    raise WriteOutsideDeadline("CLAIM_PROCESSING_TIMEOUT" if final_at >= allocation.processing_deadline
                                               else "CLAIM_CLOCK_CHANGED")
                return result
        except (WriteOutsideDeadline, OperationalError) as failure:
            if isinstance(failure, OperationalError) and getattr(failure.__cause__, "sqlstate", None) != "55P03":
                raise
            allocation.refresh_from_db()
            if isinstance(failure, WriteOutsideDeadline) and failure.conflicts:
                return _settle_conflict(allocation, failure.checked_at, failure.conflicts)
            checked_at = now()
            issue = interruption(allocation, allocation_issues(allocation), checked_at)
            outcome = issue.kind if issue is not None else (
                failure.outcome if isinstance(failure, WriteOutsideDeadline) else (
                    "CLAIM_PROCESSING_TIMEOUT" if checked_at >= allocation.processing_deadline else "CLAIM_CLOCK_CHANGED"))
            return _settle(allocation, outcome, checked_at, issue=issue)


def submit_claim(allocation_id, *, account_id):
    intake = receive_claim(allocation_id, account_id=account_id)
    if isinstance(intake, tuple):
        return intake
    try:
        perform_claim_recheck(intake)
    except OperationalError:
        close_old_connections()
    return settle_claim(allocation_id)


def close_allocation(allocation_id, *, reason="CANCELLED", account_id=None):
    """Shared cancellation/timeout/maintenance service; first terminal wins."""
    if reason not in {"CANCELLED", "CLAIM_EXPIRED", "CLAIM_PROCESSING_TIMEOUT", "MAINTENANCE", "FAULT"}:
        raise ValueError("不支持的领取结案原因")
    if reason == "CANCELLED" and account_id is None:
        raise PermissionError("取消等待需要本人账号")
    with transaction.atomic():
        account, allocation = _lock(allocation_id, account_id=account_id)
        if reason == "CANCELLED" and not active_member(account):
            raise PermissionError("仅当前有效组员可取消本人的等待")
        advanced = _advance(allocation, now())
        if advanced is not None:
            return advanced
        if reason in {"CLAIM_EXPIRED", "CLAIM_PROCESSING_TIMEOUT", "MAINTENANCE", "FAULT"}:
            return response(allocation) if allocation.received_at else (200, {"code": "CLAIM_READY", "allocation_id": allocation.pk})
        return _settle(allocation, reason, now())


def resume_affected(device_id, checked_at):
    from .matching import clock_uncertain
    affected = DeviceWait.objects.filter(device_id=device_id, status="AFFECTED")
    if affected.exists() and can_handoff(device_id, checked_at) and not clock_uncertain(device_id, checked_at):
        return affected.filter(user__is_active=True, user__groups__name="member").update(status="WAITING")
    return 0


def reconcile_queue(device, checked_at):
    """Under the GPU, account and business locks, consume starts and recheck the last barrier."""
    for allocation in ClaimAllocation.objects.filter(active=True, wait__device=device).select_related("wait", "hold"):
        allocation.wait.device = device
        _advance(allocation, checked_at)
    due = recorded_issues(device.pk).filter(queue_processed_at__isnull=True, start_at__lte=checked_at)
    for issue in due.order_by("start_at", "pk"):
        end = issue_end(issue)
        if end is None or end > issue.start_at:
            waits = DeviceWait.objects.filter(device=device, status__in=["WAITING", "AFFECTED"])
            if end is not None:
                waits = waits.filter(Q(registered_at__lt=end) | Q(registered_at__isnull=True))
            WaitIssueImpact.objects.bulk_create([WaitIssueImpact(wait_id=pk, issue=issue)
                for pk in waits.values_list("pk", flat=True)], ignore_conflicts=True)
            waits.update(status="AFFECTED")
        issue.queue_processed_at = checked_at
        issue.save(update_fields=["queue_processed_at"])
    return resume_affected(device.pk, checked_at)


def prepare_matching(device, checked_at):
    if recorded_issues(device.pk).filter(queue_processed_at__isnull=True, start_at__lte=checked_at).exists():
        reconcile_queue(device, checked_at)
    else:
        resume_affected(device.pk, checked_at)


def scan_claims(*, disruptions_only=False, clock=None):
    from .matching import _lock_waits, _lock_unavailable
    clock = clock or now
    scan_at = clock()
    device_ids = set(DeviceIssue.objects.filter(Q(status="ACTIVE") | Q(recovered_at__isnull=False),
        queue_processed_at__isnull=True, start_at__lte=scan_at).values_list("device_id", flat=True))
    device_ids.update(DeviceWait.objects.filter(status="AFFECTED").values_list("device_id", flat=True))
    if not disruptions_only:
        device_ids.update(_due_claim_devices(scan_at))
    results = []
    for device_id in sorted(device_ids):
        try:
            with transaction.atomic():
                device = Device.objects.select_for_update(no_key=True, skip_locked=True).filter(pk=device_id).first()
                if device is None:
                    results.append({"device_id": device_id, "code": "GPU_LOCKED"})
                    continue
                _lock_waits(device_id, nowait=True)
                if reconcile_queue(device, clock()):
                    transaction.on_commit(lambda pk=device_id: _rematch(pk), robust=True)
        except Exception as failure:
            if isinstance(failure, OperationalError) and _lock_unavailable(failure):
                code = "MATCH_BUSY"
            else:
                code = "CLAIM_SETTLEMENT_FAILED"
                logging.getLogger(__name__).exception("Claim settlement failed for GPU %s; retry next scan", device_id)
            results.append({"device_id": device_id, "code": code, "allocated": False})
    return results


def _due_claim_devices(scan_at):
    active = list(ClaimAllocation.objects.filter(active=True).values_list(
        "pk", "wait__device_id", "expires_at", "processing_deadline"))
    # A timely ingress may still be waiting to persist its processing deadline.
    # Keep those gates eligible even before the original claim window expires.
    with connection.cursor() as cursor:
        cursor.execute("""SELECT objid::bigint FROM pg_locks WHERE locktype='advisory'
            AND objsubid=2 AND mode='ShareLock' AND granted AND classid=%s::oid
            AND database=(SELECT oid FROM pg_database WHERE datname=current_database())""", [GATE])
        ingress_ids = {row[0] for row in cursor.fetchall()}
    return {device_id for allocation_id, device_id, expires_at, processing_deadline in active
                  if (processing_deadline or expires_at) <= scan_at or allocation_id % 2147483647 in ingress_ids}
