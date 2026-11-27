"""Durable application recovery, with PostgreSQL session locks as liveness proof.

The lock connection is deliberately independent of the business transaction. A
crashed process loses it immediately; a slow live worker retains it. Generations
fence workers whose lock connection was lost and whose work has been reclaimed.
"""
from copy import deepcopy
from hashlib import blake2b
from logging import getLogger
from threading import BoundedSemaphore, Lock, Thread
from uuid import uuid4

import psycopg
from django.conf import settings
from django.db import DatabaseError, close_old_connections, connection, transaction
from django.utils.timezone import now

from .models import ApplicationRecoveryFence, ScheduledApplication


logger = getLogger(__name__)
_start_lock = Lock()
_started = False
_worker_slots = BoundedSemaphore(4)
_now_worker_slots = BoundedSemaphore(4)


def processing_label(owner):
    return f"gpu-application:{owner}"


def clean_abandoned_transaction(owner):
    """Called only while holding the absent owner's advisory lease.

    Transaction-local generated labels cannot match unrelated sessions. Filter
    the database and database role as well; never signal a PID supplied by a
    client or selected merely by process age.
    """
    if owner is not None:
        with connection.cursor() as cursor:
            cursor.execute("""SELECT pg_terminate_backend(pid) FROM pg_stat_activity
                WHERE datname=current_database() AND usename=current_user
                  AND application_name=%s AND pid<>pg_backend_pid()
                  AND xact_start IS NOT NULL""", [processing_label(owner)])
            cursor.fetchall()


def owner_key(owner):
    return int.from_bytes(blake2b(owner.bytes, digest_size=8, person=b"gpu-owner").digest(), "big", signed=True)


class OwnerLease:
    def __init__(self, owner=None, *, try_only=False):
        self.owner = owner or uuid4()
        params = connection.get_connection_params()
        params["connect_timeout"] = 2
        self.connection = psycopg.connect(**params, autocommit=True)
        self.key = owner_key(self.owner)
        try:
            with self.connection.cursor() as cursor:
                cursor.execute("SELECT pg_try_advisory_lock(%s::bigint)", [self.key])
                self.acquired = cursor.fetchone()[0]
        except BaseException:
            self.close()
            raise
        if not self.acquired:
            self.close()

    def alive(self):
        if self.connection.closed:
            return False
        try:
            # Verify the actual lock: a successful ping alone is not ownership.
            with self.connection.cursor() as cursor:
                cursor.execute("""SELECT EXISTS (
                    SELECT 1 FROM pg_locks WHERE pid = pg_backend_pid()
                    AND locktype = 'advisory' AND granted AND objsubid = 1
                    AND classid = %s::oid AND objid = %s::oid
                )""", [(self.key >> 32) & 0xffffffff, self.key & 0xffffffff])
                return cursor.fetchone()[0]
        except psycopg.Error:
            return False

    def close(self):
        self.connection.close()


def pending_result(intake):
    return {"code": "APPLICATION_PENDING", "message": "处理中", "request_id": str(intake.request_id),
            "sequence": intake.sequence, "start_at": intake.start_at.isoformat(), "end_at": intake.end_at.isoformat()}


def public_result(result):
    if result is None:
        return None
    from .starts import public_reasons
    result = deepcopy(result)
    if "contact" in result or "contact_user_id" in result:
        result = public_reasons([result])[0]
    return result


def response(intake):
    apply_fence(intake, result=True)
    if intake.status == ScheduledApplication.Status.PROCESSING:
        return 202, pending_result(intake)
    code = intake.result["code"]
    return (200 if intake.status == ScheduledApplication.Status.CONFIRMED else
            404 if code == "RESERVATION_NOT_FOUND" else 409), public_result(intake.result)


def application_data(intake):
    apply_fence(intake, result=True)
    def timestamp(value):
        return value.isoformat() if value is not None else None
    return {"request_id": str(intake.request_id), "sequence": intake.sequence, "start_mode": intake.start_mode,
            "status": intake.status, "original_payload": intake.original_payload,
            **{key: timestamp(getattr(intake, key)) for key in (
                "received_at", "start_at", "end_at", "recovery_started_at", "recovery_deadline",
            )}, "result": public_result(intake.result)}


def timed_out(intake, checked_at=None):
    fence = apply_fence(intake)
    return (fence is not None and fence.result is not None) or (
        intake.recovery_deadline is not None and (checked_at or now()) >= intake.recovery_deadline
    )


def apply_fence(intake, *, result=False):
    fence = ApplicationRecoveryFence.objects.filter(application_id=intake.pk).first()
    if fence is not None:
        intake.recovery_started_at = fence.started_at
        intake.recovery_deadline = fence.deadline
        if result and intake.status == "PROCESSING" and fence.result is not None:
            intake.status = "REJECTED"
            intake.result = fence.result
            intake.decided_at = fence.decided_at
    return fence


def timeout_result(intake):
    from .reservations import rejected_result
    return {"request_id": str(intake.request_id), "sequence": intake.sequence,
            **rejected_result(intake, "APPLICATION_PROCESSING_TIMEOUT", "处理超时", [])}


def finish_timeout(intake):
    intake.status = ScheduledApplication.Status.REJECTED
    intake.decided_at = now()
    fence = ApplicationRecoveryFence.objects.filter(application_id=intake.pk).select_for_update().first()
    apply_fence(intake)
    intake.result = fence.result if fence is not None and fence.result is not None else timeout_result(intake)
    if fence is not None:
        if fence.result is None:
            fence.result, fence.decided_at = intake.result, intake.decided_at
            fence.save(update_fields=["result", "decided_at"])
        intake.decided_at = fence.decided_at
    intake.save(update_fields=["status", "decided_at", "result", "recovery_started_at", "recovery_deadline"])
    return intake.result


def expire_recoveries():
    # No GPU/account locks: blocked rechecks must not stall independent expiry.
    ids = list(ScheduledApplication.objects.filter(status="PROCESSING", pk__in=
        ApplicationRecoveryFence.objects.filter(deadline__lte=now()).values("application_id"),
    ).values_list("pk", flat=True))
    for pk in ids:
        with transaction.atomic():
            fence = ApplicationRecoveryFence.objects.select_for_update(skip_locked=True).filter(
                application_id=pk,
            ).first()
            if fence is None:
                continue
            intake = ScheduledApplication.objects.get(pk=pk)
            if intake.status != "PROCESSING":
                continue
            if fence.result is None:
                fence.result, fence.decided_at = timeout_result(intake), now()
                fence.save(update_fields=["result", "decided_at"])
            # A dead DB backend may still hold this row while executing a blocked
            # query. The independent fence receipt is already durable and public.
            intake = ScheduledApplication.objects.select_for_update(skip_locked=True).filter(pk=pk).first()
            if intake is not None and intake.status == "PROCESSING":
                finish_timeout(intake)


def run_recovered(intake, lease, slots=None):
    from . import reservations
    from .search import parse_memory
    close_old_connections()
    intake._lease = lease
    try:
        reservations.wait_for_earlier_requests(intake)
        reservations.settle(intake, parse_memory(intake.original_payload.get("min_memory_gb")))
    except DatabaseError:
        logger.exception("Application recovery failed for %s", intake.pk)
        reservations.settle_write_failure(intake.pk, generation=intake.processing_generation, lease=lease)
    finally:
        lease.close()
        close_old_connections()
        (slots or _worker_slots).release()


def _scan_recovery_once(*, dispatch=True):
    from .intake import application_predecessor
    expire_recoveries()
    claimed = []
    workers = []
    # Every orphan visible in this scan receives the same fixed recovery clock.
    recovered_at = now()
    candidates = list(ScheduledApplication.objects.filter(status="PROCESSING").order_by(
        "device_id", "sequence",
    ).values("pk", "processing_owner", "start_mode", "device_id", "sequence", "start_at", "end_at"))
    # Snapshot all live leases in one query, rather than opening a connection
    # per backlog entry. Every observed orphan gets its first clock before we
    # adopt any work, including work which exceeds this process's capacity.
    with connection.cursor() as cursor:
        cursor.execute("SELECT classid::bigint, objid::bigint FROM pg_locks "
                       "WHERE locktype='advisory' AND granted AND objsubid=1 "
                       "AND database=(SELECT oid FROM pg_database WHERE datname=current_database())")
        live_keys = {(high << 32) | low for high, low in cursor.fetchall()}
    candidates = [item for item in candidates if item["processing_owner"] is None
                  or owner_key(item["processing_owner"]) & ((1 << 64) - 1) not in live_keys]
    still_pending = set(ScheduledApplication.objects.filter(
        pk__in=[item["pk"] for item in candidates], status="PROCESSING",
    ).values_list("pk", flat=True))
    candidates = [item for item in candidates if item["pk"] in still_pending]
    ApplicationRecoveryFence.objects.bulk_create([
        ApplicationRecoveryFence(application_id=item["pk"], started_at=recovered_at,
                                 deadline=recovered_at + settings.APPLICATION_RECOVERY_WINDOW)
        for item in candidates if item["start_mode"] != ScheduledApplication.Mode.NOW
    ], ignore_conflicts=True)
    for candidate in candidates:
        pk = candidate["pk"]
        # Waiting behind a predecessor is not executable work. Do not spend
        # bounded worker slots on the same card's blocked overlap queue.
        if dispatch and ScheduledApplication.objects.filter(
            device_id=candidate["device_id"], sequence__lt=candidate["sequence"], status="PROCESSING",
            start_at__lt=candidate["end_at"], end_at__gt=candidate["start_at"],
        ).exclude(pk__in=ApplicationRecoveryFence.objects.filter(result__isnull=False).values("application_id")).exists():
            continue
        # Do not spend recovery capacity on ordinary work blocked behind a
        # maintenance batch. That batch may itself await another GPU's orphan.
        if dispatch and application_predecessor(pk):
            continue
        old_lease = lease = None
        slots = _now_worker_slots if candidate["start_mode"] == ScheduledApplication.Mode.NOW else _worker_slots
        reserved = dispatch and slots.acquire(blocking=False)
        if dispatch and not reserved:
            continue
        try:
            # Detect liveness without waiting for the receipt/business row lock.
            if candidate["processing_owner"] is not None:
                old_lease = OwnerLease(candidate["processing_owner"], try_only=True)
                if not old_lease.acquired:
                    continue
            if not ScheduledApplication.objects.filter(
                pk=pk, status="PROCESSING", processing_owner=candidate["processing_owner"],
            ).exists():
                continue
            clean_abandoned_transaction(candidate["processing_owner"])
            with transaction.atomic():
                intake = ScheduledApplication.objects.select_for_update(skip_locked=True).filter(
                    pk=pk, status="PROCESSING",
                ).first()
                if intake is None:
                    continue
                if intake.processing_owner != candidate["processing_owner"]:
                    continue
                apply_fence(intake)
                if timed_out(intake):
                    finish_timeout(intake)
                    continue
                if dispatch:
                    lease = OwnerLease()
                    intake.processing_owner = lease.owner
                    intake.processing_generation += 1
                if intake.recovery_started_at is None and intake.start_mode == ScheduledApplication.Mode.NOW:
                    intake.recovery_started_at = recovered_at
                intake.save(update_fields=["processing_owner", "processing_generation", "recovery_started_at",
                                           "recovery_deadline"])
            if dispatch:
                worker = Thread(target=run_recovered, args=(intake, lease, slots), daemon=True,
                                name=f"application-recovery-{intake.pk}")
                try:
                    worker.start()
                except RuntimeError:
                    logger.exception("Application recovery worker dispatch will retry")
                    continue
                lease = None
                reserved = False  # worker now owns both lease and capacity
                workers.append(worker)
                claimed.append(intake.pk)
        finally:
            if old_lease is not None:
                old_lease.close()
            if lease is not None:
                lease.close()
            if reserved:
                slots.release()
    return claimed, workers


def scan_recovery(*, dispatch=True, wait=False):
    claimed = []
    while True:
        adopted, workers = _scan_recovery_once(dispatch=dispatch)
        claimed.extend(adopted)
        if not wait or not workers:
            return claimed
        for worker in workers:
            while worker.is_alive():
                expire_recoveries()
                worker.join(0.1)


def recovery_loop(stop=None):
    from threading import Event
    stop = stop or Event()
    while not stop.is_set():
        try:
            close_old_connections()
            scan_recovery()
            from .maintenance import scan_due
            scan_due()
            from .coordination import recover
            recover()
        except (DatabaseError, psycopg.Error):
            logger.exception("Application recovery scan will retry")
        finally:
            close_old_connections()
        stop.wait(0.25)


def start_recovery():
    global _started
    with _start_lock:
        if not _started:
            _started = True
            Thread(target=recovery_loop, daemon=True, name="application-recovery-scan").start()


class RecoveryMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        # Middleware construction is shared by WSGI runserver and ASGI startup.
        import sys
        if settings.APPLICATION_RECOVERY_AUTOSTART and "test" not in sys.argv:
            start_recovery()

    def __call__(self, request):
        return self.get_response(request)
