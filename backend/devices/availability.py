from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Count, F, Q
from django.db.models.expressions import RawSQL

from .models import ClaimHold, DeviceIssue, DeviceUse, DeviceWait, GroupContact, Reservation


STATUS_LABELS = {
    "UNAVAILABLE": "设备不可用",
    "CONFLICT": "存在已登记冲突",
    "NEEDS_CONFIRMATION": "信息需确认",
    "NO_KNOWN_CONFLICT": "未发现已登记冲突",
}
STATUS_PRIORITY = {status: rank for rank, status in enumerate(STATUS_LABELS)}
REASON_MESSAGES = {
    "MAINTENANCE": "设备维护",
    "FAULT": "设备故障",
    "RESERVATION_OVERLAP": "与已确认预约重叠",
    "HOLD_OVERLAP": "与有效领取预留重叠",
    "USE_OVERLAP": "与当前用卡的确认时段重叠",
    "ESTIMATE_ELAPSED_UNRELEASED": "预计结束时间已到，实际是否释放待确认",
    "CONFIRMED_END_UNRELEASED": "确认时段已结束且未释放",
    "ESTIMATE_MISSING": "未填写，需联系确认",
    "ESTIMATE_STALE": "预计结束信息较旧，需联系确认",
    "ESTIMATE_AFTER_START": "预计结束晚于查询开始",
    "RELEASE_PENDING_VERIFICATION": "释放待核实",
}


def period_data(start, end):
    return {"start_at": start.isoformat(), "end_at": end.isoformat() if end is not None else None}


def reason_data(code, status, **fields):
    return {"code": code, "status": status, "message": REASON_MESSAGES[code], **fields}


def overlap_data(record, start, end):
    return {
        "period": period_data(record.start_at, record.end_at),
        "overlap": period_data(max(start, record.start_at), min(end, record.end_at) if record.end_at else end),
    }


def overlapping_period(start, end):
    return Q(start_at__lt=end) & (Q(end_at__gt=start) | Q(end_at__isnull=True))


def effective_issue_at(checked_at):
    return Q(status=DeviceIssue.Status.ACTIVE) & (Q(recovered_at__isnull=True) | Q(recovered_at__gt=checked_at)) & (
        Q(kind=DeviceIssue.Kind.MAINTENANCE) | Q(kind=DeviceIssue.Kind.FAULT, start_at__lte=checked_at)
    )


def issue_end(issue):
    ends = [at for at in (issue.end_at, issue.recovered_at) if at is not None]
    return min(ends) if ends else None


def recorded_issues(device_id):
    # An inactive legacy row without a recorded recovery has no proven active interval.
    return DeviceIssue.objects.filter(Q(status="ACTIVE") | Q(recovered_at__isnull=False), device_id=device_id)


def current_faults(device_id, checked_at):
    return DeviceIssue.objects.filter(effective_issue_at(checked_at),
        Q(end_at__gt=checked_at) | Q(end_at__isnull=True), kind="FAULT", device_id=device_id)


def current_use_at(checked_at):
    return Q(start_at__lte=checked_at) & (Q(released_at__isnull=True) | Q(released_at__gt=checked_at))


def handoff_pending_at(checked_at):
    return current_use_at(checked_at) | Q(release_pending_verification=True, start_at__lte=checked_at)


def can_handoff(device_id, checked_at):
    if DeviceUse.objects.filter(handoff_pending_at(checked_at), device_id=device_id).exists():
        return False
    return not DeviceIssue.objects.filter(
        effective_issue_at(checked_at),
        Q(end_at__gt=checked_at) | Q(end_at__isnull=True),
        device_id=device_id,
        start_at__lte=checked_at,
    ).exists()


def valid_hold_at(checked_at):
    # An authenticated claim can be waiting for the GPU lock while its original
    # READY hold reaches expiry. All writers/readers share this bounded ingress
    # protection; a new reservation cannot slip through before intake commits.
    ingress = RawSQL("""
        SELECT a.hold_id FROM devices_claimallocation a
        JOIN devices_claimhold h ON h.id=a.hold_id
        JOIN pg_locks gate ON gate.classid=34100::oid
            AND gate.objid=(a.id %% 2147483647)::oid
            AND gate.locktype='advisory' AND gate.objsubid=2
            AND gate.mode='ShareLock' AND gate.granted
            AND gate.database=(SELECT oid FROM pg_database WHERE datname=current_database())
        LEFT JOIN pg_locks sec ON sec.pid=gate.pid AND sec.classid=34101::oid
            AND sec.locktype='advisory' AND sec.objsubid=2 AND sec.granted
        LEFT JOIN pg_locks micro ON micro.pid=gate.pid AND micro.classid=34102::oid
            AND micro.locktype='advisory' AND micro.objsubid=2 AND micro.granted
        LEFT JOIN pg_stat_activity holder ON holder.pid=gate.pid
        WHERE a.active AND h.status='READY'
          AND ((sec.objid IS NULL OR micro.objid IS NULL)
               AND clock_timestamp()-holder.query_start < %s::interval
            OR to_timestamp(sec.objid::bigint) + micro.objid::bigint * interval '1 microsecond'
                 >= a.visible_at
               AND to_timestamp(sec.objid::bigint) + micro.objid::bigint * interval '1 microsecond'
                 < a.expires_at
               AND to_timestamp(sec.objid::bigint) + micro.objid::bigint * interval '1 microsecond'
                 <= %s
               AND to_timestamp(sec.objid::bigint) + micro.objid::bigint * interval '1 microsecond'
                 + %s::interval > %s)
    """, [settings.CLAIM_PROCESSING, checked_at, settings.CLAIM_PROCESSING, checked_at])
    return Q(visible_at__lte=checked_at) & (
        Q(status=ClaimHold.Status.READY, expires_at__gt=checked_at)
        | Q(status=ClaimHold.Status.PROCESSING, processing_started_at__gte=F("visible_at"),
            processing_started_at__lt=F("expires_at"), processing_started_at__lte=checked_at,
            processing_deadline_at__gt=checked_at)
        | Q(pk__in=ingress)
    )


def person_data(user):
    return {"id": user.pk, "name": user.get_full_name().strip() or user.get_username()}


def contact_data(user, contacts):
    if user is None or not user.is_active:
        return None
    return {"user_id": user.pk, "name": person_data(user)["name"], "value": contacts.get(user.pk)}


def visible_contacts(user_ids):
    return {
        user_id: value.strip() for user_id, value in GroupContact.objects.filter(
            user_id__in=user_ids, user__is_active=True, visible_to_group=True,
        ).values_list("user_id", "value") if value.strip()
    }


def optional_timestamp(value):
    return value.isoformat() if value is not None else None


def current_use_reasons(use, *, queried_at, start, end, contacts, stale_after):
    fields = {
        "person": person_data(use.user),
        "contact": contact_data(use.user, contacts),
        "period": period_data(use.start_at, use.end_at),
        "estimated_end_at": optional_timestamp(use.estimated_end_at),
        "estimate_updated_at": optional_timestamp(use.estimate_updated_at),
    }
    if use.release_pending_verification:
        yield reason_data("RELEASE_PENDING_VERIFICATION", "NEEDS_CONFIRMATION", **fields)
    if use.released_at is not None and use.released_at <= queried_at:
        return
    if use.start_at < end and use.end_at > start:
        yield reason_data("USE_OVERLAP", "CONFLICT", **(fields | overlap_data(use, start, end)))

    estimate = use.estimated_end_at
    conditions = (
        ("ESTIMATE_ELAPSED_UNRELEASED", estimate is not None and estimate <= queried_at),
        ("CONFIRMED_END_UNRELEASED", use.end_at <= queried_at),
        ("ESTIMATE_MISSING", estimate is None),
        ("ESTIMATE_STALE", use.estimate_updated_at is not None and queried_at - use.estimate_updated_at >= stale_after),
        ("ESTIMATE_AFTER_START", estimate is not None and estimate > start),
    )
    for code, applies in conditions:
        if applies:
            yield reason_data(code, "NEEDS_CONFIRMATION", **fields)


def build_availability(devices, *, queried_at, start, end):
    if not devices:
        return {}

    reasons = {device.pk: [] for device in devices}
    handoff_ends = dict.fromkeys(reasons, end)
    device_ids = list(reasons)
    waiting_counts = dict(
        DeviceWait.objects.filter(device_id__in=device_ids, status=DeviceWait.Status.WAITING)
        .order_by().values("device_id").annotate(total=Count("pk")).values_list("device_id", "total")
    )

    issues = list(DeviceIssue.objects.filter(
        overlapping_period(start, end), effective_issue_at(queried_at), device_id__in=device_ids,
    ).order_by("start_at", "pk"))
    uses = list(DeviceUse.objects.filter(
        handoff_pending_at(queried_at), device_id__in=device_ids,
    ).select_related("user").order_by("start_at", "pk"))
    assigned_admin_ids = {device.pk: device.administrator_id for device in devices}
    administrators = get_user_model().objects.filter(
        pk__in={assigned_admin_ids[issue.device_id] for issue in issues} - {None},
        is_active=True, groups__name="admin",
    ).in_bulk()
    contact_ids = {use.user_id for use in uses} | administrators.keys()
    contacts = visible_contacts(contact_ids)

    for issue in issues:
        handoff_ends[issue.device_id] = min(handoff_ends[issue.device_id], issue.start_at)
        administrator = administrators.get(assigned_admin_ids[issue.device_id])
        reason = reason_data(issue.kind, "UNAVAILABLE", **overlap_data(issue, start, end),
                             contact=contact_data(administrator, contacts))
        if issue.detail.strip():
            reason["detail"] = issue.detail
        if issue.end_at is None:
            reason["message"] += "，恢复时间待确认"
        reasons[issue.device_id].append(reason)

    reservations = Reservation.objects.filter(
        device_id__in=device_ids, status=Reservation.Status.CONFIRMED, start_at__lt=end, end_at__gt=start,
    )
    holds = ClaimHold.objects.filter(
        valid_hold_at(queried_at), device_id__in=device_ids, start_at__lt=end, end_at__gt=start,
    )
    for records, code in ((reservations, "RESERVATION_OVERLAP"), (holds, "HOLD_OVERLAP")):
        for record in records.select_related("user").order_by("start_at", "pk"):
            handoff_ends[record.device_id] = min(handoff_ends[record.device_id], record.start_at)
            reason = reason_data(code, "CONFLICT", **overlap_data(record, start, end))
            if code == "RESERVATION_OVERLAP":
                reason["reservation_id"] = record.pk
            if record.person_visible_to_group:
                reason["person"] = person_data(record.user)
            reasons[record.device_id].append(reason)

    stale_after = timedelta(minutes=settings.ESTIMATE_STALE_MINUTES)
    for use in uses:
        handoff_ends[use.device_id] = start
        reasons[use.device_id].extend(current_use_reasons(
            use, queried_at=queried_at, start=start, end=end, contacts=contacts, stale_after=stale_after,
        ))

    result = {}
    for device_id, device_reasons in reasons.items():
        device_reasons.sort(key=lambda reason: (STATUS_PRIORITY[reason["status"]],
                                               reason["code"] != "ESTIMATE_ELAPSED_UNRELEASED"))
        status = device_reasons[0]["status"] if device_reasons else "NO_KNOWN_CONFLICT"
        result[device_id] = {
            "status": status,
            "label": STATUS_LABELS[status],
            "waiting_count": waiting_counts.get(device_id, 0),
            "reasons": device_reasons,
            "handoff_window": period_data(start, handoff_ends[device_id]) if start < handoff_ends[device_id] else None,
        }
    return result
