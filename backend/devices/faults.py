"""Account-bound fault reports and repairs. A repair always addresses one issue."""
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from . import claims, matching, starts
from .application import same_payload, valid_device_id
from .availability import can_handoff, current_faults, current_use_at, issue_end, optional_timestamp
from .maintenance import fail, identity, request_uuid
from .models import Device, DeviceIssue, DeviceUse, DeviceWait, FaultRequest, Notification, Reservation
from .waiting import QUOTA_STATUSES


def fault_data(issue, checked_at):
    end = issue_end(issue)
    active = (issue.status == DeviceIssue.Status.ACTIVE and issue.start_at <= checked_at
              and (end is None or checked_at < end))
    return {"id": issue.pk, "device_id": issue.device_id, "active": active, "reason": issue.detail,
            "reported_by_id": issue.reported_by_id, "start_at": issue.start_at.isoformat(),
            "end_at": optional_timestamp(issue.end_at), "recovered_at": optional_timestamp(issue.recovered_at),
            "repaired_by_id": issue.repaired_by_id, "repair_result": issue.repair_result}


def _description(payload, key):
    text = payload.get(key)
    if not isinstance(text, str) or not text.strip() or "\x00" in text:
        fail("INVALID_INPUT", "请填写故障原因或修复结果", 400)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        fail("INVALID_INPUT", "故障描述含无效字符", 400)
    return text.strip()


def _notify(issue, checked_at):
    recipients = set(DeviceUse.objects.filter(current_use_at(checked_at),
        device_id=issue.device_id).values_list("user_id", flat=True))
    recipients.update(DeviceWait.objects.filter(device_id=issue.device_id, status__in=QUOTA_STATUSES)
                      .values_list("user_id", flat=True))
    for reservation in Reservation.objects.filter(device_id=issue.device_id, status="CONFIRMED",
            started_at__isnull=True, end_at__gt=checked_at).select_related("device"):
        window = starts.registration_window(reservation, checked_at)
        if (not starts.window_due(reservation, window, checked_at)
                or reservation.start_requests.filter(status="PROCESSING", processing_deadline__gt=checked_at).exists()
                or starts.timely_ingress(reservation, checked_at, None)):
            recipients.add(reservation.user_id)
    members = get_user_model().objects.filter(pk__in=recipients, is_active=True, groups__name="member")
    Notification.objects.bulk_create([Notification(recipient_id=uid, device_id=issue.device_id, issue=issue,
        kind=Notification.Kind.FAULT, trigger_at=issue.start_at, created_at=checked_at, event_key=f"FAULT:{issue.pk}")
        for uid in members.values_list("pk", flat=True)])


def change_fault(payload, actor_id, *, issue_id=None):
    request_id = request_uuid(payload)
    original_device = FaultRequest.objects.filter(actor_id=actor_id, request_id=request_id).values_list("device_id", flat=True).first()
    if original_device is not None:
        device_id = original_device
    elif issue_id is None:
        device_id = payload.get("device_id")
        if not valid_device_id(device_id):
            fail("INVALID_INPUT", "请提供有效设备编号", 400)
    else:
        if not valid_device_id(issue_id):
            fail("FAULT_NOT_FOUND", "找不到原故障记录", 404)
        device_id = DeviceIssue.objects.filter(pk=issue_id, kind="FAULT").values_list("device_id", flat=True).first()
        if device_id is None:
            fail("FAULT_NOT_FOUND", "找不到原故障记录", 404)
    with transaction.atomic():
        device = Device.objects.select_for_update(no_key=True).get(pk=device_id)
        involved = {actor_id}
        involved.update(Reservation.objects.filter(device=device, status="CONFIRMED").values_list("user_id", flat=True))
        involved.update(DeviceUse.objects.filter(device=device).filter(Q(released_at__isnull=True)
            | Q(release_pending_verification=True)).values_list("user_id", flat=True))
        accounts = matching._lock_waits(device_id, extra_accounts=involved)
        identity(accounts[actor_id], "admin")
        previous = FaultRequest.objects.filter(actor_id=actor_id, request_id=request_id).first()
        if previous is not None:
            if (previous.device_id != device_id or previous.target_issue_id != issue_id
                    or not same_payload(previous.original_payload, payload)):
                fail("REQUEST_ID_ALREADY_USED", "原编号已绑定其他故障操作", 409)
            return previous.http_status, previous.result
        description = _description(payload, "reason" if issue_id is None else "repair_result")
        checked_at = now()
        if matching.clock_uncertain(device_id, checked_at):
            fail("FAULT_CLOCK_UNCERTAIN", "服务器时间早于已登记事实，请保留原编号稍后重试", 503)
        status = 200
        common = {"request_id": str(request_id), "decided_at": checked_at.isoformat(), "device_id": device_id}
        if issue_id is None:
            issue = current_faults(device_id, checked_at).order_by("start_at", "pk").first()
            if issue is None:
                issue = DeviceIssue.objects.create(device=device, kind="FAULT", start_at=checked_at,
                    detail=description, reported_by_id=actor_id)
                claims.reconcile_queue(device, checked_at)
                _notify(issue, checked_at)
                code, message = "FAULT_REPORTED", "已登记设备故障"
            else:
                status, code, message = 409, "FAULT_ALREADY_ACTIVE", "该设备已有未修复的故障"
        else:
            issue = DeviceIssue.objects.get(pk=issue_id, kind="FAULT", device=device)
            if checked_at < issue.start_at:
                fail("FAULT_CLOCK_UNCERTAIN", "服务器时间早于故障登记时刻，请保留原编号稍后重试", 503)
            if not fault_data(issue, checked_at)["active"]:
                status, code, message = 409, "FAULT_ALREADY_CLOSED", "本次故障已结束，请核对原记录"
            else:
                # Capture a missed start (including an old fault without an action receipt)
                # before ending its interval. All changes commit with the original repair.
                claims.reconcile_queue(device, checked_at)
                issue.recovered_at, issue.status = checked_at, DeviceIssue.Status.INACTIVE
                issue.repaired_by_id, issue.repair_result = actor_id, description
                issue.save(update_fields=["recovered_at", "status", "repaired_by", "repair_result"])
                if claims.resume_affected(device_id, checked_at):
                    transaction.on_commit(lambda: claims._rematch(device_id), robust=True)
                code, message = "FAULT_REPAIRED", "已登记修复结果"
        result = {**common, "code": code, "message": message, "fault": fault_data(issue, checked_at),
                  "can_handoff": can_handoff(device_id, checked_at)}
        FaultRequest.objects.create(actor_id=actor_id, request_id=request_id, device=device,
            target_issue_id=issue_id, original_payload=payload, http_status=status, result=result)
        return status, result
