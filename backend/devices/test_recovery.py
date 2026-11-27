from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import psycopg
from threading import Barrier, BoundedSemaphore, Event, Lock
from time import monotonic, sleep
from urllib.parse import urlsplit
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, connection, connections, transaction
from django.conf import settings
from django.test import Client, LiveServerTestCase, TransactionTestCase, override_settings
from django.utils.timezone import now

from . import recovery, reservations
from .application import normalize_application
from .models import (ApplicationRecoveryFence, Device, DeviceUse, DeviceUseReleaseMatch, GroupContact,
                     ClaimHold, DeviceWait, Reservation, ScheduledApplication, Server)


@override_settings(APPLICATION_RECOVERY_AUTOSTART=False)
class ApplicationRecoveryTests(TransactionTestCase):
    def setUp(self):
        group = Group.objects.create(name="member")
        self.users = [get_user_model().objects.create_user(f"recovery-{i}") for i in range(2)]
        for user in self.users:
            user.groups.add(group)
        self.card = Device.objects.create(server=Server.objects.create(name="recovery"),
                                          gpu_identifier="GPU", memory_gb=24)
        self.received = now()

    def payload(self, **fields):
        return {"request_id": str(uuid4()), "device_id": self.card.pk, "start_mode": "scheduled",
                "min_memory_gb": "16", "duration_minutes": "30",
                "start_at": (self.received + timedelta(hours=1)).isoformat(), **fields}

    def intake(self, payload=None, *, user=0, orphan=False):
        payload = payload or self.payload()
        data = normalize_application(payload, account_id=self.users[user].pk, received_at=self.received)
        intake = reservations.record_intake(data, payload)
        self.addCleanup(intake._lease.close)
        if orphan:
            intake._lease.close()
        return intake

    def session(self, user=0):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.users[user])
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        return client, {"X-CSRFToken": csrf, "X-Application-Account": str(self.users[user].pk)}

    def post(self, client, headers, path, payload):
        return client.post(path, payload, content_type="application/json", headers=headers)

    def test_scheduled_original_receipt_survives_cancel_and_past_start(self):
        payload = self.payload()
        client, headers = self.session()
        first = self.post(client, headers, "/api/applications/", payload).json()
        receipt = ScheduledApplication.objects.get()
        reservation = receipt.reservation
        from .cancellations import cancel_reservation
        cancel_reservation(reservation.pk, account_id=self.users[0].pk, version=reservation.version)
        with patch("devices.views.now", return_value=receipt.end_at + timedelta(hours=1)):
            for path in ("/api/applications/", f"/api/applications/{receipt.request_id}/retry/"):
                response = self.post(client, headers, path, payload)
                self.assertEqual((response.status_code, response.json()), (200, first))
        result = client.get(f"/api/applications/{receipt.request_id}/", headers=headers).json()
        self.assertEqual(result["result"], first)
        self.assertEqual(result["original_payload"], payload)
        self.assertEqual((Reservation.objects.count(), result["sequence"]), (1, 1))

    def test_now_receipt_retains_original_period_after_release_and_repeat_release(self):
        payload = self.payload(start_mode="now")
        del payload["start_at"]
        client, headers = self.session()
        first = self.post(client, headers, "/api/applications/", payload).json()
        receipt = ScheduledApplication.objects.get()
        from .uses import release_use
        released = release_use(receipt.usage_id, account_id=self.users[0].pk)
        self.assertEqual(released, release_use(receipt.usage_id, account_id=self.users[0].pk))
        self.assertEqual(DeviceUseReleaseMatch.objects.count(), 1)
        with patch("devices.views.now", return_value=receipt.received_at + timedelta(minutes=5)):
            response = self.post(client, headers, "/api/applications/", payload)
        self.assertEqual((response.status_code, response.json()), (200, first))
        self.assertEqual(DeviceUse.objects.count(), 1)

    def test_read_is_readonly_retry_requires_owner_csrf_binding_and_exact_parameters(self):
        intake = self.intake()
        path = f"/api/applications/{intake.request_id}/"
        client, headers = self.session()
        other, other_headers = self.session(1)
        admin = get_user_model().objects.create_user("recovery-admin")
        admin.groups.add(Group.objects.create(name="admin"))
        self.users.append(admin)
        administrator, admin_headers = self.session(2)
        anonymous = Client(enforce_csrf_checks=True)
        anon_csrf = anonymous.get("/api/auth/csrf/").json()["csrf_token"]
        anon_headers = {"X-CSRFToken": anon_csrf, "X-Application-Account": str(self.users[0].pk)}
        before = list(ScheduledApplication.objects.values())
        for repetition in range(3):
            with self.subTest(repetition=repetition + 1):
                self.assertIsNone(client.get(path, headers=headers).json()["result"])
                self.assertEqual(self.post(client, headers, path + "retry/", intake.original_payload).status_code, 202)
                for changed in ({"duration_minutes": "31"}, {"device_id": True}):
                    self.assertEqual(self.post(client, headers, path + "retry/", intake.original_payload | changed
                                               ).json()["code"], "REQUEST_ID_ALREADY_USED")
                self.assertEqual(self.post(client, {}, path + "retry/", intake.original_payload).status_code, 403)
                self.assertEqual(client.get(path, headers={"X-Application-Account": "999"}).status_code, 409)
                wrong_binding = headers | {"X-Application-Account": "999"}
                self.assertEqual(self.post(client, wrong_binding, path + "retry/", intake.original_payload).status_code, 409)
                for response in (other.get(path, headers=other_headers), self.post(other, other_headers,
                                 path + "retry/", intake.original_payload)):
                    self.assertEqual((response.status_code, response.json()["code"]), (404, "APPLICATION_NOT_FOUND"))
                    self.assertNotIn("original_payload", response.json())
                for reader, reader_headers, expected in ((administrator, admin_headers, 403),
                                                          (anonymous, anon_headers, 401)):
                    self.assertEqual(reader.get(path, headers=reader_headers).status_code, expected)
                    self.assertEqual(self.post(reader, reader_headers, path + "retry/", intake.original_payload).status_code,
                                     expected)
        self.assertEqual(before, list(ScheduledApplication.objects.values()))
        self.assertFalse(Reservation.objects.exists())
        self.users[0].groups.add(Group.objects.get(name="admin"))
        for repetition in range(3):
            self.assertEqual(client.get(path, headers=headers).status_code, 200)
            self.assertEqual(self.post(client, headers, path + "retry/", intake.original_payload).status_code, 202)

    def test_active_worker_is_not_adopted_by_scanner_and_queries_do_not_send_again(self):
        intake = self.intake()
        client, headers = self.session()
        self.assertEqual(recovery.scan_recovery(), [])
        self.assertFalse(ApplicationRecoveryFence.objects.exists())
        for path in ("/api/applications/", f"/api/applications/{intake.request_id}/retry/"):
            response = self.post(client, headers, path, intake.original_payload)
            self.assertEqual((response.status_code, response.json()["sequence"]), (202, 1))
        result = reservations.settle(intake, 16)
        self.assertEqual(result["code"], "RESERVATION_CONFIRMED")
        self.assertEqual(Reservation.objects.count(), 1)

    def test_two_orphans_recover_in_original_order_and_keep_fixed_clock(self):
        first = self.intake(orphan=True)
        second = self.intake(user=1, orphan=True)
        recovery.scan_recovery(wait=True)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.status, second.status), ("CONFIRMED", "REJECTED"))
        self.assertEqual(second.result["reason_code"], "RESERVATION_OVERLAP")
        self.assertEqual(first.recovery_started_at, second.recovery_started_at)
        self.assertEqual(first.recovery_deadline - first.recovery_started_at, timedelta(seconds=30))
        before = list(ScheduledApplication.objects.values())
        recovery.scan_recovery(wait=True)
        self.assertEqual(before, list(ScheduledApplication.objects.values()))

    def test_locked_orphan_gets_durable_start_boundary_before_row_is_writable(self):
        intake = self.intake(orphan=True)
        locked, release = Event(), Event()
        def hold():
            try:
                with transaction.atomic():
                    ScheduledApplication.objects.select_for_update().get(pk=intake.pk)
                    locked.set()
                    self.assertTrue(release.wait(5))
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=1) as pool:
            work = pool.submit(hold)
            self.assertTrue(locked.wait(3))
            try:
                recovery.scan_recovery(dispatch=False)
                fence = ApplicationRecoveryFence.objects.get(application_id=intake.pk)
                self.assertEqual(recovery.application_data(intake)["recovery_started_at"], fence.started_at.isoformat())
                later = fence.deadline
                with patch("devices.recovery.now", return_value=later):
                    recovery.scan_recovery(dispatch=False)
                    public = recovery.application_data(ScheduledApplication.objects.get(pk=intake.pk))
                    self.assertEqual(public["status"], "REJECTED")
                    self.assertEqual(public["result"]["reason_code"], "APPLICATION_PROCESSING_TIMEOUT")
                    self.assertIsNotNone(ApplicationRecoveryFence.objects.get().result)
                self.assertEqual(ApplicationRecoveryFence.objects.get().deadline, fence.deadline)
            finally:
                release.set()
            work.result(3)
        # Once timeout is durable, a wall-clock rollback cannot reopen the request.
        with (patch("devices.recovery.now", return_value=self.received),
              patch("devices.reservations.now", return_value=self.received)):
            recovery.scan_recovery(wait=True)
            result = reservations.settle(intake, 16)
        self.assertEqual(result["reason_code"], "APPLICATION_PROCESSING_TIMEOUT")
        self.assertFalse(Reservation.objects.exists())

    def test_timeout_old_request_releases_later_new_application(self):
        first = self.intake(orphan=True)
        recovery.scan_recovery(dispatch=False)
        fence = ApplicationRecoveryFence.objects.get()
        ApplicationRecoveryFence.objects.update(started_at=self.received - timedelta(seconds=31),
                                                deadline=self.received - timedelta(seconds=1))
        ScheduledApplication.objects.filter(pk=first.pk).update(
            recovery_started_at=self.received - timedelta(seconds=31),
            recovery_deadline=self.received - timedelta(seconds=1))
        recovery.expire_recoveries()
        later = self.intake(user=1)
        self.assertEqual(reservations.settle(later, 16)["code"], "RESERVATION_CONFIRMED")
        first.refresh_from_db()
        self.assertEqual(first.result["reason_code"], "APPLICATION_PROCESSING_TIMEOUT")
        self.assertEqual(Reservation.objects.count(), 1)

    def test_generation_fences_late_worker_even_before_deadline(self):
        original = self.intake(orphan=True)
        recovery.scan_recovery(dispatch=False)
        result = reservations.settle(original, 16)
        self.assertEqual(result["code"], "APPLICATION_PENDING")
        self.assertFalse(Reservation.objects.exists())
        recovery.scan_recovery(wait=True)
        self.assertEqual(Reservation.objects.count(), 1)

    def test_now_orphan_uses_original_period_without_new_timeout_policy(self):
        payload = self.payload(start_mode="now")
        del payload["start_at"]
        intake = self.intake(payload, orphan=True)
        with patch("devices.reservations.now", return_value=intake.end_at):
            recovery.scan_recovery(wait=True)
        intake.refresh_from_db()
        self.assertEqual(intake.result["reason_code"], "USE_PERIOD_ELAPSED")
        self.assertIsNone(intake.recovery_deadline)
        self.assertFalse(ApplicationRecoveryFence.objects.exists())
        self.assertFalse(DeviceUse.objects.exists())

    def test_recovery_rechecks_current_member_and_active_eligibility(self):
        for inactive in (False, True):
            with self.subTest(inactive=inactive):
                intake = self.intake(orphan=True)
                if inactive:
                    self.users[0].is_active = False
                    self.users[0].save()
                else:
                    self.users[0].groups.clear()
                recovery.scan_recovery(wait=True)
                intake.refresh_from_db()
                self.assertEqual(intake.result["reason_code"], "ACCOUNT_NOT_MEMBER")
                self.assertFalse(Reservation.objects.exists())
                self.users[0].is_active = True
                self.users[0].save()
                self.users[0].groups.add(Group.objects.get(name="member"))

    def test_orphan_change_rechecks_original_version_and_unblocks_new_request(self):
        reservation = Reservation.objects.create(device=self.card, user=self.users[0],
                                                start_at=self.received + timedelta(hours=2),
                                                end_at=self.received + timedelta(hours=3), min_memory_gb="16")
        payload = self.payload(version=1)
        del payload["start_mode"]
        data = normalize_application(payload, account_id=self.users[0].pk, received_at=self.received,
                                     change_reservation_id=reservation.pk, original_minimum=16)
        intake = reservations.record_intake(data, payload)
        intake._lease.close()
        Reservation.objects.filter(pk=reservation.pk).update(version=2)
        later = self.intake(user=1, orphan=True)
        recovery.scan_recovery(wait=True)
        intake.refresh_from_db()
        later.refresh_from_db()
        self.assertEqual(intake.result["reason_code"], "STALE_RESERVATION")
        self.assertEqual(later.status, "CONFIRMED")

    def test_database_insert_wait_crossing_deadline_rolls_back_business_and_receipt(self):
        intake = self.intake()
        ApplicationRecoveryFence.objects.create(application_id=intake.pk, started_at=now(),
                                                deadline=now() + timedelta(milliseconds=300))
        with connection.cursor() as cursor:
            cursor.execute("""CREATE FUNCTION recovery_test_slow_insert() RETURNS trigger AS $$
                BEGIN PERFORM pg_sleep(0.6); RETURN NEW; END; $$ LANGUAGE plpgsql""")
            cursor.execute("CREATE TRIGGER recovery_test_wait BEFORE INSERT ON devices_reservation "
                           "FOR EACH ROW EXECUTE FUNCTION recovery_test_slow_insert()")
        try:
            with self.assertLogs("devices.reservations", level="ERROR"):
                # submit's error path is exercised with the already-recorded active intake.
                try:
                    reservations.settle(intake, 16)
                except Exception:
                    reservations._logger.exception("Expected actual PostgreSQL write timeout")
                    reservations.settle_write_failure(intake.pk, generation=intake.processing_generation)
            intake.refresh_from_db()
            self.assertEqual(intake.result["reason_code"], "APPLICATION_PROCESSING_TIMEOUT")
            self.assertFalse(Reservation.objects.exists())
        finally:
            with connection.cursor() as cursor:
                cursor.execute("DROP TRIGGER recovery_test_wait ON devices_reservation")
                cursor.execute("DROP FUNCTION recovery_test_slow_insert()")

    def test_combined_gpu_then_insert_wait_keeps_original_overall_deadline(self):
        intake = self.intake()
        started = now()
        deadline = started + timedelta(seconds=1.5)
        ApplicationRecoveryFence.objects.create(application_id=intake.pk, started_at=started, deadline=deadline)
        with connection.cursor() as cursor:
            cursor.execute("""CREATE FUNCTION recovery_test_combined_wait() RETURNS trigger AS $$
                BEGIN PERFORM pg_sleep(2); RETURN NEW; END; $$ LANGUAGE plpgsql""")
            cursor.execute("CREATE TRIGGER recovery_test_combined_wait BEFORE INSERT ON devices_reservation "
                           "FOR EACH ROW EXECUTE FUNCTION recovery_test_combined_wait()")
        reached = Event()
        worker_pid = []
        failure_info = {}
        original_settle_once = reservations.settle_once
        def identify_worker(*args):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                worker_pid.append(cursor.fetchone()[0])
            reached.set()
            return original_settle_once(*args)
        def work():
            try:
                try:
                    result = reservations.settle(intake, 16)
                except DatabaseError as failure:
                    failure_info["database_error"] = str(failure)
                    failure_info["failed_at"] = now()
                    result = reservations.settle_write_failure(intake.pk, generation=intake.processing_generation,
                                                               lease=intake._lease)
                failure_info["settled_at"] = now()
                return result
            finally:
                connections.close_all()
        try:
            with ThreadPoolExecutor(max_workers=1) as pool, patch.object(reservations, "settle_once", side_effect=identify_worker):
                with transaction.atomic(), connection.cursor() as cursor:
                    Device.objects.select_for_update().get(pk=self.card.pk)
                    pending = pool.submit(work)
                    self.assertTrue(reached.wait(2))
                    end = monotonic() + 1
                    while monotonic() < end:
                        cursor.execute("SELECT pg_backend_pid()=ANY(pg_blocking_pids(%s))", [worker_pid[0]])
                        if cursor.fetchone()[0]:
                            break
                        sleep(0.01)
                    else:
                        self.fail("Worker did not enter the initial GPU lock wait")
                    sleep(max(0, (started + timedelta(seconds=0.9) - now()).total_seconds()))
                    gpu_released_at = now()
                inserted_wait_seen = False
                end = monotonic() + 1
                while monotonic() < end and not pending.done():
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT wait_event='PgSleep' AND query LIKE %s "
                                       "FROM pg_stat_activity WHERE pid=%s", ['INSERT INTO "devices_reservation"%', worker_pid[0]])
                        row = cursor.fetchone()
                        if row and row[0]:
                            inserted_wait_seen = True
                            break
                    sleep(0.01)
                self.assertTrue(inserted_wait_seen, "The same transaction must also wait inside the actual INSERT")
                result = pending.result(timeout=3)
            self.assertEqual(result["reason_code"], "APPLICATION_PROCESSING_TIMEOUT")
            self.assertLessEqual(failure_info["settled_at"], deadline + timedelta(milliseconds=400))
            self.assertFalse(Reservation.objects.exists())
            intake.refresh_from_db()
            self.assertEqual(intake.status, "REJECTED")
            path = os.environ.get("STORY210_CONCURRENCY_EVIDENCE_DIR")
            if path:
                destination = Path(path)
                destination.mkdir(parents=True, exist_ok=True)
                (destination / "combined-gpu-insert-deadline.json").write_text(json.dumps({
                    "started_at": started, "deadline": deadline, "gpu_released_at": gpu_released_at,
                    "worker_pid": worker_pid, "insert_wait_seen": inserted_wait_seen, **failure_info,
                    "result": result, "applications": list(ScheduledApplication.objects.values()),
                    "fences": list(ApplicationRecoveryFence.objects.values()),
                    "reservations": list(Reservation.objects.values()),
                }, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
        finally:
            with connection.cursor() as cursor:
                cursor.execute("DROP TRIGGER recovery_test_combined_wait ON devices_reservation")
                cursor.execute("DROP FUNCTION recovery_test_combined_wait()")

    @override_settings(APPLICATION_RECOVERY_WINDOW=timedelta(milliseconds=100))
    def test_live_wait_outlasts_recovery_window_without_new_live_timeout(self):
        intake = self.intake()
        entered = Event()
        original = reservations.lock_devices
        def lock(*args, **kwargs):
            entered.set()
            return original(*args, **kwargs)
        def work():
            try:
                return reservations.settle(intake, 16)
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(reservations, "lock_devices", side_effect=lock):
            with transaction.atomic():
                Device.objects.select_for_update().get(pk=self.card.pk)
                pending = pool.submit(work)
                self.assertTrue(entered.wait(3))
                sleep(0.4)
                self.assertFalse(pending.done())
                self.assertEqual(recovery.scan_recovery(), [])
                self.assertFalse(ApplicationRecoveryFence.objects.exists())
            self.assertEqual(pending.result(timeout=4)["code"], "RESERVATION_CONFIRMED")

    def test_bounded_backlog_establishes_all_first_fences_and_makes_progress(self):
        intakes = [self.intake(self.payload(start_at=(self.received + timedelta(hours=index + 1)).isoformat()), orphan=True)
                   for index in range(10)]
        release = Event()
        entered = []
        gate = Lock()
        original = reservations.settle
        def held(intake, memory):
            with gate:
                entered.append(intake.pk)
            self.assertTrue(release.wait(5))
            return original(intake, memory)
        slots = BoundedSemaphore(2)
        with patch.object(recovery, "_worker_slots", slots), patch.object(reservations, "settle", side_effect=held):
            try:
                adopted = recovery.scan_recovery()
                self.assertEqual(len(adopted), 2)
                self.assertEqual(ApplicationRecoveryFence.objects.count(), 10)
                original_clocks = list(ApplicationRecoveryFence.objects.order_by("pk").values("application_id", "started_at", "deadline"))
                self.assertEqual(len({row["started_at"] for row in original_clocks}), 1)
                self.assertEqual(recovery.scan_recovery(), [])
                self.assertEqual(ScheduledApplication.objects.filter(processing_generation=2).count(), 2)
                self.assertEqual(original_clocks, list(ApplicationRecoveryFence.objects.order_by("pk").values(
                    "application_id", "started_at", "deadline")))
                with connection.cursor() as cursor:
                    cursor.execute("SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND granted AND objsubid=1 "
                                   "AND database=(SELECT oid FROM pg_database WHERE datname=current_database())")
                    self.assertEqual(cursor.fetchone()[0], 2)
            finally:
                release.set()
            end = monotonic() + 4
            while len(entered) < 2 or ScheduledApplication.objects.filter(status="CONFIRMED").count() < 2:
                self.assertLess(monotonic(), end)
                sleep(0.02)
            recovery.scan_recovery(wait=True)
            self.assertEqual(Reservation.objects.count(), 10)
            self.assertFalse(ScheduledApplication.objects.filter(status="PROCESSING").exists())
            self.assertEqual(original_clocks, list(ApplicationRecoveryFence.objects.order_by("pk").values(
                "application_id", "started_at", "deadline")))

    def test_failed_worker_dispatch_releases_lease_and_capacity(self):
        intake = self.intake(orphan=True)
        slots = BoundedSemaphore(1)
        with patch.object(recovery, "_worker_slots", slots):
            with patch.object(recovery.Thread, "start", side_effect=RuntimeError("dispatch unavailable")):
                with self.assertLogs("devices.recovery", level="ERROR"):
                    recovery.scan_recovery()
            self.assertTrue(slots.acquire(blocking=False))
            slots.release()
            current = ScheduledApplication.objects.get(pk=intake.pk)
            probe = recovery.OwnerLease(current.processing_owner)
            try:
                self.assertTrue(probe.acquired)
            finally:
                probe.close()
            recovery.scan_recovery(wait=True)
            self.assertEqual(Reservation.objects.count(), 1)

    def test_dispatch_failure_does_not_stop_the_following_recovery_loop_scan(self):
        from threading import Event
        self.intake(orphan=True)
        stop = Event()
        original_scan = recovery.scan_recovery
        scans = []
        def scan():
            scans.append(len(scans) + 1)
            if len(scans) == 1:
                with patch.object(recovery.Thread, "start", side_effect=RuntimeError("thread capacity")):
                    return original_scan()
            original_scan(wait=True)
            stop.set()
        with patch.object(recovery, "scan_recovery", side_effect=scan), self.assertLogs("devices.recovery", level="ERROR"):
            recovery.recovery_loop(stop)
        self.assertEqual(scans, [1, 2])
        self.assertEqual(Reservation.objects.count(), 1)

    def test_lease_connection_failure_is_bounded_releases_capacity_and_retries(self):
        self.intake(orphan=True)
        slots = BoundedSemaphore(1)
        original_connect = recovery.psycopg.connect
        attempts = []
        def fail_connection(**params):
            attempts.append(params["connect_timeout"])
            raise psycopg.OperationalError("connection attempt timed out")
        with patch.object(recovery, "_worker_slots", slots):
            with patch.object(recovery.psycopg, "connect", side_effect=fail_connection):
                with self.assertRaises(psycopg.OperationalError):
                    recovery.scan_recovery()
            self.assertEqual(attempts, [2])
            self.assertTrue(slots.acquire(blocking=False))
            slots.release()
            with patch.object(recovery.psycopg, "connect", wraps=original_connect):
                recovery.scan_recovery(wait=True)
            self.assertEqual(Reservation.objects.count(), 1)

    def test_four_locked_now_recoveries_do_not_starve_timed_scheduled_recovery(self):
        locked, release = Event(), Event()
        cards = [self.card] + [Device.objects.create(server=self.card.server, gpu_identifier=f"now-{i}", memory_gb=24)
                               for i in range(3)]
        intakes = []
        for card in cards:
            payload = self.payload(start_mode="now", device_id=card.pk)
            del payload["start_at"]
            intakes.append(self.intake(payload, orphan=True))
        free_card = Device.objects.create(server=self.card.server, gpu_identifier="timed-free", memory_gb=24)
        timed = self.intake(self.payload(device_id=free_card.pk), user=1, orphan=True)
        def hold():
            try:
                with transaction.atomic():
                    list(Device.objects.filter(pk__in=[card.pk for card in cards]).order_by("pk").select_for_update())
                    locked.set()
                    self.assertTrue(release.wait(6))
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=1) as pool:
            holder = pool.submit(hold)
            self.assertTrue(locked.wait(3))
            try:
                adopted = recovery.scan_recovery()
                self.assertEqual(len(adopted), 5)
                end = monotonic() + 3
                while ScheduledApplication.objects.get(pk=timed.pk).status == "PROCESSING":
                    self.assertLess(monotonic(), end)
                    sleep(0.02)
                self.assertEqual(ScheduledApplication.objects.filter(pk__in=[item.pk for item in intakes],
                                                                    recovery_deadline__isnull=True).count(), 4)
                self.assertTrue(Reservation.objects.filter(device=free_card).exists())
            finally:
                release.set()
            holder.result(timeout=3)
            end = monotonic() + 4
            while recovery._now_worker_slots._value != 4 or recovery._worker_slots._value != 4:
                self.assertLess(monotonic(), end)
                sleep(0.02)

    def test_migration_0013_processing_request_recovers_same_original_once(self):
        from django.db.migrations.executor import MigrationExecutor
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes("devices")
        old_target = [("devices", "0013_pendingadminreminder")]
        payload = self.payload()
        start = self.received + timedelta(hours=1)
        try:
            executor.migrate(old_target)
            historical = executor.loader.project_state(old_target).apps.get_model("devices", "ScheduledApplication")
            historical.objects.create(account_id=self.users[0].pk, device_id=self.card.pk,
                request_id=payload["request_id"], sequence=7, original_payload=payload,
                received_at=self.received, start_at=start, end_at=start + timedelta(minutes=30), status="PROCESSING")
            at_0014 = [("devices", "0014_application_recovery")]
            MigrationExecutor(connection).migrate(at_0014)
            upgraded = MigrationExecutor(connection).loader.project_state(at_0014).apps.get_model(
                "devices", "ScheduledApplication").objects.get(request_id=payload["request_id"])
            self.assertIsNone(upgraded.processing_owner)
            self.assertEqual(upgraded.processing_generation, 0)
        finally:
            MigrationExecutor(connection).migrate(latest)
        recovery.scan_recovery(wait=True)
        saved = ScheduledApplication.objects.get(request_id=payload["request_id"])
        expected = recovery.application_data(saved)
        self.assertEqual((saved.sequence, saved.original_payload, saved.start_at, saved.end_at),
                         (7, payload, start, start + timedelta(minutes=30)))
        self.assertEqual((saved.status, saved.processing_generation), ("CONFIRMED", 1))
        recovery.scan_recovery(wait=True)
        self.assertEqual(recovery.application_data(ScheduledApplication.objects.get(pk=saved.pk)), expected)
        self.assertEqual(Reservation.objects.count(), 1)

    def test_busy_overlap_queue_does_not_starve_other_gpu_recovery(self):
        busy = [self.intake(orphan=True) for _ in range(6)]
        free_card = Device.objects.create(server=self.card.server, gpu_identifier="free-frontier", memory_gb=24)
        free = self.intake(self.payload(device_id=free_card.pk), user=1, orphan=True)
        locked, release = Event(), Event()
        def hold_gpu():
            try:
                with transaction.atomic():
                    Device.objects.select_for_update().get(pk=self.card.pk)
                    locked.set()
                    self.assertTrue(release.wait(6))
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(recovery, "_worker_slots", BoundedSemaphore(2)):
            holder = pool.submit(hold_gpu)
            self.assertTrue(locked.wait(3))
            try:
                adopted = recovery.scan_recovery()
                self.assertEqual(adopted, [busy[0].pk, free.pk])
                self.assertEqual(ApplicationRecoveryFence.objects.count(), 7)
                end = monotonic() + 3
                while ScheduledApplication.objects.get(pk=free.pk).status == "PROCESSING":
                    self.assertLess(monotonic(), end)
                    sleep(0.02)
                self.assertTrue(Reservation.objects.filter(device=free_card).exists())
                self.assertFalse(Reservation.objects.filter(device=self.card).exists())
                self.assertEqual(ScheduledApplication.objects.filter(pk__in=[item.pk for item in busy],
                                                                    processing_generation=2).count(), 1)
            finally:
                release.set()
            holder.result(timeout=3)
            end = monotonic() + 3
            while recovery._worker_slots._value != 2:
                self.assertLess(monotonic(), end)
                sleep(0.02)
            recovery.scan_recovery(wait=True)
            self.assertFalse(ScheduledApplication.objects.filter(status="PROCESSING").exists())

    def test_historical_contact_reads_current_visibility(self):
        use = DeviceUse.objects.create(device=self.card, user=self.users[1], start_at=self.received - timedelta(hours=1),
                                       end_at=self.received + timedelta(hours=1))
        contact = GroupContact.objects.create(user=self.users[1], value="private-now", visible_to_group=True)
        payload = self.payload(start_mode="now")
        del payload["start_at"]
        client, headers = self.session()
        first = self.post(client, headers, "/api/applications/", payload).json()
        self.assertEqual(first["contact"]["value"], "private-now")
        contact.visible_to_group = False
        contact.save()
        current = self.post(client, headers, "/api/applications/", payload).json()
        self.assertIsNone(current["contact"]["value"])


@override_settings(APPLICATION_RECOVERY_AUTOSTART=False, STATIC_URL="/assets/")
class ApplicationRecoveryConcurrencyTests(LiveServerTestCase):
    """Each participant uses its own real HTTP connection and PostgreSQL session."""
    setUp = ApplicationRecoveryTests.setUp
    payload = ApplicationRecoveryTests.payload
    session = ApplicationRecoveryTests.session

    def http(self, method, path, session, data=None, *, base_url=None):
        client, headers = session
        headers = dict(headers)
        headers["Cookie"] = "; ".join(f"{item.key}={item.value}" for item in client.cookies.values())
        if data is not None:
            headers["Content-Type"] = "application/json"
        target = urlsplit(base_url or self.live_server_url)
        http = HTTPConnection(target.hostname, target.port, timeout=20)
        try:
            http.request(method, path, None if data is None else json.dumps(data), headers)
            with http.getresponse() as response:
                return response.status, json.load(response)
        finally:
            http.close()

    def snapshot(self):
        return {model.__name__: list(model.objects.order_by("pk").values()) for model in (
            ScheduledApplication, ApplicationRecoveryFence, Reservation, DeviceUse,
            ClaimHold, DeviceWait, DeviceUseReleaseMatch,
        )}

    def evidence(self, data):
        destination = os.environ.get("STORY210_CONCURRENCY_EVIDENCE_DIR")
        if destination:
            path = Path(destination)
            path.mkdir(parents=True, exist_ok=True)
            (path / f"{self._testMethodName}.json").write_text(
                json.dumps(data, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
        print("STORY210_HTTP_CONCURRENCY " + json.dumps({
            "case": self._testMethodName, "database": connection.settings_dict["NAME"],
            **{key: value for key, value in data.items() if key in {"mode", "request_id", "waiters", "responses"}},
        }, ensure_ascii=False, default=str), flush=True)

    def concurrent_recovery(self, mode):
        payload = self.payload(start_mode=mode)
        if mode == "now":
            del payload["start_at"]
        owner = self.session()
        # Preserve nonempty auxiliary tables, without introducing a blocker for
        # the application under test or priority on its GPU.
        auxiliary = Device.objects.create(server=self.card.server, gpu_identifier="auxiliary", memory_gb=24)
        ClaimHold.objects.create(device=auxiliary, user=self.users[1],
                                 start_at=self.received, end_at=self.received + timedelta(hours=1),
                                 visible_at=self.received - timedelta(minutes=1),
                                 expires_at=self.received + timedelta(minutes=10))
        DeviceWait.objects.create(device=auxiliary, user=self.users[1], registered_at=self.received,
                                  sequence=1, duration_minutes=10)
        released = DeviceUse.objects.create(device=auxiliary, user=self.users[1],
                                           start_at=self.received - timedelta(hours=1),
                                           end_at=self.received - timedelta(minutes=30),
                                           released_at=self.received - timedelta(minutes=20))
        DeviceUseReleaseMatch.objects.create(usage=released, created_at=released.released_at,
                                             ready_at=released.released_at)
        before = self.snapshot()
        reached, release = Event(), Event()
        original_settle = reservations.settle
        path = f"/api/applications/{payload['request_id']}/"

        def pause_original(intake, minimum):
            self.assertFalse(connection.in_atomic_block)
            reached.set()
            self.assertTrue(release.wait(15), "Original recheck was not released")
            return original_settle(intake, minimum)

        operations = [("GET", path), ("GET", path),
                      *[("POST", path + "retry/")] * 4,
                      ("POST", "/api/applications/"), ("POST", "/api/applications/")]
        def batch(pool):
            ready = Barrier(len(operations) + 1, timeout=8)
            def participant(index, method, url):
                ready.wait()
                status, body = self.http(method, url, owner, payload if method == "POST" else None)
                return {"participant": index, "method": method, "path": url, "status": status, "body": body}
            futures = [pool.submit(participant, index, *operation) for index, operation in enumerate(operations)]
            ready.wait()
            return [future.result(timeout=10) for future in futures]

        with ThreadPoolExecutor(max_workers=10) as pool, patch.object(reservations, "settle", side_effect=pause_original):
            original = pool.submit(self.http, "POST", "/api/applications/", owner, payload)
            try:
                self.assertTrue(reached.wait(5))
                intake = ScheduledApplication.objects.get(request_id=payload["request_id"])
                self.assertEqual((intake.sequence, intake.status), (1, "PROCESSING"))
                pending = batch(pool)
                self.assertFalse(original.done())
                self.assertEqual(ScheduledApplication.objects.count(), 1)
                for item in pending:
                    body = item["body"]
                    self.assertEqual(body["request_id"], payload["request_id"])
                    self.assertEqual(body["sequence"], 1)
                    self.assertEqual(body["start_at"], intake.start_at.isoformat())
                    self.assertEqual(body["end_at"], intake.end_at.isoformat())
                    if item["method"] == "GET":
                        self.assertEqual((item["status"], body["status"], body["result"]), (200, "PROCESSING", None))
                    else:
                        self.assertEqual((item["status"], body["code"]), (202, "APPLICATION_PENDING"))
                during = self.snapshot()
                self.assertFalse(Reservation.objects.filter(device=self.card).exists())
                self.assertFalse(DeviceUse.objects.filter(device=self.card).exists())
            finally:
                release.set()
            status, receipt = original.result(timeout=10)
            self.assertEqual(status, 200)
            terminal = batch(pool)
        after = self.snapshot()
        for item in terminal:
            self.assertEqual(item["status"], 200)
            if item["method"] == "GET":
                self.assertEqual(item["body"]["status"], "CONFIRMED")
                self.assertEqual(item["body"]["result"], receipt)
            else:
                self.assertEqual(item["body"], receipt)
        self.assertEqual(ScheduledApplication.objects.count(), 1)
        self.assertEqual(Reservation.objects.filter(device=self.card).count(), 1 if mode == "scheduled" else 0)
        self.assertEqual(DeviceUse.objects.filter(device=self.card).count(), 1 if mode == "now" else 0)
        for model in (ClaimHold, DeviceWait, DeviceUseReleaseMatch):
            self.assertEqual(before[model.__name__], during[model.__name__])
            self.assertEqual(before[model.__name__], after[model.__name__])
        self.evidence({"mode": mode, "request_id": payload["request_id"], "payload": payload,
                       "pending_responses": pending, "terminal_responses": terminal, "receipt": receipt,
                       "before": before, "during": during, "after": after})

    def test_parallel_scheduled_queries_and_retries_before_and_after_confirmation(self):
        self.concurrent_recovery("scheduled")

    def test_parallel_now_queries_and_retries_before_and_after_confirmation(self):
        self.concurrent_recovery("now")

    @contextmanager
    def independent_backend(self):
        # A genuinely separate process supplies an independent local intake
        # queue, so two identical first submissions reach the DB identity race.
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            port = reserved.getsockname()[1]
        destination = Path(os.environ.get("STORY210_CONCURRENCY_EVIDENCE_DIR", os.environ["TEMP"]))
        destination.mkdir(parents=True, exist_ok=True)
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ, POSTGRES_DB=connection.settings_dict["NAME"], DJANGO_SECRET_KEY=settings.SECRET_KEY,
                   APPLICATION_RECOVERY_AUTOSTART="0")
        with (destination / "independent-http-backend.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen([sys.executable, "-u", str(root / "manage.py"), "runserver",
                                        f"127.0.0.1:{port}", "--noreload"], cwd=root, env=env,
                                       stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                endpoint = f"http://127.0.0.1:{port}"
                end = monotonic() + 12
                while monotonic() < end:
                    probe = HTTPConnection("127.0.0.1", port, timeout=1)
                    try:
                        probe.request("GET", "/api/auth/csrf/")
                        if probe.getresponse().status == 200:
                            break
                    except OSError:
                        sleep(0.05)
                    finally:
                        probe.close()
                else:
                    self.fail("Independent HTTP backend did not start")
                yield endpoint
            finally:
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
                process.wait(timeout=8)

    def test_simultaneous_identical_first_posts_across_independent_backends(self):
        payload = self.payload()
        owner = self.session()
        waiters = []
        with self.independent_backend() as other, ThreadPoolExecutor(max_workers=2) as pool:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s::integer, %s::integer)",
                               [211, 0])
                first = pool.submit(self.http, "POST", "/api/applications/", owner, payload)
                second = pool.submit(self.http, "POST", "/api/applications/", owner, payload, base_url=other)
                end = monotonic() + 8
                while monotonic() < end:
                    cursor.execute("SELECT pid FROM pg_locks WHERE locktype='advisory' AND NOT granted "
                                   "AND classid=211::oid AND objid=%s::oid AND objsubid=2 ORDER BY pid",
                                   [0])
                    waiters = [row[0] for row in cursor.fetchall()]
                    if len(waiters) == 2:
                        break
                    sleep(0.02)
                self.assertEqual(len(waiters), 2, "Both real backends must reach DB intake before either commits")
                self.assertFalse(ScheduledApplication.objects.exists())
                initial = self.snapshot()
            responses = [first.result(timeout=12), second.result(timeout=12)]
            self.assertTrue(all(status in (200, 202) for status, _ in responses))
            intake = ScheduledApplication.objects.get(request_id=payload["request_id"])
            self.assertEqual((intake.sequence, intake.status), (1, "CONFIRMED"))
            for status, body in responses:
                self.assertEqual(body["sequence"], 1)
                if status == 200:
                    self.assertEqual(body, intake.result)
                else:
                    self.assertEqual(body["code"], "APPLICATION_PENDING")
            self.assertEqual(self.http("POST", "/api/applications/", owner, payload, base_url=other),
                             (200, intake.result))
        self.assertEqual(ScheduledApplication.objects.count(), 1)
        self.assertEqual(Reservation.objects.count(), 1)
        self.assertFalse(DeviceUse.objects.exists())
        self.assertFalse(ClaimHold.objects.exists())
        self.assertFalse(DeviceWait.objects.exists())
        self.assertFalse(DeviceUseReleaseMatch.objects.exists())
        self.evidence({"request_id": payload["request_id"], "payload": payload, "waiters": waiters,
                       "responses": responses, "initial": initial, "after": self.snapshot()})

    def test_two_independent_scanner_processes_recover_one_orphan_once(self):
        payload = self.payload()
        data = normalize_application(payload, account_id=self.users[0].pk, received_at=self.received)
        intake = reservations.record_intake(data, payload)
        intake._lease.close()
        destination = Path(os.environ.get("STORY210_CONCURRENCY_EVIDENCE_DIR", os.environ["TEMP"]))
        destination.mkdir(parents=True, exist_ok=True)
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ, POSTGRES_DB=connection.settings_dict["NAME"], DJANGO_SECRET_KEY=settings.SECRET_KEY,
                   APPLICATION_RECOVERY_AUTOSTART="0")
        processes, logs = [], []
        try:
            with transaction.atomic():
                Device.objects.select_for_update().get(pk=self.card.pk)
                for index in range(2):
                    log = (destination / f"scanner-process-{index}.log").open("w", encoding="utf-8")
                    logs.append(log)
                    processes.append(subprocess.Popen([sys.executable, "-u", str(root / "manage.py"),
                        "scan_applications", "--once"], cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW))
                end = monotonic() + 12
                while monotonic() < end:
                    current = ScheduledApplication.objects.get(pk=intake.pk)
                    if current.processing_generation == 2 and any(process.poll() == 0 for process in processes):
                        break
                    sleep(0.03)
                else:
                    self.fail("Both independent scanners did not race while the winning worker was blocked")
                self.assertEqual(current.status, "PROCESSING")
                self.assertEqual(current.sequence, 1)
                self.assertEqual(ApplicationRecoveryFence.objects.count(), 1)
                clock = (current.recovery_started_at, current.recovery_deadline)
                during = self.snapshot()
            for process in processes:
                self.assertEqual(process.wait(timeout=8), 0)
            current.refresh_from_db()
            self.assertEqual((current.status, current.processing_generation), ("CONFIRMED", 2))
            self.assertEqual((current.recovery_started_at, current.recovery_deadline), clock)
            owner = self.session()
            query = self.http("GET", f"/api/applications/{intake.request_id}/", owner)
            retry = self.http("POST", f"/api/applications/{intake.request_id}/retry/", owner, payload)
            self.assertEqual(query[1]["result"], current.result)
            self.assertEqual(retry, (200, current.result))
            self.assertEqual(Reservation.objects.count(), 1)
            self.evidence({"request_id": payload["request_id"], "scanner_process_ids": [p.pid for p in processes],
                           "during": during, "after": self.snapshot(), "query": query, "retry": retry})
        finally:
            for process in processes:
                if process.poll() is None:
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
                    process.wait(timeout=8)
            for log in logs:
                log.close()
