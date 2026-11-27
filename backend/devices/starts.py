from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import blake2b
from struct import unpack

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, OperationalError, close_old_connections, connection, transaction
from django.db.models import Q
from django.utils.timezone import now

from .application import InvalidApplication, parse_request_id, valid_device_id
from .availability import (
    REASON_MESSAGES, contact_data, current_faults, issue_end, optional_timestamp, period_data, visible_contacts, valid_hold_at,
)
from .models import ClaimHold, DeviceIssue, DeviceUse, Reservation, ReservationStartRequest
from .reservations import lock_devices, reservation_data
from .search import parse_start


START_FIELDS = {"request_id", "version", "estimated_end_at"}
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MICROSECOND = timedelta(microseconds=1)
EXPIRED = ("REGISTRATION_DEADLINE_PASSED", "预约已过登记截止")
TIMED_OUT = ("START_PROCESSING_TIMEOUT", "登记处理已超时")
CANCELLED = ("RESERVATION_CANCELLED", "预约已取消")
BLOCKED = ("HANDOFF_BLOCKED", "GPU 暂无法交接")
CLOCK_CHANGED = ("START_CLOCK_CHANGED", "服务端时间已变更，请重新确认登记窗口")
CONFLICT_MESSAGES = {
    "OWN_USE_OVERLAP": "与本人在另一张 GPU 上的用卡时段重叠",
    "HOLD_OVERLAP": "与有效领取预留重叠",
}


@dataclass(frozen=True)
class Obstruction:
    start: datetime
    end: datetime | None
    code: str
    contact_user_id: int | None = None


@dataclass(frozen=True)
class Window:
    deadline: datetime
    recovery_at: datetime | None
    blockers: list
    preserved: bool


def recorded_obstructions(reservation):
    issues = DeviceIssue.objects.filter(device_id=reservation.device_id, start_at__lt=reservation.end_at).filter(
        Q(status=DeviceIssue.Status.ACTIVE, end_at__gt=reservation.start_at)
        | Q(status=DeviceIssue.Status.ACTIVE, end_at__isnull=True)
        | Q(recovered_at__gt=reservation.start_at),
    )
    administrator_id = None
    if reservation.device.administrator_id:
        administrator_id = get_user_model().objects.filter(
            pk=reservation.device.administrator_id, is_active=True, groups__name="admin",
        ).values_list("pk", flat=True).first()
    for issue in issues:
        yield Obstruction(issue.start_at, issue_end(issue), issue.kind, administrator_id)

    uses = DeviceUse.objects.filter(device_id=reservation.device_id, start_at__lt=reservation.end_at).filter(
        Q(released_at__isnull=True) | Q(released_at__gt=reservation.start_at)
        | Q(release_pending_verification=True) | Q(release_verified_at__gt=reservation.start_at),
    ).prefetch_related("verifications")
    for use in uses:
        # Actual unreleased occupancy remains independent of a later investigation.
        yield Obstruction(use.start_at, use.released_at, "USE_NOT_RELEASED", use.user_id)
        history = sorted(use.verifications.all(), key=lambda item: (item.version, item.pk))
        if history:
            for record in history:
                end = record.completed_at if record.task_finished and record.gpu_free else None
                # Negative conclusions remain an open interval until the latest qualified result.
                if end is None:
                    end = next((later.completed_at for later in history if later.version > record.version and later.marked_at == record.marked_at
                        and later.completed_at is not None and later.task_finished and later.gpu_free), None)
                yield Obstruction(record.obstruction_from_at, end, "RELEASE_PENDING_VERIFICATION", use.user_id)
        elif use.release_pending_verification or use.release_verified_at is not None:
            yield Obstruction(
                use.released_at or use.start_at, use.release_verified_at, "RELEASE_PENDING_VERIFICATION", use.user_id,
            )


def obstruction_periods(obstructions):
    start = end = None
    for item in sorted(obstructions, key=lambda item: item.start):
        if item.end is not None and item.end <= item.start:
            continue
        if start is not None and end is None:
            break
        if start is None or item.start > end:
            if start is not None:
                yield start, end
            start, end = item.start, item.end
        else:
            end = max(end, item.end) if item.end is not None else None
    if start is not None:
        yield start, end


def describe_obstructions(obstructions):
    messages = REASON_MESSAGES | {"USE_NOT_RELEASED": "前一位尚未登记释放"}
    return [
        {"code": item.code, "message": messages[item.code], "contact_user_id": item.contact_user_id}
        for item in sorted(obstructions, key=lambda item: (item.code, item.start))
    ]


def reason_contact_id(reason):
    if "contact_user_id" in reason:
        return reason["contact_user_id"]
    legacy = reason.get("contact")
    return legacy.get("user_id") if isinstance(legacy, dict) else None


def public_reasons(reasons):
    contact_ids = {contact_id for reason in reasons if valid_device_id(contact_id := reason_contact_id(reason))}
    users = get_user_model().objects.filter(is_active=True).in_bulk(contact_ids) if contact_ids else {}
    contacts = visible_contacts(users) if users else {}
    result = []
    for reason in reasons:
        public_reason = {key: value for key, value in reason.items() if key not in {"contact_user_id", "contact"}}
        if "contact_user_id" in reason or "contact" in reason:
            contact_id = reason_contact_id(reason)
            public_reason["contact"] = contact_data(users.get(contact_id) if valid_device_id(contact_id) else None, contacts)
        result.append(public_reason)
    return result


def registration_window(reservation, checked_at, *, obstructions=None):
    grace = settings.RESERVATION_START_GRACE
    recovery = reservation.recovery_at
    deadline = reservation.registration_deadline or reservation.start_at + min(
        grace, reservation.end_at - reservation.start_at,
    )
    checked_at = min(checked_at, reservation.end_at)
    if checked_at < reservation.start_at or reservation.status != Reservation.Status.CONFIRMED:
        return Window(deadline, recovery, [], False)

    if obstructions is None:
        obstructions = list(recorded_obstructions(reservation))
    anchor = recovery or reservation.start_at
    preserved = False
    for start, end in obstruction_periods(obstructions):
        if end is not None and end <= anchor:
            continue
        start = max(start, anchor)
        if start >= deadline or start > checked_at:
            break
        if end is None or end > checked_at:
            preserved = True
            break
        recovery = anchor = end
        deadline = recovery + min(grace, reservation.end_at - recovery)

    blockers = describe_obstructions([
        item for item in obstructions if item.start <= checked_at and (item.end is None or checked_at < item.end)
    ])
    return Window(deadline, recovery, blockers, preserved)


def usage_data(usage, device):
    if usage is None:
        return None
    return {
        "id": usage.pk, "reservation_id": usage.reservation_id, "device_id": device.pk,
        "server": device.server.name, "gpu_identifier": device.gpu_identifier,
        "status": "RELEASED" if usage.released_at is not None else "IN_USE",
        "estimated_end_at": optional_timestamp(usage.estimated_end_at),
        "estimate_updated_at": optional_timestamp(usage.estimate_updated_at),
        **period_data(usage.start_at, usage.end_at),
    }


def start_panel_data(reservation, checked_at, window, *, pending=False):
    confirmed = reservation.status == Reservation.Status.CONFIRMED and reservation.started_at is None
    return {
        "can_start": (confirmed and not pending and not window.blockers
                      and reservation.start_at <= checked_at < window.deadline),
        "start_pending": confirmed and pending,
        "registration_deadline": optional_timestamp(window.deadline),
        "recovery_at": optional_timestamp(window.recovery_at),
        "started_at": optional_timestamp(reservation.started_at),
        "start_decided_at": optional_timestamp(reservation.start_decided_at),
        "start_blockers": public_reasons(window.blockers) if confirmed else [],
        "start_reasons": public_reasons(reservation.start_reasons),
        "usage": usage_data(getattr(reservation, "usage", None), reservation.device),
    }


def registration_data(reservation, checked_at, *, pending=False):
    window = registration_window(reservation, checked_at)
    record = reservation_data(reservation, checked_at=checked_at)
    if record["can_cancel"] and window_due(reservation, window, checked_at):
        record["can_cancel"] = pending or timely_ingress(reservation, checked_at, None)
    if (reservation.status == Reservation.Status.CONFIRMED and checked_at < reservation.end_at
            and (not window_due(reservation, window, checked_at) or pending or record["can_cancel"])):
        fault = current_faults(reservation.device_id, checked_at).filter(
            Q(end_at__isnull=True) | Q(end_at__gt=reservation.start_at)).order_by("start_at", "pk").first()
        if fault is not None:
            record["fault"] = {"id": fault.pk, "reason": fault.detail}
    return record | start_panel_data(
        reservation, checked_at, window, pending=pending,
    )


def start_input(payload):
    errors = {}
    request_id = parse_request_id(payload.get("request_id"))
    version = payload.get("version")
    estimate = None
    if request_id is None:
        errors["request_id"] = "请提供有效的请求编号"
    if not valid_device_id(version):
        errors["version"] = "请提供有效的预约版本"
    if payload.get("estimated_end_at") is not None:
        try:
            estimate = parse_start(payload["estimated_end_at"], datetime.min.replace(tzinfo=UTC))
        except ValueError:
            errors["estimated_end_at"] = "请输入带时区的完整预计结束时间"
    if errors:
        raise InvalidApplication(errors)
    return request_id, {"version": version, "estimated_end_at": optional_timestamp(estimate)}


def rejection(request_id, reason, blockers=None):
    code, message = reason
    result = {"code": "RESERVATION_START_REJECTED", "request_id": str(request_id),
              "reason_code": code, "message": message}
    if blockers:
        result["blockers"] = blockers
    return result


def start_status_rejection(reservation, version):
    if reservation.status == Reservation.Status.CANCELLED:
        return CANCELLED
    if reservation.started_at is not None or reservation.status == Reservation.Status.STARTED:
        return "RESERVATION_ALREADY_STARTED", "预约已登记开始"
    if reservation.status in (Reservation.Status.EXPIRED, Reservation.Status.UNABLE_TO_START):
        return EXPIRED
    if reservation.status != Reservation.Status.CONFIRMED:
        return "RESERVATION_NOT_STARTABLE", "预约当前状态无法登记开始"
    if reservation.version != version:
        return "STALE_RESERVATION", "预约已变更，请刷新后重新确认"
    return None


def request_response(request, reservation_id, original_payload):
    if request.reservation_id != reservation_id or request.original_payload != original_payload:
        return 409, rejection(request.request_id, ("REQUEST_ID_ALREADY_USED", "该请求编号已用于其他登记内容"))
    if request.status == ReservationStartRequest.Status.PROCESSING:
        return 202, {"code": "RESERVATION_START_PENDING", "request_id": str(request.request_id),
                     "message": "正在复检预约登记"}
    status = 200 if request.status == ReservationStartRequest.Status.CONFIRMED else 409
    return status, request.result


def lock_ingress(reservation_id, *, received_at=None):
    # Take the reservation gate and publish its clock in one PostgreSQL statement.
    # MATERIALIZED fixes the order: the clock key cannot exist without its gate.
    with connection.cursor() as cursor:
        cursor.execute(
            """/* reservation_start_ingress */
            WITH gate AS MATERIALIZED (SELECT pg_advisory_xact_lock_shared(%s::bigint)),
            receipt AS MATERIALIZED (
                SELECT COALESCE(%s::timestamptz, clock_timestamp()) AS received_at FROM gate
            )
            SELECT received_at, pg_advisory_xact_lock_shared(
                (EXTRACT(EPOCH FROM received_at) * 1000000)::bigint
            ) FROM receipt
            """,
            [-reservation_id, received_at],
        )
        return cursor.fetchone()[0]


def try_exclusive_ingress(reservation_id):
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_xact_lock(%s::bigint)", [-reservation_id])
        return cursor.fetchone()[0]


def lock_request_identity(account_id, request_id):
    # The two-int advisory namespace is separate from the reservation ingress keys.
    identity = account_id.to_bytes(8, "big") + request_id.bytes
    key = unpack("!ii", blake2b(identity, digest_size=8).digest())
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s::integer, %s::integer)", key)


def ingress_snapshot(reservation_id):
    # PostgreSQL exposes an advisory bigint as two unsigned halves in pg_locks.
    # Observe both keys in one lock snapshot so publication cannot race the observation.
    mask = (1 << 32) - 1
    with connection.cursor() as cursor:
        cursor.execute(
            """
            WITH locks AS MATERIALIZED (
                SELECT pid, classid, objid FROM pg_locks
                WHERE locktype = 'advisory' AND objsubid = 1 AND mode = 'ShareLock' AND granted
                  AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
            )
            SELECT (receipt.classid::bigint << 32) | receipt.objid::bigint,
                   clock_timestamp() - holder.query_start < %s::interval
            FROM locks AS gate
            LEFT JOIN locks AS receipt ON receipt.pid = gate.pid AND receipt.classid::bigint < 2147483648
            LEFT JOIN pg_stat_activity AS holder ON holder.pid = gate.pid
            WHERE gate.classid = %s::oid AND gate.objid = %s::oid
            """,
            [settings.RESERVATION_START_PROCESSING, (-reservation_id >> 32) & mask, -reservation_id & mask],
        )
        holders = cursor.fetchall()
    receipts = [EPOCH + value * MICROSECOND for value, _ in holders if value is not None]
    # A gate without a clock key can appear only while its original statement is publishing.
    # Bound that observation even if the publisher stalls inside PostgreSQL.
    publishing = any(value is None and recent for value, recent in holders)
    return receipts, publishing


def persist_start_request(reservation, *, request_id, original_payload, received_at, deadline):
    return ReservationStartRequest.objects.create(
        reservation=reservation, account_id=reservation.user_id, request_id=request_id,
        original_payload=original_payload, received_at=received_at, registration_deadline=deadline,
        processing_deadline=received_at + min(settings.RESERVATION_START_PROCESSING, reservation.end_at - received_at),
    )


def receive_start_request(reservation_id, *, account_id, payload):
    request_id, original_payload = start_input(payload)
    own_reservations = Reservation.objects.filter(pk=reservation_id, user_id=account_id)
    with transaction.atomic():
        lock_request_identity(account_id, request_id)
        reservation = own_reservations.select_related("device").get()
        existing = ReservationStartRequest.objects.filter(account_id=account_id, request_id=request_id)
        prior = existing.first()
        if prior is not None:
            return request_response(prior, reservation_id, original_payload)
        reason = start_status_rejection(reservation, original_payload["version"])
        if reason is not None:
            return 409, rejection(request_id, reason, reservation.start_reasons)
        received_at = lock_ingress(reservation_id)
        # A terminal operation could have finished before this request acquired the gate.
        reservation.refresh_from_db()
        reason = start_status_rejection(reservation, original_payload["version"])
        if reason is not None:
            return 409, rejection(request_id, reason, reservation.start_reasons)
        if received_at < reservation.start_at:
            return 409, rejection(request_id, ("RESERVATION_NOT_YET_STARTED", "预约尚未到开始时间"))
        window = registration_window(reservation, received_at)
        if window.blockers and window.preserved and received_at < reservation.end_at:
            return 409, rejection(request_id, BLOCKED, window.blockers)
        if received_at >= window.deadline:
            return 409, rejection(request_id, EXPIRED)
        reject_expired_intake(reservation, now())
        try:
            with transaction.atomic():
                return persist_start_request(
                    reservation, request_id=request_id, original_payload=original_payload,
                    received_at=received_at, deadline=window.deadline,
                )
        except IntegrityError as failure:
            constraint = getattr(getattr(failure.__cause__, "diag", None), "constraint_name", None)
            if constraint not in {"reservation_start_request_id", "reservation_start_pending"}:
                raise
            prior = existing.first()
            if prior is not None:
                return request_response(prior, reservation_id, original_payload)
            reservation.refresh_from_db()
            reason = start_status_rejection(reservation, original_payload["version"])
            return 409, rejection(
                request_id, reason or ("RESERVATION_START_IN_PROGRESS", "已有登记请求正在复检"),
            )


def conflict_periods(reservation):
    own_use = DeviceUse.objects.filter(
        user_id=reservation.user_id, start_at__lt=reservation.end_at, end_at__gt=reservation.start_at,
    ).filter(Q(released_at__isnull=True) | Q(released_at__gt=reservation.start_at)).exclude(
        device_id=reservation.device_id,
    ).values_list("start_at", "end_at", "released_at")
    for start, end, released in own_use:
        yield Obstruction(start, min(end, released) if released is not None else end, "OWN_USE_OVERLAP")

    checked_at = now()
    protected_ids = ClaimHold.objects.filter(valid_hold_at(checked_at)).values("pk")
    holds = ClaimHold.objects.filter(
        device_id=reservation.device_id, start_at__lt=reservation.end_at, end_at__gt=reservation.start_at,
    ).filter(
        Q(status=ClaimHold.Status.READY, expires_at__gt=reservation.start_at)
        | Q(status=ClaimHold.Status.PROCESSING, processing_deadline_at__gt=reservation.start_at),
        # The outer period still excludes unrelated holds; this union admits
        # a READY hold protected by a timely claim waiting to save intake.
    ) | ClaimHold.objects.filter(pk__in=protected_ids, device_id=reservation.device_id,
        start_at__lt=reservation.end_at, end_at__gt=reservation.start_at)
    for hold in holds:
        status, visible, expires = hold.status, hold.visible_at, hold.expires_at
        processing_start, processing_end, end = hold.processing_started_at, hold.processing_deadline_at, hold.end_at
        start, expiry = (visible, expires) if status == ClaimHold.Status.READY else (processing_start, processing_end)
        if status == ClaimHold.Status.READY and expires <= checked_at:
            from .claims import ingress_clocks
            allocation = getattr(hold, "allocation", None)
            if allocation is not None:
                receipts, publishing = ingress_clocks(allocation)
                expiry = max([expiry] + [value + settings.CLAIM_PROCESSING for value in receipts])
                if publishing:
                    expiry = max(expiry, checked_at + settings.CLAIM_PROCESSING)
        yield Obstruction(start, min(expiry, end), "HOLD_OVERLAP")


def conflict_at(conflicts, checked_at):
    for item in conflicts:
        if item.start <= checked_at < item.end:
            return item.code, CONFLICT_MESSAGES[item.code]


def perform_start_recheck(request):
    # Any slow recheck runs after intake commits. The final transaction reads current facts again.
    conflicts = list(conflict_periods(request.reservation))
    return conflict_at(conflicts, now())


def settle_request(request, result, checked_at, *, confirmed=False):
    request.status = (ReservationStartRequest.Status.CONFIRMED if confirmed
                      else ReservationStartRequest.Status.REJECTED)
    request.decided_at = checked_at
    request.result = result
    request.save(update_fields=["status", "decided_at", "result"])
    return (200 if confirmed else 409), result


def active_member(account):
    return account.is_active and account.groups.filter(name="member").exists()


def reject_expired_intake(reservation, checked_at):
    expired = reservation.start_requests.select_for_update().filter(
        status=ReservationStartRequest.Status.PROCESSING, processing_deadline__lte=checked_at,
    ).first()
    if expired is not None:
        settle_request(expired, rejection(expired.request_id, TIMED_OUT), checked_at)


def processing_rejection(request, reservation, eligible, checked_at):
    if reservation.status == Reservation.Status.CANCELLED:
        return CANCELLED
    if checked_at >= request.processing_deadline:
        return TIMED_OUT
    if checked_at < max(reservation.start_at, request.received_at):
        return CLOCK_CHANGED
    reason = start_status_rejection(reservation, request.original_payload["version"])
    if reason is not None:
        return reason
    if reservation.user_id != request.account_id or not eligible:
        return "START_ELIGIBILITY_LOST", "当前账号已无法登记此预约"
    return None


def apply_window(reservation, window):
    reservation.registration_deadline = window.deadline
    reservation.recovery_at = window.recovery_at


def window_due(reservation, window, checked_at):
    return (
        reservation.status == Reservation.Status.CONFIRMED and reservation.started_at is None
        and checked_at >= window.deadline and (not window.preserved or checked_at >= reservation.end_at)
    )


def advance_window(reservation, window, checked_at, *, pending=False):
    if reservation.status != Reservation.Status.CONFIRMED or reservation.started_at is not None:
        return
    fields = []
    if (reservation.registration_deadline, reservation.recovery_at) != (window.deadline, window.recovery_at):
        apply_window(reservation, window)
        fields.extend(["registration_deadline", "recovery_at"])
    if not pending and window_due(reservation, window, checked_at):
        if window.preserved:
            reservation.status = Reservation.Status.UNABLE_TO_START
            reservation.start_reasons = [dict(item, message="因释放未确认而未能开始")
                if item["code"] == "RELEASE_PENDING_VERIFICATION" else item for item in window.blockers]
        else:
            reservation.status = Reservation.Status.EXPIRED
            reservation.start_reasons = [{"code": EXPIRED[0], "message": EXPIRED[1]}]
        reservation.start_decided_at = checked_at
        reservation.version += 1
        fields.extend(["status", "start_reasons", "start_decided_at", "version"])
    if fields:
        reservation.save(update_fields=fields)


def confirm_start(reservation, request, window, checked_at):
    saved_estimate = request.original_payload["estimated_end_at"]
    estimate = datetime.fromisoformat(saved_estimate) if saved_estimate is not None else None
    usage = DeviceUse.objects.create(
        reservation=reservation, device_id=reservation.device_id, user_id=reservation.user_id,
        start_at=checked_at, end_at=reservation.end_at, estimated_end_at=estimate,
        estimate_updated_at=checked_at if estimate is not None else None,
    )
    apply_window(reservation, window)
    reservation.status = Reservation.Status.STARTED
    reservation.started_at = checked_at
    reservation.start_decided_at = checked_at
    reservation.version += 1
    reservation.save(update_fields=[
        "status", "started_at", "start_decided_at", "version", "registration_deadline", "recovery_at",
    ])
    result = {"code": "RESERVATION_STARTED", "request_id": str(request.request_id),
              "message": "已登记开始", "reservation": registration_data(reservation, checked_at),
              "usage": usage_data(usage, reservation.device)}
    return settle_request(request, result, checked_at, confirmed=True)


class ConfirmationOutsideWindow(Exception):
    def __init__(self, checked_at, reason):
        self.checked_at = checked_at
        self.reason = reason


def confirm_with_deadline(reservation, request, window, checked_at):
    remaining = request.processing_deadline - checked_at
    timeout_ms = (remaining + timedelta(microseconds=999)) // timedelta(milliseconds=1)
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT set_config('lock_timeout', %s, true)", [f"{timeout_ms}ms"])
            result = confirm_start(reservation, request, window, checked_at)
            # A lock can clear after the cutoff but before PostgreSQL's timer fires.
            # Roll back the usage, reservation and receipt together in that case too.
            written_at = now()
            if written_at >= request.processing_deadline:
                raise ConfirmationOutsideWindow(written_at, TIMED_OUT)
            if written_at < checked_at:
                raise ConfirmationOutsideWindow(written_at, CLOCK_CHANGED)
            return result
    except OperationalError as failure:
        if getattr(failure.__cause__, "sqlstate", None) != "55P03":
            raise
        written_at = now()
        reason = TIMED_OUT if written_at >= request.processing_deadline else CLOCK_CHANGED
        raise ConfirmationOutsideWindow(written_at, reason) from failure


class RetryWithCurrentDevice(Exception):
    pass


def lock_reservation(seed, *, skip_locked=False):
    devices = lock_devices([seed.device_id], skip_locked=skip_locked)
    if seed.device_id not in devices:
        return None, None
    account = get_user_model().objects.select_for_update(no_key=True, skip_locked=skip_locked).filter(
        pk=seed.user_id,
    ).first()
    if account is None:
        return None, None
    reservation = Reservation.objects.select_for_update(no_key=True, skip_locked=skip_locked).filter(pk=seed.pk).first()
    if reservation is not None and reservation.device_id != seed.device_id:
        raise RetryWithCurrentDevice
    return account, reservation


def settle_start_request(request, recheck_failure):
    while True:
        seed = Reservation.objects.get(pk=request.reservation_id)
        try:
            with transaction.atomic():
                account, reservation = lock_reservation(seed)
                request = ReservationStartRequest.objects.select_for_update().get(pk=request.pk)
                if request.status != ReservationStartRequest.Status.PROCESSING:
                    return request_response(request, reservation.pk, request.original_payload)
                confirmed = reservation.status == Reservation.Status.CONFIRMED
                obstructions = list(recorded_obstructions(reservation)) if confirmed else []
                conflicts = list(conflict_periods(reservation)) if confirmed else []
                eligible = active_member(account)
                # Evaluate the locked facts, including scheduled transitions, at the same instant
                # saved as the actual confirmation time.
                checked_at = now()
                window = registration_window(reservation, checked_at, obstructions=obstructions)
                reason = processing_rejection(request, reservation, eligible, checked_at)
                blockers = []
                if reason is None and window.blockers:
                    reason, blockers = BLOCKED, window.blockers
                if reason is None:
                    reason = conflict_at(conflicts, checked_at)
                if reason is None and recheck_failure is not None and recheck_failure[0] not in CONFLICT_MESSAGES:
                    reason = recheck_failure
                if reason is None:
                    try:
                        return confirm_with_deadline(reservation, request, window, checked_at)
                    except ConfirmationOutsideWindow as failure:
                        reservation.refresh_from_db()
                        request.refresh_from_db()
                        checked_at, reason = failure.checked_at, failure.reason
                        window = registration_window(reservation, checked_at, obstructions=obstructions)
                # An expired prior request can settle while a fresh, timely intake
                # is still waiting to replace it. Keep the reservation for that intake.
                advance_window(reservation, window, checked_at, pending=ingress_prevents_expiry(
                    reservation, window, checked_at, obstructions,
                ))
                return settle_request(request, rejection(request.request_id, reason, blockers), checked_at)
        except RetryWithCurrentDevice:
            continue


def submit_start(reservation_id, *, account_id, payload):
    request = receive_start_request(reservation_id, account_id=account_id, payload=payload)
    if isinstance(request, tuple):
        status, result = request
    else:
        try:
            recheck_failure = perform_start_recheck(request)
        except OperationalError:
            # An unlocked DB read can be retried from committed facts in the final transaction.
            close_old_connections()
            recheck_failure = None
        status, result = settle_start_request(request, recheck_failure)
    if "blockers" in result:
        result = result | {"blockers": public_reasons(result["blockers"])}
    return status, result


def timely_ingress(reservation, checked_at, obstructions):
    receipts, publishing = ingress_snapshot(reservation.pk)
    if publishing:
        return True
    return any(
        reservation.start_at <= received_at <= checked_at
        and checked_at - received_at < settings.RESERVATION_START_PROCESSING
        and received_at < registration_window(reservation, received_at, obstructions=obstructions).deadline
        for received_at in receipts
    )


def ingress_prevents_expiry(reservation, window, checked_at, obstructions):
    return (
        checked_at < reservation.end_at and window_due(reservation, window, checked_at)
        and not try_exclusive_ingress(reservation.pk) and timely_ingress(reservation, checked_at, obstructions)
    )


def expire_before_cancellation(reservation, account, checked_at):
    if checked_at < reservation.start_at:
        return False
    obstructions = list(recorded_obstructions(reservation))
    window = registration_window(reservation, checked_at, obstructions=obstructions)
    if not window_due(reservation, window, checked_at):
        return False
    if ingress_prevents_expiry(reservation, window, checked_at, obstructions):
        return False
    pending = reservation.start_requests.select_for_update().filter(status=ReservationStartRequest.Status.PROCESSING).first()
    if pending is not None:
        reason = processing_rejection(pending, reservation, active_member(account), checked_at)
        if reason is None:
            return False
        settle_request(pending, rejection(pending.request_id, reason), checked_at)
    advance_window(reservation, window, checked_at)
    return True


def scan_start(reservation_id):
    while True:
        seed = Reservation.objects.get(pk=reservation_id)
        try:
            with transaction.atomic():
                account, reservation = lock_reservation(seed, skip_locked=True)
                if reservation is None:
                    return
                confirmed = reservation.status == Reservation.Status.CONFIRMED
                obstructions = list(recorded_obstructions(reservation)) if confirmed else []
                checked_at = now()
                window = registration_window(reservation, checked_at, obstructions=obstructions)
                if window_due(reservation, window, checked_at) and checked_at < reservation.end_at:
                    has_gate = try_exclusive_ingress(reservation_id)
                    checked_at = now()
                    window = registration_window(reservation, checked_at, obstructions=obstructions)
                    if not has_gate and checked_at < reservation.end_at and timely_ingress(
                        reservation, checked_at, obstructions,
                    ):
                        return
                processing = reservation.start_requests.filter(
                    status=ReservationStartRequest.Status.PROCESSING,
                )
                pending_id = processing.values_list("pk", flat=True).first()
                still_processing = False
                if pending_id is not None:
                    pending = processing.select_for_update(skip_locked=True).filter(pk=pending_id).first()
                    if pending is None:
                        # Intake may be replacing this visible receipt. Defer the whole reservation.
                        return
                    # Intake can commit after the sweep's first clock sample.
                    checked_at = now()
                    window = registration_window(reservation, checked_at, obstructions=obstructions)
                    reason = processing_rejection(pending, reservation, active_member(account), checked_at)
                    still_processing = reason is None
                    if not still_processing:
                        settle_request(pending, rejection(pending.request_id, reason), checked_at)
                        still_processing = ingress_prevents_expiry(reservation, window, checked_at, obstructions)
                advance_window(reservation, window, checked_at, pending=still_processing)
                return
        except RetryWithCurrentDevice:
            continue


def scan_starts():
    candidates = Reservation.objects.filter(
        Q(status=Reservation.Status.CONFIRMED, started_at__isnull=True, start_at__lte=now())
        | Q(start_requests__status=ReservationStartRequest.Status.PROCESSING),
    ).order_by("pk").values_list("pk", flat=True).distinct()
    for reservation_id in list(candidates):
        scan_start(reservation_id)
