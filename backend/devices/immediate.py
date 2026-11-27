from django.conf import settings
from django.db.models import Q

from .availability import REASON_MESSAGES, contact_data, issue_end, period_data, recorded_issues, valid_hold_at, visible_contacts
from .models import ClaimAllocation, ClaimHold, DeviceUse, DeviceWait


def handoff_records(intake):
    return DeviceUse.objects.filter(device_id=intake.device_id).filter(
        Q(released_at__isnull=True) | Q(release_pending_verification=True)
        | Q(released_at__gt=intake.received_at) | Q(release_verified_at__gt=intake.received_at),
    )


def waiting_records(intake):
    return DeviceWait.objects.filter(
        status__in=["WAITING", "AFFECTED", "READY", "PROCESSING"],
        device_id=intake.device_id,
        registered_at__lte=intake.received_at, sequence__gt=0,
        duration_minutes__gt=0,
    )


def handoff_rejection(handoffs, checked_at):
    previous = handoffs.filter(start_at__lte=checked_at).select_related("user").order_by("-start_at", "-pk").first()
    if previous is not None:
        fields = {"contact": contact_data(previous.user, visible_contacts([previous.user_id])),
                  "waiting_option": True}
        if previous.release_pending_verification:
            code = "RELEASE_PENDING_VERIFICATION"
            return code, REASON_MESSAGES[code], fields
        if previous.released_at is None:
            return "USE_NOT_RELEASED", "前一位尚未登记释放，暂无法开始", fields
        return "HANDOFF_AFTER_RECEIPT", "请重新提交立即使用申请", fields
    return None


def elapsed_conflict_sources(intake, queries, checked_at):
    issues, _, holds, uses = queries
    received_at = intake.received_at
    # A hold can move from ready to timely processing while this application waits for the lock.
    processing_after_receipt = Q(
        status=ClaimHold.Status.PROCESSING, visible_at__lte=received_at, expires_at__gt=received_at,
        processing_started_at__gt=received_at, processing_deadline_at__lte=checked_at,
    )
    elapsed_holds = holds.filter(valid_hold_at(received_at) | processing_after_receipt).exclude(
        valid_hold_at(checked_at),
    )
    elapsed_uses = uses.exclude(device_id=intake.device_id).filter(
        released_at__gt=received_at, released_at__lte=checked_at,
    )
    return (
        (issues.filter(recovered_at__gt=received_at, recovered_at__lte=checked_at), None, None, issue_end),
        (elapsed_holds, "HOLD_OVERLAP", None,
         lambda hold: hold.processing_deadline_at if hold.status == ClaimHold.Status.PROCESSING else hold.expires_at),
        (elapsed_uses, "USE_OVERLAP", "OWN_USE_OVERLAP", lambda use: use.released_at),
    )


def waiting_selection(waiting, checked_at, device_id):
    from .claims import ingress_clocks, interruption
    from .matching import select_candidate
    candidates = waiting.filter(user__is_active=True, user__groups__name="member").distinct()
    pending = list(ClaimAllocation.objects.filter(active=True,
        wait__in=candidates.filter(status__in=["READY", "PROCESSING"])))
    returning = []
    if pending:
        issues = list(recorded_issues(device_id).filter(start_at__lte=checked_at).order_by("start_at", "pk"))
        for allocation in pending:
            # A timely claim can still be waiting on our GPU lock. Evaluate its
            # real processing bound without mutating the original allocation.
            receipts, _ = ingress_clocks(allocation)
            if receipts and (allocation.received_at is None or min(receipts) < allocation.received_at):
                allocation.received_at = min(receipts)
                allocation.processing_deadline = allocation.received_at + settings.CLAIM_PROCESSING
            if (interruption(allocation, issues, checked_at)
                    or allocation.processing_deadline is not None and allocation.processing_deadline <= checked_at):
                returning.append(allocation.wait_id)
    eligible = candidates.filter(Q(status__in=["WAITING", "AFFECTED"]) | Q(pk__in=returning))
    return select_candidate(device_id, checked_at, waiting=eligible)


def confirm_use(intake, device):
    usage = DeviceUse.objects.create(
        device=device, user_id=intake.account_id, start_at=intake.start_at, end_at=intake.end_at,
    )
    intake.usage = usage
    return {
        "code": "USE_CONFIRMED", "message": "已登记开始",
        "usage": {
            "id": usage.pk, "device_id": device.pk,
            "server": device.server.name, "gpu_identifier": device.gpu_identifier, "status": "IN_USE",
            **period_data(usage.start_at, usage.end_at),
        },
    }


def reject_use(intake, reason_code, message, conflicts, **fields):
    return {
        "code": "USE_REJECTED", "reason_code": reason_code, "message": message, "conflicts": conflicts,
        "requested_period": period_data(intake.start_at, intake.end_at),
        **fields,
    }
