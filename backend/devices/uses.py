from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from .application import parse_request_id
from .availability import can_handoff, current_faults, effective_issue_at, optional_timestamp
from .models import DeviceIssue, DeviceUse, DeviceUseExtension, DeviceUseReleaseMatch, DeviceWait
from .reservations import active_conflict_sources, conflict_queries, conflicts_for, lock_devices
from .search import parse_start
from .starts import active_member, usage_data


class UsageActionError(Exception):
    def __init__(self, code, message, status):
        super().__init__(message)
        self.code = code
        self.status = status


class RetryUsageDevice(Exception):
    pass


def use_data(usage, *, checked_at=None):
    initial_start = usage.reservation.start_at if usage.reservation_id is not None else usage.start_at
    initial_end = usage.initial_confirmed_end_at or usage.end_at
    initial_minutes = (initial_end - initial_start) / timedelta(minutes=1)
    approved_minutes = (usage.end_at - initial_end) // timedelta(minutes=1)
    confirmed_minutes = initial_minutes + approved_minutes
    match = getattr(usage, "release_match", None)
    data = usage_data(usage, usage.device) | {
        "released_at": optional_timestamp(usage.released_at),
        "release_pending_verification": usage.release_pending_verification,
        "release_verified_at": optional_timestamp(usage.release_verified_at),
        "release_event_id": match.pk if match is not None else None,
        "release_ready_at": optional_timestamp(match.ready_at) if match is not None else None,
        "initial_confirmed_end_at": initial_end.isoformat(),
        "initial_confirmed_duration_minutes": initial_minutes,
        "approved_extension_minutes": approved_minutes,
        "confirmed_duration_minutes": confirmed_minutes,
        "remaining_extension_minutes": max(0, (
            timedelta(minutes=settings.APPLICATION_MAX_DURATION_MINUTES) - (usage.end_at - initial_start)
        ) // timedelta(minutes=1)),
    }
    if checked_at is not None and usage.start_at <= checked_at and usage.released_at is None:
        fault = current_faults(usage.device_id, checked_at).order_by("start_at", "pk").first()
        if fault is not None:
            data.update(display_status="使用中 · 受故障影响", fault={"id": fault.pk, "reason": fault.detail})
    return data


def own_uses(account_id):
    return DeviceUse.objects.filter(user_id=account_id).select_related("device__server", "reservation", "release_match")


def estimated_end(payload):
    if "estimated_end_at" not in payload:
        raise ValueError("请提供预计结束时间或明确清空")
    value = payload["estimated_end_at"]
    if value is None:
        return None
    try:
        return parse_start(value, datetime.min.replace(tzinfo=UTC))
    except ValueError:
        raise ValueError("请输入带时区的完整预计结束时间") from None


def mutate_use(usage_id, *, account_id, operation):
    records = own_uses(account_id).filter(pk=usage_id)
    while True:
        device_id = records.values_list("device_id", flat=True).get()
        try:
            with transaction.atomic():
                lock_devices([device_id])
                account = get_user_model().objects.select_for_update(no_key=True).get(pk=account_id)
                usage = records.select_for_update(of=("self",), no_key=True).get()
                if usage.device_id != device_id:
                    raise RetryUsageDevice
                if not active_member(account):
                    raise UsageActionError("FORBIDDEN", "仅有效组员可操作用卡", 403)
                return operation(usage, now())
        except RetryUsageDevice:
            continue


def require_active(usage, checked_at):
    if usage.released_at is not None or checked_at < usage.start_at:
        raise UsageActionError("USE_NOT_ACTIVE", "该用卡记录当前不在使用中", 409)


def settle_estimate(usage, checked_at, estimate):
    require_active(usage, checked_at)
    usage.estimated_end_at = estimate
    usage.estimate_updated_at = checked_at
    usage.save(update_fields=["estimated_end_at", "estimate_updated_at"])
    return {"code": "USE_ESTIMATE_UPDATED", "message": "已更新预计结束", "usage": use_data(usage, checked_at=checked_at)}


def update_estimate(usage_id, *, account_id, estimate):
    return mutate_use(
        usage_id, account_id=account_id, operation=lambda usage, checked_at: settle_estimate(usage, checked_at, estimate),
    )


def settle_release(usage, checked_at):
    if usage.released_at is None:
        require_active(usage, checked_at)
        usage.released_at = checked_at
        usage.save(update_fields=["released_at"])
        ready_at = checked_at if can_handoff(usage.device_id, checked_at) else None
        event = DeviceUseReleaseMatch.objects.create(usage=usage, created_at=checked_at, ready_at=ready_at)
        from .matching import enqueue_after_commit
        enqueue_after_commit(release_event_id=event.pk)
    return {"code": "USE_RELEASED", "message": "已登记释放", "usage": use_data(usage)}


def release_use(usage_id, *, account_id):
    return mutate_use(usage_id, account_id=account_id, operation=settle_release)


EXTENSION_FIELDS = {"request_id", "expected_end_at", "duration_minutes"}


def extension_input(payload):
    request_id = parse_request_id(payload.get("request_id"))
    if request_id is None:
        raise ValueError("请提供有效的请求编号（UUID）")
    try:
        expected_end = parse_start(payload.get("expected_end_at"), datetime.min.replace(tzinfo=UTC))
    except ValueError:
        raise ValueError("请提供带时区的当前确认结束时间") from None
    duration = payload.get("duration_minutes")
    if isinstance(duration, str) and duration.isascii() and duration.isdecimal():
        digits = duration.lstrip("0")
        if len(digits) <= 19:
            duration = int(digits or "0")
    if type(duration) is not int or not 1 <= duration <= 9_223_372_036_854_775_807:
        raise ValueError("续用时长须为正整数分钟")
    return request_id, expected_end, duration


def extension_conflicts(usage, end_at, checked_at):
    intake = SimpleNamespace(
        account_id=usage.user_id, device_id=usage.device_id,
        start_at=usage.end_at, end_at=end_at, start_mode="extension", change_reservation_id=None,
    )
    queries = list(conflict_queries(intake))
    queries[3] = queries[3].exclude(pk=usage.pk)
    return list(conflicts_for(intake, active_conflict_sources(queries, checked_at)))


def settle_extension(usage, checked_at, *, account_id, request_id, expected_end, duration, received_at):
    previous = DeviceUseExtension.objects.filter(account_id=account_id, request_id=request_id).first()
    if previous is not None:
        if (previous.usage_id, previous.expected_end_at, previous.duration_minutes) != (usage.pk, expected_end, duration):
            raise UsageActionError("REQUEST_ID_ALREADY_USED", "请求编号已绑定其他参数，请作为新申请提交", 409)
        return (200 if previous.result["code"] == "USE_EXTENDED" else 409), previous.result

    result = {
        "request_id": str(request_id), "received_at": received_at.isoformat(), "decided_at": checked_at.isoformat(),
    }
    remaining = use_data(usage)["remaining_extension_minutes"]
    rejection = None
    conflicts = []
    # Intake at the exact endpoint never enters the conflict/eligibility business checks.
    if received_at >= usage.end_at:
        rejection = ("EXTENSION_DEADLINE_PASSED", "已到确认结束，无法申请续用")
    elif usage.released_at is not None or checked_at < usage.start_at:
        rejection = ("USE_NOT_ACTIVE", "该用卡记录当前不在使用中")
    elif expected_end != usage.end_at:
        rejection = ("STALE_USE_END", "确认结束已变更，请刷新用卡后核对，已保留续用时长")
    elif duration > remaining:
        rejection = ("DURATION_LIMIT", f"按时长限制最多还可申请 {remaining} 分钟")
    elif usage.end_at > datetime.max.replace(tzinfo=UTC) - timedelta(minutes=duration):
        rejection = ("END_OUT_OF_RANGE", "续用结束超出支持的日期范围")
    else:
        extended_end = usage.end_at + timedelta(minutes=duration)
        conflicts = extension_conflicts(usage, extended_end, checked_at)
        fault = DeviceIssue.objects.filter(
            effective_issue_at(checked_at), device_id=usage.device_id, kind=DeviceIssue.Kind.FAULT,
        ).filter(Q(end_at__isnull=True) | Q(end_at__gt=checked_at), start_at__lte=checked_at).exists()
        waiting = DeviceWait.objects.filter(
            device_id=usage.device_id, status=DeviceWait.Status.WAITING,
        ).exclude(user_id=account_id).exists()
        if fault:
            rejection = ("FAULT", "设备故障")
        elif waiting:
            rejection = ("WAITING_PRIORITY", "已有组员等待此 GPU，暂不能续用")
        elif conflicts:
            rejection = (conflicts[0]["code"], conflicts[0]["message"])

    if rejection is not None:
        result.update(code="USE_EXTENSION_REJECTED", reason_code=rejection[0], message=rejection[1],
                      conflicts=conflicts, remaining_extension_minutes=remaining)
        status = 409
    else:
        usage.initial_confirmed_end_at = usage.initial_confirmed_end_at or usage.end_at
        usage.end_at = extended_end
        usage.save(update_fields=["initial_confirmed_end_at", "end_at"])
        current = use_data(usage)
        result.update(code="USE_EXTENDED", message="已确认续用", usage=current, approved_minutes=duration,
                      confirmed_duration_minutes=current["confirmed_duration_minutes"])
        status = 200
    DeviceUseExtension.objects.create(
        usage=usage, account_id=account_id, request_id=request_id, expected_end_at=expected_end,
        duration_minutes=duration, received_at=received_at, decided_at=checked_at, result=result,
    )
    return status, result


def extend_use(usage_id, *, account_id, payload, received_at):
    request_id, expected_end, duration = extension_input(payload)
    return mutate_use(usage_id, account_id=account_id, operation=lambda usage, checked_at: settle_extension(
        usage, checked_at, account_id=account_id, request_id=request_id, expected_end=expected_end,
        duration=duration, received_at=received_at,
    ))
