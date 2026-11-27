from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils.timezone import now

from .availability import can_handoff
from .models import Reservation, ReservationCancellationMatch
from .reservations import lock_devices
from .starts import expire_before_cancellation, registration_data


STALE_RESERVATION = ("STALE_RESERVATION", "预约已变更，请刷新预约后重新确认取消")


class _RetryWithCurrentDevice(Exception):
    pass


def rejection(reservation, version, checked_at):
    if reservation.started_at is not None:
        return "RESERVATION_ALREADY_STARTED", "预约已登记开始，请通过『结束使用』登记释放"
    if reservation.version != version:
        return STALE_RESERVATION
    if reservation.status != Reservation.Status.CONFIRMED:
        return "RESERVATION_NOT_CANCELLABLE", "预约当前状态无法取消"
    if checked_at >= reservation.end_at:
        return "RESERVATION_EXPIRED", "预约已到结束时间，无法取消"
    return None


def cancel_reservation(reservation_id, *, account_id, version):
    own_reservations = Reservation.objects.filter(pk=reservation_id, user_id=account_id)
    while True:
        device_id = own_reservations.values_list("device_id", flat=True).get()
        try:
            with transaction.atomic():
                lock_devices([device_id])
                account = get_user_model().objects.select_for_update(no_key=True).get(pk=account_id)
                reservation = own_reservations.select_for_update(no_key=True).get()
                if reservation.device_id != device_id:
                    # Roll back this attempt's locks even when nested inside a caller's transaction.
                    raise _RetryWithCurrentDevice
                return settle_cancellation(reservation, account, version)
        except _RetryWithCurrentDevice:
            continue


def rejected(reason):
    code, message = reason
    return 409, {"code": code, "message": message}


def settle_cancellation(reservation, account, version):
    if reservation.status == Reservation.Status.CANCELLED:
        if version in (reservation.version - 1, reservation.version):
            return 200, reservation.cancellation_result
        return rejected(STALE_RESERVATION)

    checked_at = now()
    reason = rejection(reservation, version, checked_at)
    if reason is not None:
        return rejected(reason)
    if expire_before_cancellation(reservation, account, checked_at):
        return rejected(("RESERVATION_EXPIRED", "预约已过登记截止，无法取消"))

    reservation.status = Reservation.Status.CANCELLED
    reservation.cancelled_at = checked_at
    reservation.version += 1
    result = {
        "code": "RESERVATION_CANCELLED",
        "message": "预约已取消",
        "reservation": registration_data(reservation, checked_at),
    }
    reservation.cancellation_result = result
    reservation.save(update_fields=["status", "cancelled_at", "version", "cancellation_result"])
    if can_handoff(reservation.device_id, checked_at):
        event = ReservationCancellationMatch.objects.create(reservation=reservation, created_at=checked_at)
        from .matching import enqueue_after_commit
        enqueue_after_commit(cancellation_event_id=event.pk)
    return 200, result
