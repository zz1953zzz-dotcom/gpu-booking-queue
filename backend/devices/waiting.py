"""Explicit, synchronous wait registration. No slot, hold or notification is created."""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Case, Max, Prefetch, Q, When
from django.utils.timezone import now

from .application import InvalidApplication, parse_request_id, same_payload, valid_device_id
from .availability import issue_end
from .models import ClaimAllocation, Device, DeviceIssue, DeviceWait, WaitIssueImpact, WaitRequest
from .search import positive_duration_digits


WAIT_FIELDS = {"request_id", "device_id", "duration_minutes"}
QUOTA_STATUSES = ["WAITING", "READY", "PROCESSING", "AFFECTED"]


class RequestIdAlreadyUsed(Exception):
    pass


class AccountNotMember(Exception):
    pass


def normalize_wait(payload):
    errors = {}
    if not valid_device_id(payload.get("device_id")):
        errors["device_id"] = "设备编号须为有效的正整数"
    request_id = parse_request_id(payload.get("request_id"))
    if request_id is None:
        errors["request_id"] = "请提供有效的请求编号（UUID）"
    raw_duration = payload.get("duration_minutes")
    if type(raw_duration) is int:
        raw_duration = str(raw_duration)
    digits = positive_duration_digits(raw_duration)
    maximum = settings.APPLICATION_MAX_DURATION_MINUTES
    duration = int(digits) if 0 < len(digits) <= len(str(maximum)) else None
    if duration is None or duration > maximum:
        errors["duration_minutes"] = f"预计使用时长须为 1–{maximum} 分钟的整数"
    if errors:
        raise InvalidApplication(errors)
    return request_id, payload["device_id"], duration


def wait_data(record, *, request_id=None):
    allocations = getattr(record, "current_allocations", [])
    impacts = getattr(record, "latest_impacts", [])
    return {
        "id": record.pk, "device_id": record.device_id,
        "server": record.device.server.name, "gpu_identifier": record.device.gpu_identifier,
        "duration_minutes": record.duration_minutes, "status": record.status,
        "registered_at": record.registered_at.isoformat() if record.registered_at else None,
        "sequence": record.sequence,
        "request_id": str(request_id) if request_id else None,
        "allocation": allocation_data(allocations[0]) if allocations else None,
        **({"affected_issue": {"id": impacts[0].issue_id, "kind": impacts[0].issue.kind,
                               "reason": impacts[0].issue.detail}} if impacts else {}),
    }


def allocation_data(allocation):
    record = allocation.wait
    return {"id": allocation.pk, "wait_id": record.pk, "device_id": record.device_id,
            "server": record.device.server.name, "gpu_identifier": record.device.gpu_identifier,
            "duration_minutes": record.duration_minutes, "status": allocation.hold.status,
            "received_at": allocation.received_at.isoformat() if allocation.received_at else None,
            "processing_deadline": allocation.processing_deadline.isoformat() if allocation.processing_deadline else None,
            "outcome": allocation.outcome or None, "result": allocation.result,
            "visible_at": allocation.visible_at.isoformat(), "expires_at": allocation.expires_at.isoformat(),
            "window_seconds": allocation.window_seconds,
            "start_at": allocation.hold.start_at.isoformat(), "end_at": allocation.hold.end_at.isoformat(),
            "notification_id": allocation.notification.pk,
            "notification": "已有领取机会，请核对领取信息",
            "detail_url": f"/api/claim-allocations/{allocation.pk}/",
            "eligible_since": allocation.eligible_since.isoformat() if allocation.eligible_since else None}


def request_data(receipt):
    return {"request_id": str(receipt.request_id), "original_payload": receipt.original_payload,
            "result": receipt.result}


def own_waits(account_id, checked_at=None):
    at = checked_at or now()
    impacts = WaitIssueImpact.objects.select_related("issue").annotate(current=Case(When(
        (Q(issue__end_at__gt=at) | Q(issue__end_at__isnull=True))
        & (Q(issue__recovered_at__gt=at) | Q(issue__recovered_at__isnull=True)),
        issue__status="ACTIVE", issue__start_at__lte=at, then=1), default=0))
    return DeviceWait.objects.filter(user_id=account_id).select_related(
        "device__server", "join_request",
    ).prefetch_related(Prefetch("allocations", queryset=ClaimAllocation.objects.select_related(
        "wait__device__server", "hold", "notification").order_by("-visible_at", "-pk")[:1],
        to_attr="current_allocations"), Prefetch("issue_impacts", queryset=impacts.order_by(
            "-current", "-issue__start_at", "-issue_id")[:1], to_attr="latest_impacts")
    ).order_by("registered_at", "sequence", "pk")


def join_wait(payload, *, account_id):
    # A valid old UUID must be compared before validating changed fields: an
    # altered replay never reveals the original payload or creates a new row.
    request_id = parse_request_id(payload.get("request_id"))
    device_id = payload.get("device_id")
    if request_id:
        if not get_user_model().objects.filter(pk=account_id, is_active=True, groups__name="member").exists():
            raise AccountNotMember
        original = WaitRequest.objects.filter(account_id=account_id, request_id=request_id).first()
        if original:
            if not same_payload(original.original_payload, payload):
                raise RequestIdAlreadyUsed
            return original.http_status, original.result
    with transaction.atomic():
        device = None
        if valid_device_id(device_id):
            device = Device.objects.select_for_update(of=("self",)).select_related("server").filter(pk=device_id).first()
        account = get_user_model().objects.select_for_update().filter(pk=account_id).first()
        if account is None or not account.is_active or not account.groups.filter(name="member").exists():
            raise AccountNotMember
        receipt = WaitRequest.objects.select_for_update().filter(
            account_id=account_id, request_id=request_id,
        ).first() if request_id else None
        if receipt:
            if not same_payload(receipt.original_payload, payload):
                raise RequestIdAlreadyUsed
            return receipt.http_status, receipt.result
        request_id, device_id, duration = normalize_wait(payload)
        # The account lock serializes cross-GPU joins, including legacy rows
        # whose registration metadata is null. Never rewrite those rows.
        active = list(DeviceWait.objects.select_for_update().filter(
            user_id=account_id, status__in=QUOTA_STATUSES,
        ).order_by("pk"))
        history = DeviceWait.objects.filter(
            Q(device_id=device_id) | Q(user_id=account_id),
        ).aggregate(registered_at=Max("registered_at"), sequence=Max("sequence"))
        issues = list(DeviceIssue.objects.filter(device_id=device_id, status="ACTIVE").order_by(
            "kind", "start_at", "pk")) if device and not active else []
        def blocking_issue(at):
            return next((issue for issue in issues if issue.start_at <= at
                         and (issue_end(issue) is None or at < issue_end(issue))), None)
        checked_at = now()
        from .matching import clock_uncertain
        if ((history["registered_at"] is not None and checked_at <= history["registered_at"])
                or (device is not None and clock_uncertain(device.pk, checked_at))):
            return 503, {"code": "WAIT_CLOCK_UNCERTAIN", "request_id": str(request_id),
                         "message": "服务器时间暂不能确认排队顺序，暂未登记，请保留原编号稍后重试"}
        rejection = None
        issue_data = None
        record = issue = None
        if device is None:
            rejection = ("DEVICE_NOT_FOUND", "设备不存在，不能加入等待")
        elif active:
            rejection = ("WAIT_QUOTA_OCCUPIED", "已有等待占用名额，请先取消原等待")
        else:
            issue = blocking_issue(checked_at)
            if issue is None:
                with transaction.atomic():
                    record = DeviceWait.objects.create(device=device, user=account, status=DeviceWait.Status.WAITING,
                        duration_minutes=duration, registered_at=checked_at, sequence=(history["sequence"] or 0)+1)
                    if issues:
                        written_at = now()
                        if written_at < checked_at:
                            transaction.set_rollback(True)
                            return 503, {"code": "WAIT_CLOCK_UNCERTAIN", "request_id": str(request_id),
                                         "message": "服务器时间暂不能确认排队顺序，请保留原编号稍后重试"}
                        issue = blocking_issue(written_at)
                        if issue:
                            transaction.set_rollback(True)
                            record = None
                        elif written_at != checked_at:
                            record.registered_at = written_at
                            record.save(update_fields=["registered_at"])
                        checked_at = written_at
        if issue:
            label = "维护" if issue.kind == DeviceIssue.Kind.MAINTENANCE else "设备故障"
            rejection = (issue.kind, f"{label}，不能加入等待")
            issue_data = {"kind": issue.kind, "detail": issue.detail, "start_at": issue.start_at.isoformat(),
                          "end_at": issue.end_at.isoformat() if issue.end_at else None,
                          "recovered_at": issue.recovered_at.isoformat() if issue.recovered_at else None}
        if rejection:
            status = 409
            result = {"code": "WAIT_REJECTED", "request_id": str(request_id),
                      "reason_code": rejection[0], "message": rejection[1]}
            if issue_data:
                result["issue"] = issue_data
        else:
            status = 201
            result = {"code": "WAIT_JOINED", "message": "已加入等待", "request_id": str(request_id),
                      "wait": wait_data(record, request_id=request_id)}
        WaitRequest.objects.create(account=account, request_id=request_id, original_payload=payload,
                                   wait=record, decided_at=checked_at, http_status=status, result=result)
        return status, result
