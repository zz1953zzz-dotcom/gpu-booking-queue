from collections import deque
from contextlib import contextmanager, nullcontext
from logging import getLogger
from math import ceil
from threading import Condition

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, IntegrityError, close_old_connections, connection, transaction
from django.db.models import Max, Q
from django.utils.timezone import now

from . import immediate
from .application import normalize_application, parse_request_id, same_payload, valid_device_id
from .availability import (
    REASON_MESSAGES,
    current_use_at,
    effective_issue_at,
    overlap_data,
    overlapping_period,
    period_data,
    valid_hold_at,
)
from .models import ApplicationRecoveryFence, ClaimHold, Device, DeviceIssue, DeviceUse, Reservation, ScheduledApplication
from .search import parse_memory


class RequestIdAlreadyUsed(Exception):
    pass


_progress = Condition()
_intake_by_device = {}
_logger = getLogger(__name__)


@contextmanager
def intake_slot(device_id):
    ticket = object()
    with _progress:
        queue = _intake_by_device.setdefault(device_id, deque())
        queue.append(ticket)
    try:
        with _progress:
            _progress.wait_for(lambda: queue[0] is ticket)
        yield
    finally:
        with _progress:
            queue.remove(ticket)
            if not queue:
                del _intake_by_device[device_id]
            _progress.notify_all()


def record_intake(application, payload):
    from .recovery import OwnerLease
    requests = ScheduledApplication.objects
    identity = {"account_id": application.account_id, "request_id": application.request_id}
    lease = OwnerLease()
    try:
        with transaction.atomic():
            from . import intake as admission
            admission.admission_lock()
            # DB coordination also works across independent backend processes.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s::integer, %s::integer)",
                               [210, application.device_id % 2147483647])
            last_sequence = requests.filter(device_id=application.device_id).aggregate(last=Max("sequence"))["last"]
            intake = requests.create(
                **identity,
                start_mode=application.start_mode,
                device_id=application.device_id,
                sequence=(last_sequence or 0) + 1,
                original_payload=payload,
                received_at=application.received_at,
                start_at=application.start_at,
                end_at=application.end_at,
                change_reservation_id=application.change_reservation_id,
                processing_owner=lease.owner, processing_generation=1,
            )
            periods = [(intake.device_id, intake.start_at, intake.end_at)]
            if intake.change_reservation_id is not None:
                original = Reservation.objects.get(pk=intake.change_reservation_id)
                periods.append((original.device_id, original.start_at, original.end_at))
            admission.register(periods, application.received_at, intake)
        intake._lease = lease
        return intake
    except IntegrityError:
        lease.close()
        if requests.filter(**identity).exists():
            raise RequestIdAlreadyUsed from None
        raise
    except BaseException:
        lease.close()
        raise


def wait_for_earlier_requests(intake):
    from .recovery import timed_out
    earlier = ScheduledApplication.objects.filter(
        overlapping_period(intake.start_at, intake.end_at),
        device_id=intake.device_id,
        sequence__lt=intake.sequence,
        status=ScheduledApplication.Status.PROCESSING,
    ).exclude(pk__in=ApplicationRecoveryFence.objects.filter(result__isnull=False).values("application_id"))
    from .intake import application_predecessor
    while earlier.exists() or application_predecessor(intake):
        current = ScheduledApplication.objects.get(pk=intake.pk)
        if current.status != "PROCESSING" or timed_out(current):
            break
        with _progress:
            _progress.wait(timeout=0.25)


def conflict_queries(intake):
    requested_period = overlapping_period(intake.start_at, intake.end_at)
    same_device = Q(device_id=intake.device_id)
    device_period = same_device & requested_period
    use_period = device_period | (Q(user_id=intake.account_id) & requested_period)
    if intake.start_mode == ScheduledApplication.Mode.NOW:
        # An immediate application also needs the next occupied window beyond its own end.
        device_period = same_device & (Q(end_at__gt=intake.start_at) | Q(end_at__isnull=True))
        use_period |= Q(pk__in=immediate.handoff_records(intake).values("pk"))
    return (
        DeviceIssue.objects.filter(device_period),
        Reservation.objects.filter(
            device_period | (Q(user_id=intake.account_id) & requested_period),
            status=Reservation.Status.CONFIRMED,
        ).exclude(pk=intake.change_reservation_id),
        ClaimHold.objects.filter(device_period),
        DeviceUse.objects.filter(use_period),
    )


def active_conflict_sources(queries, checked_at):
    issues, reservations, holds, uses = queries
    return (
        (issues.filter(effective_issue_at(checked_at)), None, None),
        (reservations, "RESERVATION_OVERLAP", "OWN_RESERVATION_OVERLAP"),
        (holds.filter(valid_hold_at(checked_at)), "HOLD_OVERLAP", None),
        (uses.filter(current_use_at(checked_at)), "USE_OVERLAP", "OWN_USE_OVERLAP"),
    )


def conflicts_for(intake, sources):
    messages = {
        "HOLD_OVERLAP": "与有效待领取预留重叠",
        "OWN_RESERVATION_OVERLAP": "与本人在另一张 GPU 上的已确认预约重叠",
        "OWN_USE_OVERLAP": "与本人在另一张 GPU 上的确认用卡时段重叠",
    }
    for records, same_device_code, other_device_code, *period_cutoff in sources:
        for record in records.filter(overlapping_period(intake.start_at, intake.end_at)).order_by("start_at", "pk"):
            end = intake.end_at
            if period_cutoff:
                end = min(end, period_cutoff[0](record))
                if end <= max(intake.start_at, record.start_at):
                    continue
            code = same_device_code or record.kind
            if record.device_id != intake.device_id:
                code = other_device_code
            message = messages.get(code) or REASON_MESSAGES[code]
            if code == "FAULT" and record.end_at is None and not period_cutoff:
                message += "，恢复时间待确认"
            yield {
                "code": code,
                "message": message,
                "overlap": overlap_data(record, intake.start_at, end)["overlap"],
                "source": {"type": record._meta.model_name, "id": record.pk, "device_id": record.device_id},
            }


def rejection_reason(intake, device, minimum_memory, checked_at, queries, waiting, immediate_use):
    if not immediate_use and intake.start_at < checked_at:
        message = "请重新选择开始时间"
        return "START_IN_PAST", message, [], {"field_errors": {"start_at": message}}
    if device is None:
        return "DEVICE_NOT_FOUND", "设备不存在", [], {}
    if device.memory_gb is None or device.memory_gb < minimum_memory:
        return "INSUFFICIENT_MEMORY", "设备总显存不满足申请条件", [], {}
    sources = active_conflict_sources(queries, checked_at)
    elapsed_sources = immediate.elapsed_conflict_sources(intake, queries, checked_at) if immediate_use else ()
    conflicts = list(conflicts_for(intake, sources + elapsed_sources))
    if immediate_use:
        from .matching import clock_uncertain
        if clock_uncertain(device.pk, checked_at):
            return "MATCH_CLOCK_UNCERTAIN", "服务器时间暂不能确认交接顺序，请稍后重新申请立即使用", conflicts, {"waiting_option": True}
        handoff = immediate.handoff_rejection(immediate.handoff_records(intake), checked_at)
        if handoff is not None:
            code, message, fields = handoff
            return code, message, conflicts, fields
        if checked_at < intake.end_at:
            selection = immediate.waiting_selection(waiting, checked_at, device.pk)
            if selection["candidate_id"] is not None:
                from .matching import record_immediate_handoff
                record_immediate_handoff(intake, device, checked_at, selection)
                return "WAITING_PRIORITY", "当前空档优先提供给符合条件的在先等待者", conflicts, {"waiting_option": True}
    if conflicts:
        fields = {"waiting_option": True} if immediate_use else {}
        return conflicts[0]["code"], conflicts[0]["message"], conflicts, fields
    if immediate_use and checked_at >= intake.end_at:
        return "USE_PERIOD_ELAPSED", "请重新提交立即使用申请", [], {}
    return None


def reservation_data(reservation, *, checked_at=None):
    if checked_at is not None and reservation.cancellation_result is not None:
        return reservation.cancellation_result["reservation"]
    device = reservation.device
    result = {
        "id": reservation.pk, "device_id": device.pk,
        "server": device.server.name, "gpu_identifier": device.gpu_identifier,
        **period_data(reservation.start_at, reservation.end_at),
    }
    if checked_at is not None:
        minimum_memory = reservation_minimum(reservation)
        result.update(
            version=reservation.version, status=reservation.status,
            can_edit=reservation.status == Reservation.Status.CONFIRMED and reservation.started_at is None
            and reservation.start_at > checked_at,
            can_cancel=reservation.status == Reservation.Status.CONFIRMED and reservation.started_at is None
            and reservation.end_at > checked_at,
            cancelled_at=reservation.cancelled_at.isoformat() if reservation.cancelled_at is not None else None,
            min_memory_gb=format(minimum_memory, "f") if minimum_memory is not None else None,
        )
    return result


def reservation_minimum(reservation):
    receipt = getattr(reservation, "scheduledapplication", None)
    if receipt is not None and isinstance(receipt.original_payload, dict):
        original_minimum = parse_memory(receipt.original_payload.get("min_memory_gb"))
        if original_minimum is not None:
            return original_minimum
    return parse_memory(reservation.min_memory_gb)


def confirm_reservation(intake, device, minimum_memory):
    reservation = Reservation.objects.create(
        device=device, user_id=intake.account_id, start_at=intake.start_at, end_at=intake.end_at,
        min_memory_gb=format(minimum_memory, "f"),
    )
    intake.reservation = reservation
    return {
        "code": "RESERVATION_CONFIRMED", "message": "预约已确认",
        "reservation": reservation_data(reservation),
    }


def confirm_change(intake, device, reservation, minimum_memory, checked_at):
    from .starts import registration_data

    reservation.device = device
    reservation.start_at = intake.start_at
    reservation.end_at = intake.end_at
    reservation.version += 1
    reservation.min_memory_gb = format(minimum_memory, "f")
    reservation.registration_deadline = None
    reservation.recovery_at = None
    reservation.save(update_fields=[
        "device", "start_at", "end_at", "version", "min_memory_gb", "registration_deadline", "recovery_at",
    ])
    return {
        "code": "RESERVATION_CHANGED", "message": "预约已修改",
        "reservation": registration_data(reservation, checked_at),
    }


def change_rejection_reason(intake, original, checked_at):
    if original.user_id != intake.account_id:
        return "RESERVATION_NOT_FOUND", "找不到此预约", [], {}
    if original.version != intake.original_payload["version"]:
        return "STALE_RESERVATION", "预约已变更，请刷新预约后核对并重新提交", [], {}
    if original.started_at is not None:
        return "RESERVATION_ALREADY_STARTED", "预约已登记开始，无法修改", [], {}
    if original.start_at <= checked_at:
        return "RESERVATION_STARTED_PERIOD", "预约已到开始时间，无法修改", [], {}
    if original.status != Reservation.Status.CONFIRMED:
        return "RESERVATION_NOT_EDITABLE", "预约当前状态无法修改", [], {}
    return None


def lock_conflicts(queries, waiting, change_reservation_id):
    original = None
    if change_reservation_id is not None and not queries:
        return Reservation.objects.select_for_update(no_key=True).get(pk=change_reservation_id)
    for records in (*queries, waiting) if waiting is not None else queries:
        # Keep a fixed model order and lock each model in ascending primary-key order.
        if records.model is Reservation and change_reservation_id is not None:
            source_and_conflicts = Reservation.objects.filter(
                Q(pk=change_reservation_id) | Q(pk__in=records.values("pk")),
            )
            locked = list(source_and_conflicts.order_by("pk").select_for_update(no_key=True))
            original = next(record for record in locked if record.pk == change_reservation_id)
        else:
            list(records.order_by("pk").select_for_update(
                no_key=records.model is Reservation,
            ).values_list("pk", flat=True))
    return original


def rejected_result(intake, reason_code, message, conflicts, **fields):
    if intake.start_mode == ScheduledApplication.Mode.NOW:
        return immediate.reject_use(intake, reason_code, message, conflicts, **fields)
    code = "RESERVATION_REJECTED"
    if intake.start_mode == ScheduledApplication.Mode.CHANGE:
        code = "RESERVATION_NOT_FOUND" if reason_code == "RESERVATION_NOT_FOUND" else "RESERVATION_CHANGE_REJECTED"
    return {"code": code, "reason_code": reason_code, "message": message, "conflicts": conflicts, **fields}


def lock_devices(device_ids, *, skip_locked=False):
    return {
        device.pk: device
        for device in Device.objects.filter(pk__in=device_ids).order_by("pk")
        .select_for_update(no_key=True, skip_locked=skip_locked)
    }


class ProcessingExpired(Exception):
    pass


def settle_once(intake, minimum_memory, source_device_id):
    from .recovery import pending_result, processing_label, timed_out
    expected_owner, expected_generation = intake.processing_owner, intake.processing_generation
    lease = getattr(intake, "_lease", None)
    with transaction.atomic():
        current = ScheduledApplication.objects.get(pk=intake.pk)
        if current.status != ScheduledApplication.Status.PROCESSING:
            return current.result
        if timed_out(current):
            raise ProcessingExpired
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('application_name', %s, true)", [processing_label(expected_owner)])
        # Only adopted work has the frozen recovery cutoff. Live requests keep
        # their existing wait semantics; a lost lease permits targeted cleanup
        # of this generated transaction label instead of imposing a new limit.
        if current.recovery_deadline is not None:
            remaining_ms = max(1, ceil((current.recovery_deadline - now()).total_seconds() * 1000))
            with connection.cursor() as cursor:
                cursor.execute("SELECT set_config('statement_timeout', %s, true), "
                               "set_config('transaction_timeout', %s, true)", [str(remaining_ms), str(remaining_ms)])
        gpu_ids = {intake.device_id}
        if source_device_id is not None:
            gpu_ids.add(source_device_id)
        locked_devices = lock_devices(gpu_ids)
        device = locked_devices.get(intake.device_id)
        related_accounts = {intake.account_id}
        if intake.start_mode == ScheduledApplication.Mode.NOW and device is not None:
            related_accounts.update(immediate.waiting_records(intake).values_list("user_id", flat=True))
        accounts = list(get_user_model().objects.filter(pk__in=related_accounts).order_by("pk").select_for_update(no_key=True))
        account = next(record for record in accounts if record.pk == intake.account_id)
        if intake.change_reservation_id is not None and not Reservation.objects.filter(
            pk=intake.change_reservation_id, device_id=source_device_id,
        ).exists():
            # Retry with a complete GPU lock set before taking the business locks.
            return None
        intake = ScheduledApplication.objects.select_for_update().get(pk=intake.pk)
        if intake.status != ScheduledApplication.Status.PROCESSING:
            return intake.result
        # A timeout receipt and final confirmation serialize on this independent
        # durable fence, including when the application row was locked at restart.
        list(ApplicationRecoveryFence.objects.filter(application_id=intake.pk).select_for_update())
        if (intake.processing_owner != expected_owner or intake.processing_generation != expected_generation
                or (expected_owner is not None and (lease is None or not lease.alive()))):
            return pending_result(intake)
        if timed_out(intake):
            raise ProcessingExpired
        # Recheck order after waiting for locks. Recovery workers may race for the GPU.
        from .intake import application_predecessor
        if application_predecessor(intake):
            return None
        if ScheduledApplication.objects.filter(
            overlapping_period(intake.start_at, intake.end_at), device_id=intake.device_id,
            sequence__lt=intake.sequence, status=ScheduledApplication.Status.PROCESSING,
        ).exclude(pk__in=ApplicationRecoveryFence.objects.filter(result__isnull=False).values("application_id")).exists():
            return None

        immediate_use = intake.start_mode == ScheduledApplication.Mode.NOW
        queries = conflict_queries(intake) if device is not None else ()
        waiting = immediate.waiting_records(intake) if device is not None and immediate_use else None
        original = lock_conflicts(queries, waiting, intake.change_reservation_id)
        if original is not None and original.device_id != source_device_id:
            # The source moved while acquiring locks. Release this set before acquiring the new one.
            return None

        checked_at = now()
        if timed_out(intake, checked_at):
            raise ProcessingExpired
        result = {"request_id": str(intake.request_id), "sequence": intake.sequence}
        reason = None
        if not account.is_active or not account.groups.filter(name="member").exists():
            reason = ("ACCOUNT_NOT_MEMBER", "当前账号已无组员资格", [], {})
        if original is not None:
            reason = reason or change_rejection_reason(intake, original, checked_at)
            if reason is None:
                minimum_memory = reservation_minimum(original) or minimum_memory
        if reason is None:
            reason = rejection_reason(intake, device, minimum_memory, checked_at, queries, waiting, immediate_use)
        if reason is None:
            if original is not None:
                result.update(confirm_change(intake, device, original, minimum_memory, checked_at))
            elif immediate_use:
                result.update(immediate.confirm_use(intake, device))
            else:
                result.update(confirm_reservation(intake, device, minimum_memory))
            intake.status = ScheduledApplication.Status.CONFIRMED
        else:
            reason_code, message, conflicts, fields = reason
            result.update(rejected_result(intake, reason_code, message, conflicts, **fields))
            intake.status = ScheduledApplication.Status.REJECTED
        intake.decided_at = checked_at
        intake.result = result
        intake.save(update_fields=["status", "reservation", "usage", "decided_at", "result",
                                   "recovery_started_at", "recovery_deadline"])
        if timed_out(intake, now()):
            # This exception rolls back both the business record and its receipt.
            raise ProcessingExpired
        if expected_owner is not None and not lease.alive():
            raise DatabaseError("Application processing ownership lost during confirmation")
        return result


def settle(intake, minimum_memory):
    while True:
        wait_for_earlier_requests(intake)
        source_device_id = None
        if intake.change_reservation_id is not None:
            source_device_id = Reservation.objects.values_list("device_id", flat=True).get(
                pk=intake.change_reservation_id,
            )
        try:
            result = settle_once(intake, minimum_memory, source_device_id)
        except ProcessingExpired:
            return settle_write_failure(intake.pk, generation=intake.processing_generation)
        if result is not None:
            return result


def settle_write_failure(intake_id, *, generation=None, lease=None):
    from .recovery import finish_timeout, pending_result, timed_out
    close_old_connections()
    with transaction.atomic():
        intake = ScheduledApplication.objects.select_for_update().get(pk=intake_id)
        if intake.status != ScheduledApplication.Status.PROCESSING:
            return intake.result
        if timed_out(intake):
            return finish_timeout(intake)
        if generation is not None and generation != intake.processing_generation:
            return pending_result(intake)
        if lease is not None and not lease.alive():
            return pending_result(intake)
        intake.status = ScheduledApplication.Status.REJECTED
        intake.decided_at = now()
        message = {
            ScheduledApplication.Mode.SCHEDULED: "预约确认写入失败，请重新提交申请",
            ScheduledApplication.Mode.NOW: "用卡确认写入失败，请重新提交申请",
            ScheduledApplication.Mode.CHANGE: "预约修改写入失败，请重新提交",
        }[intake.start_mode]
        result = rejected_result(intake, "CONFIRMATION_WRITE_FAILED", message, [])
        intake.result = {"request_id": str(intake.request_id), "sequence": intake.sequence, **result}
        intake.save(update_fields=["status", "decided_at", "result"])
        return intake.result


def submit_application(payload, *, account_id, received_at, change_reservation_id=None):
    from .recovery import public_result, response
    def prior_response():
        prior = ScheduledApplication.objects.filter(account_id=account_id, request_id=request_id).first()
        if prior is None:
            return None
        if (not same_payload(prior.original_payload, payload) or prior.change_reservation_id != change_reservation_id
                or change_reservation_id is not None):
            raise RequestIdAlreadyUsed
        return response(prior)

    device_id = payload.get("device_id")
    slot = intake_slot(device_id) if valid_device_id(device_id) else nullcontext()
    with slot:
        original_minimum = None
        if change_reservation_id is not None:
            original = Reservation.objects.select_related("scheduledapplication").get(
                pk=change_reservation_id, user_id=account_id,
            )
            original_minimum = reservation_minimum(original)
        request_id = parse_request_id(payload.get("request_id"))
        if request_id is not None:
            previous = prior_response()
            if previous is not None:
                return previous
        application = normalize_application(
            payload, account_id=account_id, received_at=received_at, change_reservation_id=change_reservation_id,
            original_minimum=original_minimum,
        )
        try:
            intake = record_intake(application, payload)
        except RequestIdAlreadyUsed:
            return prior_response()

    try:
        wait_for_earlier_requests(intake)
        result = settle(intake, application.min_memory_gb)
    except DatabaseError:
        _logger.exception("Unable to complete application %s", intake.pk)
        result = settle_write_failure(intake.pk, generation=intake.processing_generation, lease=intake._lease)
    finally:
        intake._lease.close()
    with _progress:
        _progress.notify_all()
    if result["code"] == "RESERVATION_NOT_FOUND":
        return 404, result
    if result["code"] == "APPLICATION_PENDING":
        return 202, result
    return (200 if result["code"] in ("RESERVATION_CONFIRMED", "USE_CONFIRMED", "RESERVATION_CHANGED") else 409), public_result(result)
