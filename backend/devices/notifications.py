"""Durable reminders, serialized with every use and reservation write by the GPU lock."""
from datetime import timezone

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from . import faults, starts, uses
from .availability import contact_data, visible_contacts
from .models import Device, DeviceUse, Notification, PendingAdminReminder, Reservation
from .reservations import lock_devices


ADMIN_KINDS = [Notification.Kind.ADMIN_BLOCKED, Notification.Kind.ADMIN_OVERDUE]
MESSAGES = {
    Notification.Kind.USE_OVERDUE: "确认时段已结束，尚未登记释放，请登记释放",
    Notification.Kind.RESERVATION_BLOCKED: "前一位尚未登记释放",
    Notification.Kind.ADMIN_BLOCKED: "预约因前一位尚未登记释放而受阻，请核对交接",
    Notification.Kind.ADMIN_OVERDUE: "确认结束已满提醒时限，仍未登记释放，请核实",
}


class SkipDevice(Exception):
    pass


def scan_device(device_id):
    try:
        with transaction.atomic():
            device = lock_devices([device_id], skip_locked=True).get(device_id)
            if device is None:
                return
            # Discover the complete account set only after holding the common GPU lock.
            pending = list(PendingAdminReminder.objects.filter(device_id=device_id, delivered_at__isnull=True))
            use_query = DeviceUse.objects.filter(device_id=device_id).filter(
                Q(released_at__isnull=True) | Q(release_pending_verification=True) | Q(pk__in=[event.usage_id for event in pending]),
            )
            reservation_query = Reservation.objects.filter(device_id=device_id).filter(
                Q(status__in=[Reservation.Status.CONFIRMED, Reservation.Status.UNABLE_TO_START], started_at__isnull=True)
                | Q(pk__in=[event.reservation_id for event in pending if event.reservation_id]),
            )
            def routed_admins():
                valid = get_user_model().objects.filter(is_active=True, groups__name="admin")
                if device.administrator_id and valid.filter(pk=device.administrator_id).exists():
                    return {device.administrator_id}
                return set(valid.values_list("pk", flat=True))

            admin_ids = routed_admins()
            account_ids = set(use_query.values_list("user_id", flat=True)) | set(
                reservation_query.values_list("user_id", flat=True),
            ) | admin_ids
            accounts = {account.pk: account for account in get_user_model().objects.filter(
                pk__in=account_ids,
            ).order_by("pk").select_for_update(no_key=True, skip_locked=True)}
            if accounts.keys() != account_ids:
                raise SkipDevice
            # Re-read roles after account locks; missing admins leave original facts available for a later sweep.
            recipients = routed_admins()
            if not recipients.issubset(accounts):
                # Routing expanded while acquiring locks. Next sweep discovers the full ordered set.
                raise SkipDevice
            use_ids = set(use_query.values_list("pk", flat=True))
            reservation_ids = set(reservation_query.values_list("pk", flat=True))
            current_uses = list(use_query.order_by("pk").select_for_update(no_key=True, skip_locked=True))
            reservations = list(reservation_query.order_by("pk").select_for_update(no_key=True, skip_locked=True))
            if {item.pk for item in current_uses} != use_ids or {item.pk for item in reservations} != reservation_ids:
                raise SkipDevice
            checked_at = now()

            def save(kind, usage, trigger_at, recipient_ids, reservation=None, *, saved_key=None):
                fact_at = reservation.start_at if reservation else usage.end_at
                fact_time = fact_at.astimezone(timezone.utc).isoformat()
                event_key = saved_key or f"{kind}:{usage.pk}:{reservation.pk if reservation else '-'}:{fact_time}"
                if kind in ADMIN_KINDS and not recipient_ids:
                    PendingAdminReminder.objects.get_or_create(event_key=event_key, defaults={
                        "device": device, "usage": usage, "reservation": reservation,
                        "kind": kind, "trigger_at": trigger_at, "recorded_at": checked_at,
                    })
                for recipient_id in sorted(recipient_ids):
                    Notification.objects.get_or_create(
                        recipient_id=recipient_id, event_key=event_key,
                        defaults={"device": device, "usage": usage, "reservation": reservation,
                                  "kind": kind, "trigger_at": trigger_at, "created_at": checked_at},
                    )
                if recipient_ids and kind in ADMIN_KINDS:
                    PendingAdminReminder.objects.filter(event_key=event_key, delivered_at__isnull=True).update(
                        delivered_at=checked_at,
                    )

            locked_uses = {usage.pk: usage for usage in current_uses}
            locked_reservations = {reservation.pk: reservation for reservation in reservations}
            for event in pending:
                save(event.kind, locked_uses[event.usage_id], event.trigger_at, recipients,
                     locked_reservations.get(event.reservation_id), saved_key=event.event_key)

            for usage in current_uses:
                if (usage.released_at is not None and not usage.release_pending_verification) or usage.start_at > checked_at:
                    continue
                if usage.end_at <= checked_at and usage.released_at is None:
                    save(Notification.Kind.USE_OVERDUE, usage, usage.end_at, [usage.user_id])
                blocked = [reservation for reservation in reservations
                           if reservation.status == Reservation.Status.CONFIRMED and reservation.started_at is None
                           and reservation.start_at <= checked_at < reservation.end_at
                           and usage.start_at <= reservation.start_at
                           and reservation.pk != usage.reservation_id
                           and starts.registration_window(reservation, checked_at).preserved]
                missed = [reservation for reservation in reservations
                          if reservation.end_at <= checked_at and reservation.started_at is None
                          and usage.start_at <= reservation.start_at and reservation.pk != usage.reservation_id
                          and ((reservation.status == Reservation.Status.CONFIRMED
                                and starts.registration_window(reservation, checked_at).preserved)
                               or (reservation.status == Reservation.Status.UNABLE_TO_START and any(
                                   reason.get("code") in {"USE_NOT_RELEASED", "RELEASE_PENDING_VERIFICATION"}
                                   and starts.reason_contact_id(reason) == usage.user_id
                                   for reason in reservation.start_reasons)))]
                for reservation in blocked + missed:
                    save(Notification.Kind.RESERVATION_BLOCKED, usage, reservation.start_at,
                         [reservation.user_id], reservation)
                    save(Notification.Kind.ADMIN_BLOCKED, usage, reservation.start_at, recipients, reservation)
                if not blocked and checked_at - usage.end_at >= settings.UNRELEASED_ADMIN_REMINDER:
                    save(Notification.Kind.ADMIN_OVERDUE, usage,
                         usage.end_at + settings.UNRELEASED_ADMIN_REMINDER, recipients)
    except SkipDevice:
        # Roll back the whole card and keep sweeping. Next round reads the current facts again.
        return


def scan_reminders():
    candidates = set(DeviceUse.objects.filter(Q(released_at__isnull=True) | Q(release_pending_verification=True)).values_list("device_id", flat=True))
    candidates.update(PendingAdminReminder.objects.filter(delivered_at__isnull=True).values_list("device_id", flat=True))
    for device_id in sorted(candidates):
        scan_device(device_id)


def inbox(account_id, roles):
    allowed = []
    if "member" in roles:
        allowed += [Notification.Kind.USE_OVERDUE, Notification.Kind.RESERVATION_BLOCKED, Notification.Kind.FAULT, Notification.Kind.PROXY_RELEASE]
    if "admin" in roles:
        allowed += ADMIN_KINDS
    return Notification.objects.filter(recipient_id=account_id, kind__in=allowed).select_related(
        "device__server", "proxy_release", "issue", "usage__device__server", "usage__reservation", "reservation__device__server",
    ).order_by("-created_at", "-pk")


def current_contacts(items):
    users = get_user_model().objects.filter(is_active=True).in_bulk({item.usage.user_id for item in items if item.usage_id})
    return users, visible_contacts(users) if users else {}


def notification_data(item, checked_at, *, detail=False, contacts_context=None):
    if item.kind == Notification.Kind.PROXY_RELEASE:
        from .release_verification import proxy_data
        record = {"type": "proxy_release", "id": item.proxy_release_id}
        result = {"id": item.pk, "kind": item.kind, "message": "管理员已代登记释放",
            "created_at": item.created_at.isoformat(), "trigger_at": item.trigger_at.isoformat(),
            "device": {"id": item.device_id, "server": item.device.server.name, "gpu_identifier": item.device.gpu_identifier},
            "usage_id": item.usage_id, "reservation_id": None, "proxy_release_id": item.proxy_release_id,
            "record": record, "entry": {"type": "proxy_release", "label": "查看代登记记录"}, "contact": None}
        if detail:
            result["current_record"] = {**record, "proxy_release": proxy_data(item.proxy_release), "read_only": True}
        return result
    if item.kind == Notification.Kind.FAULT:
        record = {"type": "fault", "id": item.issue_id}
        result = {"id": item.pk, "kind": item.kind, "message": "设备故障，已登记的安排受影响",
            "created_at": item.created_at.isoformat(), "trigger_at": item.trigger_at.isoformat(),
            "device": {"id": item.device_id, "server": item.device.server.name, "gpu_identifier": item.device.gpu_identifier},
            "issue_id": item.issue_id, "usage_id": None, "reservation_id": None, "record": record,
            "entry": {"type": "fault", "label": "查看故障记录"}, "contact": None}
        if detail:
            result["current_record"] = {**record, "fault": faults.fault_data(item.issue, checked_at), "read_only": True}
        return result
    admin = item.kind in ADMIN_KINDS
    reservation_entry = item.kind == Notification.Kind.RESERVATION_BLOCKED
    record_type = "handoff" if admin else "reservation" if reservation_entry else "use"
    record_id = item.reservation_id if reservation_entry else item.usage_id
    users, contacts = contacts_context if contacts_context is not None else current_contacts([item])
    contact = contact_data(users.get(item.usage.user_id), contacts)
    result = {
        "id": item.pk, "kind": item.kind, "message": ("释放待核实，请核对交接" if item.usage.release_pending_verification
            and item.kind in ADMIN_KINDS + [Notification.Kind.RESERVATION_BLOCKED] else MESSAGES[item.kind]),
        "created_at": item.created_at.isoformat(), "trigger_at": item.trigger_at.isoformat(),
        "device": {"id": item.device_id, "server": item.device.server.name,
                   "gpu_identifier": item.device.gpu_identifier},
        "usage_id": item.usage_id, "reservation_id": item.reservation_id,
        "record": {"type": record_type, "id": record_id},
        "entry": {"type": "handoff_review" if admin else "reservation" if reservation_entry else "release",
                  "label": "查看交接核对" if admin else "查看预约并处理" if reservation_entry else "打开用卡并登记释放"},
        "contact": contact,
    }
    if detail:
        result["current_record"] = {
            "type": record_type, "id": record_id,
            "usage": uses.use_data(item.usage),
            "reservation": starts.registration_data(item.reservation, checked_at) if item.reservation else None,
            "read_only": admin,
        }
    return result
