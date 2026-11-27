"""候选选择和原子领取发布。保存候选本身不授予资格。

写入依次锁GPU、相关账号及业务行；完整锁集内重新取时复检后发布。
"""
from datetime import datetime, timedelta
import logging
import json

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, OperationalError, transaction
from django.db.models import DateTimeField, Exists, F, Max, OuterRef, Q
from django.db.models.expressions import RawSQL
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast
from django.utils.timezone import now

from .availability import can_handoff, effective_issue_at, valid_hold_at
from .models import (
    ClaimAllocation, ClaimHold, ClaimNotification, Device, DeviceIssue, DeviceUse, DeviceUseReleaseMatch, DeviceWait,
    ReleaseVerification, FaultRequest, MatchHandoff, Reservation, ReservationCancellationMatch, ScheduledApplication, WaitCancellation,
)


logger = logging.getLogger(__name__)


class ClaimPublicationError(Exception):
    pass


class PublicationRecheckChanged(Exception):
    pass


def clock_uncertain(device_id, checked_at):
    """已登记事实是时钟下界；回拨不能让新申请绕过原等待。"""
    facts = [ReleaseVerification.objects.filter(device_id=device_id).aggregate(value=Max("marked_at"))["value"],
             ReleaseVerification.objects.filter(device_id=device_id).aggregate(value=Max("completed_at"))["value"],
             DeviceWait.objects.filter(device_id=device_id).aggregate(value=Max("registered_at"))["value"]]
    for field in ("released_at", "release_verified_at"):
        facts.append(DeviceUse.objects.filter(device_id=device_id).aggregate(value=Max(field))["value"])
    issues = DeviceIssue.objects.filter(device_id=device_id).aggregate(recovery=Max("recovered_at"),
        fault_start=Max("start_at", filter=Q(kind="FAULT", reported_by__isnull=False)))
    facts.extend(issues.values())
    decided_at = Cast(KeyTextTransform("decided_at", "result"), DateTimeField())
    facts.append(FaultRequest.objects.filter(device_id=device_id).aggregate(value=Max(decided_at))["value"])
    facts.append(DeviceUseReleaseMatch.objects.filter(usage__device_id=device_id).aggregate(value=Max("ready_at"))["value"])
    facts.append(ClaimAllocation.objects.filter(wait__device_id=device_id).aggregate(value=Max("visible_at"))["value"])
    facts.append(Reservation.objects.filter(device_id=device_id, status="CANCELLED",
        start_at__lte=F("cancelled_at"), end_at__gt=F("cancelled_at")).aggregate(value=Max("cancelled_at"))["value"])
    return any(value is not None and checked_at < value for value in facts)


def current_gap(device_id, checked_at, *, exclude_hold_id=None):
    """Return the continuous handoff gap starting at the actual recheck time."""
    if clock_uncertain(device_id, checked_at):
        return {"code": "MATCH_CLOCK_UNCERTAIN", "start_at": checked_at, "end_at": checked_at}
    if not can_handoff(device_id, checked_at):
        return {"code": "HANDOFF_BLOCKED", "start_at": checked_at, "end_at": checked_at}
    sources = (
        Reservation.objects.filter(device_id=device_id, status=Reservation.Status.CONFIRMED),
        ClaimHold.objects.filter(valid_hold_at(checked_at), device_id=device_id).exclude(pk=exclude_hold_id),
        DeviceIssue.objects.filter(effective_issue_at(checked_at), device_id=device_id),
        DeviceUse.objects.filter(
            Q(released_at__isnull=True) | Q(released_at__gt=checked_at), device_id=device_id,
        ),
    )
    gap_end = None
    for records in sources:
        start = records.filter(Q(end_at__gt=checked_at) | Q(end_at__isnull=True)).order_by(
            "start_at", "pk",
        ).values_list("start_at", flat=True).first()
        if start is not None:
            gap_end = min(start, gap_end) if gap_end is not None else start
    if gap_end is not None and gap_end <= checked_at:
        return {"code": "GAP_OCCUPIED", "start_at": checked_at, "end_at": checked_at}
    return {"code": "GAP_AVAILABLE", "start_at": checked_at, "end_at": gap_end}


def select_candidate(device_id, checked_at, *, waiting=None):
    """Read latest facts; only registration metadata and fitting duration filter waits.

    ``waiting`` can freeze the immediate application's received-at boundary.
    Missing legacy metadata stays untouched and is reported for confirmation.
    """
    gap = current_gap(device_id, checked_at)
    if waiting is None:
        waiting = DeviceWait.objects.filter(status=DeviceWait.Status.WAITING)
    entries = waiting.filter(device_id=device_id).order_by(
        "effective_order", "registered_at", "sequence", "pk",
    )
    return _choose_candidate(gap, checked_at, entries)


def _choose_candidate(gap, checked_at, entries):
    """Pure selection over one round's gap and ordered waiting snapshot."""
    result = {"code": gap["code"], "checked_at": checked_at.isoformat(),
              "gap_start_at": gap["start_at"].isoformat(),
              "gap_end_at": gap["end_at"].isoformat() if gap["end_at"] is not None else None,
              "candidate_id": None, "skipped": [], "allocated": False}
    if gap["code"] != "GAP_AVAILABLE":
        return result
    result["code"] = "NO_ELIGIBLE_WAIT"
    for entry in entries:
        if (entry.registered_at is None or not entry.sequence or entry.duration_minutes is None
                or entry.duration_minutes < 1):
            result["skipped"].append({"wait_id": entry.pk, "reason": "METADATA_NEEDS_CONFIRMATION"})
            continue
        from .claims import suppressed
        if suppressed(entry, checked_at):
            result["skipped"].append({"wait_id": entry.pk, "reason": "OWN_CONFLICT_ALREADY_NOTIFIED"})
            continue
        if gap["end_at"] is not None:
            remaining = gap["end_at"] - checked_at
            # Subtract instead of adding to avoid overflowing extreme configured windows.
            if remaining < settings.CLAIM_WINDOW or timedelta(minutes=entry.duration_minutes) > remaining - settings.CLAIM_WINDOW:
                result["skipped"].append({"wait_id": entry.pk, "reason": "DURATION_DOES_NOT_FIT"})
                continue
        result.update(code="CANDIDATE_SELECTED", candidate_id=entry.pk)
        break
    return result


def _lock_waits(device_id, *, nowait=False, extra_accounts=()):
    # Take accounts before any business rows. GPU serialization protects the set.
    accounts = list(DeviceWait.objects.filter(device_id=device_id, status__in=["WAITING", "READY", "PROCESSING", "AFFECTED"]).values_list("user_id", flat=True))
    locked_accounts = {user.pk: user for user in get_user_model().objects.filter(
        pk__in=set(accounts).union(extra_accounts)).order_by("pk").select_for_update(no_key=True, nowait=nowait)}
    # 3.3只锁本卡业务行；本人跨卡领取复检留给3.4取得完整GPU集合后处理。
    for model in (DeviceIssue, Reservation, ClaimHold, DeviceUse):
        list(model.objects.filter(device_id=device_id).order_by("pk").select_for_update(no_key=True, nowait=nowait))
    list(DeviceWait.objects.filter(device_id=device_id, status__in=["WAITING", "READY", "PROCESSING", "AFFECTED"]).order_by(
        "pk",
    ).select_for_update(nowait=nowait))
    list(ClaimAllocation.objects.filter(wait__device_id=device_id).order_by("pk").select_for_update(nowait=nowait))
    list(ClaimNotification.objects.filter(allocation__wait__device_id=device_id).order_by("pk").select_for_update(nowait=nowait))
    return locked_accounts


def _eligible_since(device_id, checked_at, release=None):
    """只用已登记的障碍结束事实推导起点，不使用首次扫描时间。"""
    if not can_handoff(device_id, checked_at):
        return None
    facts = [release.created_at] if release is not None else []
    for usage in DeviceUse.objects.filter(device_id=device_id, start_at__lte=checked_at):
        facts.extend(value for value in (usage.released_at, usage.release_verified_at) if value is not None)
    for issue in DeviceIssue.objects.filter(device_id=device_id, start_at__lte=checked_at):
        # INACTIVE without a recorded recovery has no provable transition time.
        if issue.recovered_at is not None and issue.recovered_at >= issue.start_at:
            facts.append(min(issue.end_at, issue.recovered_at) if issue.end_at else issue.recovered_at)
        elif issue.status == DeviceIssue.Status.ACTIVE and issue.end_at is not None and issue.end_at <= checked_at:
            facts.append(issue.end_at)
    facts.extend(Reservation.objects.filter(device_id=device_id, status="CONFIRMED", end_at__lte=checked_at).values_list("end_at", flat=True))
    facts.extend(ClaimHold.objects.filter(device_id=device_id, status="READY", expires_at__lte=checked_at).values_list("expires_at", flat=True))
    facts.extend(ClaimHold.objects.filter(device_id=device_id, status="PROCESSING", processing_deadline_at__lte=checked_at).values_list("processing_deadline_at", flat=True))
    for allocation in ClaimAllocation.objects.filter(wait__device_id=device_id, active=False).exclude(outcome="CLAIMED"):
        # Closed holds retain their immutable publication interval; settlement
        # separately records when the barrier really ended. A delayed scan must
        # not move an original expiry/processing cutoff to its own execution time.
        released = (allocation.expires_at if allocation.outcome == "CLAIM_EXPIRED" else
                    allocation.processing_deadline if allocation.outcome == "CLAIM_PROCESSING_TIMEOUT" else
                    datetime.fromisoformat(allocation.result["interrupted_at"]) if allocation.result.get("interrupted_at") else
                    allocation.decided_at)
        if released is not None:
            facts.append(released)
    # 取消未来预约从未解除当前交接障碍，不能推迟释放后的计时起点。
    facts.extend(Reservation.objects.filter(device_id=device_id, status="CANCELLED", cancelled_at__lte=checked_at,
        start_at__lte=F("cancelled_at"), end_at__gt=F("cancelled_at")).values_list("cancelled_at", flat=True))
    facts = [value for value in facts if value <= checked_at]
    return max(facts) if facts else None


def _allocation_result(allocation, selection):
    return {**selection, "code": "CLAIM_PUBLISHED", "allocated": True,
            "candidate_id": allocation.wait_id, "allocation_id": allocation.pk,
            "hold_id": allocation.hold_id, "notification_id": allocation.notification.pk,
            "visible_at": allocation.visible_at.isoformat(), "expires_at": allocation.expires_at.isoformat(),
            "window_seconds": allocation.window_seconds,
            "eligible_since": allocation.eligible_since.isoformat() if allocation.eligible_since else None}


def write_claim_notification(allocation):
    return ClaimNotification.objects.create(allocation=allocation, recipient_id=allocation.wait.user_id,
                                            visible_at=allocation.visible_at)


def _publication_selection(device, checked_at, *, exclude_hold_id=None, cutoff=None):
    entries = list(DeviceWait.objects.filter(device=device, status="WAITING").select_related("user").order_by(
        "effective_order", "registered_at", "sequence", "pk"))
    if cutoff is not None:
        entries = [record for record in entries if record.registered_at is not None and record.registered_at <= cutoff]
    eligible_accounts = set(get_user_model().objects.filter(pk__in=[record.user_id for record in entries],
        is_active=True, groups__name="member").values_list("pk", flat=True))
    result = _choose_candidate(current_gap(device.pk, checked_at, exclude_hold_id=exclude_hold_id), checked_at,
                              [record for record in entries if record.user_id in eligible_accounts])
    result["skipped"].extend({"wait_id": record.pk, "reason": "ACCOUNT_NOT_MEMBER"}
                             for record in entries if record.user_id not in eligible_accounts)
    return result


def _publish(device, checked_at, selection, eligible_since, *, cutoff=None, round_state):
    # 同轮暂存分配直接复用，不能拿旧checked_at再次判定新预留是否可见。
    if round_state.get("allocation") is not None:
        active = round_state["allocation"]
        if cutoff is not None and (active.wait.registered_at is None or active.wait.registered_at > cutoff):
            return None, {**selection, "code": "NO_ELIGIBLE_WAIT", "candidate_id": None, "allocated": False}
        return active, _allocation_result(active, selection)
    active = ClaimAllocation.objects.filter(wait__device=device, active=True,
        wait__status__in=["READY", "PROCESSING"], hold__in=ClaimHold.objects.filter(valid_hold_at(checked_at))).select_related("notification").first()
    if active is not None:
        if cutoff is not None and (active.wait.registered_at is None or active.wait.registered_at > cutoff):
            return None, {**selection, "code": "NO_ELIGIBLE_WAIT", "candidate_id": None, "allocated": False}
        round_state["allocation"] = active
        return active, _allocation_result(active, selection)
    selection = _publication_selection(device, checked_at, cutoff=cutoff)
    if selection["candidate_id"] is None:
        return None, selection
    record = DeviceWait.objects.get(pk=selection["candidate_id"], status="WAITING")
    visible_at = checked_at
    expires_at = visible_at + settings.CLAIM_WINDOW
    hold = ClaimHold.objects.create(device=device, user_id=record.user_id, start_at=visible_at,
        end_at=expires_at + timedelta(minutes=record.duration_minutes), visible_at=visible_at, expires_at=expires_at)
    allocation = ClaimAllocation.objects.create(wait=record, hold=hold, visible_at=visible_at,
        expires_at=expires_at, window_seconds=int(settings.CLAIM_WINDOW.total_seconds()), eligible_since=eligible_since)
    write_claim_notification(allocation)
    round_state.update(allocation=allocation, new=True, cutoff=cutoff)
    return allocation, _allocation_result(allocation, selection)


def _finalize_publication(device, round_state, results):
    """同卡历史来源全部保存后才启动窗口；仅留下必要的最终原子更新。"""
    if not round_state.get("new"):
        return
    allocation = round_state["allocation"]
    hold = allocation.hold
    selection_at = now()
    latest = _publication_selection(device, selection_at, exclude_hold_id=hold.pk, cutoff=round_state.get("cutoff"))
    gap_end = datetime.fromisoformat(latest["gap_end_at"]) if latest["gap_end_at"] else None
    window = timedelta(seconds=allocation.window_seconds)
    duration = timedelta(minutes=allocation.wait.duration_minutes)
    # 昂贵查询全部完成后才取最终时刻；完整锁集保护已读取的空档和资格。
    published_at = now()
    remaining = gap_end-published_at if gap_end is not None else None
    if (latest["candidate_id"] != allocation.wait_id or published_at < selection_at
            or (remaining is not None and (remaining < window or duration > remaining-window))):
        raise PublicationRecheckChanged("最终发布时空档或资格已变化，原事件等待重试")
    expires_at = published_at + window
    ClaimHold.objects.filter(pk=hold.pk).update(start_at=published_at, visible_at=published_at,
        expires_at=expires_at, end_at=expires_at+duration)
    ClaimAllocation.objects.filter(pk=allocation.pk).update(visible_at=published_at, expires_at=expires_at)
    ClaimNotification.objects.filter(allocation=allocation).update(visible_at=published_at)
    DeviceWait.objects.filter(pk=allocation.wait_id).update(status=DeviceWait.Status.READY)
    times = {"visible_at": published_at.isoformat(), "expires_at": expires_at.isoformat(),
             "checked_at": published_at.isoformat(), "gap_start_at": published_at.isoformat()}
    # 一次批量更新所有同轮来源，避免最终取时后逐个历史来源save耗时。
    MatchHandoff.objects.filter(allocation=allocation).update(checked_at=published_at,
        result=RawSQL("result || %s::jsonb", [json.dumps(times)]))
    for result in results:
        if result.get("allocation_id") == allocation.pk:
            result.update(times)


def _lock_handoffs(device_id, source, *, nowait=False):
    generic = Q(release_event__isnull=True, cancellation_event__isnull=True, application_event__isnull=True, wait_cancellation_event__isnull=True)
    list(MatchHandoff.objects.filter(device_id=device_id).filter(generic | source).order_by(
        "pk",
    ).select_for_update(nowait=nowait))


def _save_handoff(device, checked_at, *, release=None, cancellation=None, application=None, wait_cancellation=None, selection=None, nowait=False, publish=True, round_state=None):
    source = {"release_event": release, "cancellation_event": cancellation, "application_event": application,
              "wait_cancellation_event": wait_cancellation}
    handoff, _ = MatchHandoff.objects.get_or_create(device=device, **source)
    # Lock an existing snapshot as well; source identity is unique and immutable.
    handoff = MatchHandoff.objects.select_for_update(nowait=nowait).get(pk=handoff.pk)
    if handoff.allocation_id is not None and (release is not None or cancellation is not None or application is not None or wait_cancellation is not None):
        return {"handoff_id": handoff.pk, **handoff.result}
    if publish and application is not None and handoff.candidate_id is not None and handoff.checked_at is not None:
        # 立即来源已锁定候选，其他来源可能在其提交后先完成发布。
        # 即使当前快照已因真实预留变为空，也要沿同次候选查回原分配。
        original = ClaimAllocation.objects.filter(wait_id=handoff.candidate_id,
            wait__registered_at__lte=application.received_at,
            visible_at__gte=handoff.checked_at).select_related("notification").order_by("visible_at", "pk").first()
        if original is not None:
            handoff.allocation = original
            handoff.result = _allocation_result(original, handoff.result)
            handoff.save(update_fields=["allocation", "result"])
            return {"handoff_id": handoff.pk, **handoff.result}
    if selection is None:
        if application is not None:
            from .immediate import waiting_records, waiting_selection
            selection = waiting_selection(waiting_records(application), checked_at, device.pk)
        else:
            selection = select_candidate(device.pk, checked_at)
    result = dict(selection)
    eligible_since = _eligible_since(device.pk, checked_at, release)
    # 原释放ready_at属于已回执事实，不能在补扫恢复时改写原JSON。
    # 最新实际可交接起点持久保存在handoff及allocation.eligible_since。
    if publish and result["code"] != "MATCH_CLOCK_UNCERTAIN" and (application is None or result["candidate_id"] is not None):
        allocation, result = _publish(device, checked_at, result, eligible_since,
                                      cutoff=application.received_at if application is not None else None, round_state=round_state)
        handoff.allocation = allocation
    handoff.eligible_since = eligible_since
    if application is not None:
        result["waiting_cutoff_at"] = application.received_at.isoformat()
    handoff.candidate_id = result["candidate_id"]
    handoff.checked_at = checked_at
    handoff.result = result
    handoff.attempts += 1
    handoff.save(update_fields=["candidate", "checked_at", "result", "attempts", "allocation", "eligible_since"])
    return {"handoff_id": handoff.pk, **result}


def record_immediate_handoff(intake, device, checked_at, selection):
    """Persist the SAME selection used by the locked immediate decision.

    Its caller already owns GPU, applicant account and waiting business rows;
    acquiring candidate accounts here would invert the established lock order.
    No wait mutation or allocation occurs. Future consumption takes all accounts
    before business rows and repeats the frozen received-at selection.
    """
    handoff = _save_handoff(device, checked_at, application=intake, selection=selection, publish=False)
    # 发布必须在立即申请事务提交后重新取得完整锁集；回执不受通知失败影响。
    transaction.on_commit(lambda: refresh_handoff(handoff["handoff_id"], nowait=True), robust=True)
    return handoff


def _round_selections(device_id, checked_at):
    """Read availability and the queue once; cache each received-at boundary."""
    gap = current_gap(device_id, checked_at)
    entries = list(DeviceWait.objects.filter(device_id=device_id, status=DeviceWait.Status.WAITING).order_by(
        "effective_order", "registered_at", "sequence", "pk",
    ))
    selections = {None: _choose_candidate(gap, checked_at, entries)}

    def selection_for(cutoff=None):
        if cutoff not in selections:
            # Mirror immediate.waiting_records without issuing another queue query.
            scoped = [entry for entry in entries if entry.registered_at is not None
                      and entry.registered_at <= cutoff and entry.sequence
                      and entry.duration_minutes is not None
                      and entry.duration_minutes >= 1]
            selections[cutoff] = _choose_candidate(gap, checked_at, scoped)
        return selections[cutoff]

    return selection_for


def _lock_unavailable(error):
    return getattr(error.__cause__, "sqlstate", None) == "55P03"


def _retryable_database_error(error):
    if not isinstance(error, OperationalError):
        return False
    code = getattr(error.__cause__, "sqlstate", None)
    # Connection loss, serialization/deadlock, lock contention and temporary
    # server/resource unavailability can succeed on the next independent scan.
    return (code is None or code.startswith(("08", "40", "53"))
            or code in {"55P03", "57014", "57P01", "57P02", "57P03"})


def process_event(*, release_event_id=None, cancellation_event_id=None, nowait=False):
    """Retry the original event, sampling time only after all locks are acquired."""
    if (release_event_id is None) == (cancellation_event_id is None):
        raise ValueError("Specify exactly one matching event")
    release = release_event_id is not None
    model = DeviceUseReleaseMatch if release else ReservationCancellationMatch
    event_id = release_event_id if release else cancellation_event_id
    relation = "usage" if release else "reservation"
    device_id = model.objects.values_list(f"{relation}__device_id", flat=True).get(pk=event_id)
    try:
        with transaction.atomic():
            device = Device.objects.select_for_update(no_key=True, nowait=nowait).get(pk=device_id)
            _lock_waits(device_id, nowait=nowait)
            event = model.objects.select_for_update(nowait=nowait).get(pk=event_id)
            source = Q(release_event_id=event_id) if release else Q(cancellation_event_id=event_id)
            _lock_handoffs(device_id, source, nowait=nowait)
            original = MatchHandoff.objects.filter(source, allocation__isnull=False).first()
            if original is not None:
                return {"handoff_id": original.pk, **original.result}
            checked_at = now()
            from .claims import prepare_matching
            prepare_matching(device, checked_at)
            selection = select_candidate(device_id, checked_at)
            round_state = {}
            generic = _save_handoff(device, checked_at, selection=selection, nowait=nowait, round_state=round_state)
            result = _save_handoff(device, checked_at, selection=selection, nowait=nowait, round_state=round_state,
                                   **({"release": event} if release else {"cancellation": event}))
            _finalize_publication(device, round_state, [generic, result])
            return result
    except DatabaseError as error:
        if nowait and _lock_unavailable(error):
            return {"device_id": device_id, "code": "MATCH_BUSY", "allocated": False}
        raise


def enqueue_after_commit(**event):
    """The durable original event survives a failed callback or process exit."""
    transaction.on_commit(lambda: process_event(**event, nowait=True), robust=True)


def refresh_handoff(handoff_id, *, nowait=False):
    """复检未发布来源，或查回同笔已生效分配，不重置领取窗口。"""
    handoff = MatchHandoff.objects.get(pk=handoff_id)
    if handoff.release_event_id is not None:
        return process_event(release_event_id=handoff.release_event_id, nowait=nowait)
    if handoff.cancellation_event_id is not None:
        return process_event(cancellation_event_id=handoff.cancellation_event_id, nowait=nowait)
    try:
        with transaction.atomic():
            device = Device.objects.select_for_update(no_key=True, nowait=nowait).get(pk=handoff.device_id)
            _lock_waits(device.pk, nowait=nowait)
            application = None
            if handoff.application_event_id is not None:
                application = ScheduledApplication.objects.select_for_update(nowait=nowait).get(pk=handoff.application_event_id)
            _lock_handoffs(device.pk, Q(pk=handoff_id), nowait=nowait)
            original = MatchHandoff.objects.get(pk=handoff_id)
            if original.wait_cancellation_event_id is not None and original.allocation_id is not None:
                return {"handoff_id": original.pk, **original.result}
            if application is not None and original.allocation_id is not None:
                return {"handoff_id": original.pk, **original.result}
            checked_at = now()
            from .claims import prepare_matching
            prepare_matching(device, checked_at)
            selection_for = _round_selections(device.pk, checked_at)
            round_state = {}
            generic = _save_handoff(device, checked_at, selection=selection_for(), nowait=nowait, round_state=round_state)
            result = generic if application is None else _save_handoff(device, checked_at, application=application,
                selection=selection_for(application.received_at), nowait=nowait, round_state=round_state)
            if original.wait_cancellation_event_id is not None:
                result = _save_handoff(device, checked_at, wait_cancellation=original.wait_cancellation_event,
                    selection=selection_for(), nowait=nowait, round_state=round_state)
            _finalize_publication(device, round_state, [generic, result])
            return result
    except DatabaseError as error:
        if nowait and _lock_unavailable(error):
            return {"device_id": handoff.device_id, "code": "MATCH_BUSY", "allocated": False}
        raise


def scan_matching():
    """Revisit candidates and blocked/missed events; skip a locked GPU this pass.

    Legacy blocked cancellations did not create an event in 2.5. Reconstruct only
    their unique event, with the ORIGINAL cancellation timestamp and receipt.
    An idle card without a release/cancel event gets one reusable scan snapshot.
    """
    from .claims import scan_claims
    # Commit restored wait order before publication, even if the notification fails.
    results = scan_claims(disruptions_only=True, clock=now)
    results.extend(scan_claims())
    deferred_devices = {item["device_id"] for item in results
                        if item["code"] in {"CLAIM_SETTLEMENT_FAILED", "MATCH_BUSY", "GPU_LOCKED"}}
    device_ids = Device.objects.alias(
        has_wait=Exists(DeviceWait.objects.filter(device_id=OuterRef("pk"), status=DeviceWait.Status.WAITING)),
        has_release=Exists(DeviceUseReleaseMatch.objects.filter(usage__device_id=OuterRef("pk"))),
        has_cancel=Exists(Reservation.objects.filter(device_id=OuterRef("pk"), status=Reservation.Status.CANCELLED)),
        has_wait_cancel=Exists(WaitCancellation.objects.filter(wait__device_id=OuterRef("pk"))),
        has_handoff=Exists(MatchHandoff.objects.filter(device_id=OuterRef("pk"))),
    ).filter(Q(has_wait=True) | Q(has_release=True) | Q(has_cancel=True) | Q(has_wait_cancel=True) | Q(has_handoff=True)).order_by(
        "-has_wait", "pk",
    ).values_list("pk", flat=True)
    # Fresh candidates precede the stable published-history tail. Reporting
    # remains in GPU-ID order; per-card locks and within-card queue order stay
    # unchanged, and every durable source is still revisited.
    card_results_by_id = {}
    for device_id in list(device_ids):
        if device_id in deferred_devices:
            continue
        try:
            # A failed complete lock attempt rolls back the entire card, never
            # skips one account/row and continues with an incomplete lock set.
            with transaction.atomic():
                card_results = _scan_device(device_id)
            card_results_by_id[device_id] = card_results
        except PublicationRecheckChanged:
            card_results_by_id[device_id] = [{"device_id": device_id, "code": "PUBLICATION_RECHECK_CHANGED", "allocated": False}]
        except ClaimPublicationError:
            logger.exception("Claim notification failed for GPU %s; retry next scan", device_id)
            card_results_by_id[device_id] = [{"device_id": device_id, "code": "NOTIFICATION_FAILED", "allocated": False}]
        except DatabaseError as error:
            if not _retryable_database_error(error):
                raise
            if _lock_unavailable(error):
                code = "MATCH_BUSY"
            else:
                code = "DATABASE_ERROR"
                logger.exception("Gap matching failed for GPU %s; retry next scan", device_id)
            card_results_by_id[device_id] = [{"device_id": device_id, "code": code, "allocated": False}]
    for device_id in sorted(card_results_by_id):
        results.extend(card_results_by_id[device_id])
    return results


def _scan_device(device_id):
    device = Device.objects.filter(pk=device_id).select_for_update(no_key=True, skip_locked=True).first()
    if device is None:
        return [{"device_id": device_id, "code": "GPU_LOCKED"}]
    _lock_waits(device_id, nowait=True)
    cancelled = Reservation.objects.filter(
        device_id=device_id, status=Reservation.Status.CANCELLED, cancelled_at__isnull=False,
    ).order_by("pk").select_for_update(no_key=True, nowait=True)
    for reservation in cancelled:
        ReservationCancellationMatch.objects.get_or_create(
            reservation=reservation, defaults={"created_at": reservation.cancelled_at},
        )
    releases = list(DeviceUseReleaseMatch.objects.filter(usage__device_id=device_id).order_by("pk").select_for_update(nowait=True))
    cancellations = list(ReservationCancellationMatch.objects.filter(reservation__device_id=device_id).order_by("pk").select_for_update(nowait=True))
    wait_cancellations = list(WaitCancellation.objects.filter(wait__device_id=device_id).order_by("pk").select_for_update(nowait=True))
    applications = list(ScheduledApplication.objects.filter(
        pk__in=MatchHandoff.objects.filter(device=device, application_event__isnull=False).values("application_event_id"),
    ).order_by("pk").select_for_update(nowait=True))
    list(MatchHandoff.objects.filter(device=device).order_by("pk").select_for_update(nowait=True))
    checked_at = now()
    from .claims import prepare_matching
    prepare_matching(device, checked_at)
    selection_for = _round_selections(device_id, checked_at)
    round_state = {}
    results = [_save_handoff(device, checked_at, selection=selection_for(), nowait=True, round_state=round_state)]
    for event in releases:
        results.append(_save_handoff(device, checked_at, release=event, selection=selection_for(), nowait=True, round_state=round_state))
    for event in cancellations:
        results.append(_save_handoff(device, checked_at, cancellation=event, selection=selection_for(), nowait=True, round_state=round_state))
    for event in wait_cancellations:
        results.append(_save_handoff(device, checked_at, wait_cancellation=event, selection=selection_for(), nowait=True, round_state=round_state))
    for application in applications:
        results.append(_save_handoff(device, checked_at, application=application,
                                     selection=selection_for(application.received_at), nowait=True, round_state=round_state))
    _finalize_publication(device, round_state, results)
    return results
