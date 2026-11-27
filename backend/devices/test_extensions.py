"""Story 2.8: real PostgreSQL requests, persisted receipts and controlled row-lock races."""
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from queue import Queue
from threading import Barrier
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import Group
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.exceptions import IrreversibleError
from django.test import Client, TransactionTestCase

from . import test_uses, uses
from .models import ClaimHold, Device, DeviceIssue, DeviceUse, DeviceUseExtension, DeviceWait, Reservation

at = test_uses.at


class ExtensionTests(TransactionTestCase):
    setUp = test_uses.DeviceUseTests.setUp
    device = test_uses.DeviceUseTests.device
    session = test_uses.DeviceUseTests.session
    record = test_uses.DeviceUseTests.record
    estimate = test_uses.DeviceUseTests.estimate
    release = test_uses.DeviceUseTests.release
    use_list = test_uses.DeviceUseTests.use_list

    def extend(self, usage, duration=30, *, request_id=None, expected_end=None, client=None, headers=None):
        return (client or self.client).post(
            f"/api/uses/{usage.pk}/extend/", {
                "request_id": request_id or str(uuid4()), "expected_end_at": (expected_end or usage.end_at).isoformat(),
                "duration_minutes": duration,
            }, content_type="application/json", headers=self.headers if headers is None else headers,
        )

    def assert_old(self, usage, before):
        self.assertEqual(DeviceUse.objects.values().get(pk=usage.pk), before)

    def test_success_preserves_estimate_reservation_and_release_facts(self):
        """AC-01,02,03: 14–16 + 30 → 16:30 / 150; later estimate/release remain valid."""
        reservation = Reservation.objects.create(device=self.card, user=self.owner, start_at=at(14), end_at=at(16),
                                                 status="STARTED", started_at=at(14))
        usage = self.record(start_at=at(14), reservation=reservation, estimated_end_at=at(16, 20),
                            estimate_updated_at=at(15))
        self.clock = at(15, 45)
        reply = self.extend(usage)
        self.assertEqual(reply.status_code, 200, reply.content)
        result = reply.json()
        self.assertEqual((result["code"], result["approved_minutes"], result["confirmed_duration_minutes"]),
                         ("USE_EXTENDED", 30, 150))
        row = result["usage"]
        self.assertEqual((row["end_at"], row["estimated_end_at"], row["estimate_updated_at"]),
                         (at(16, 30).isoformat(), at(16, 20).isoformat(), at(15).isoformat()))
        self.assertEqual((row["initial_confirmed_duration_minutes"], row["approved_extension_minutes"],
                          row["remaining_extension_minutes"]), (120, 30, 330))
        reservation.refresh_from_db()
        self.assertEqual(reservation.end_at, at(16))
        self.assertEqual(self.estimate(usage, at(16, 35).isoformat()).status_code, 200)
        self.assertEqual(self.release(usage).status_code, 200)
        self.assertIsNotNone(DeviceUse.objects.get(pk=usage.pk).released_at)

    def test_original_reservation_duration_and_cumulative_limit(self):
        """AC-04,05: punctual and late registration both consume the original 420 minutes."""
        for late in (0, 10):
            card = self.device(f"quota-{late}")
            reservation = Reservation.objects.create(device=card, user=self.owner, start_at=at(9), end_at=at(16),
                                                     status="STARTED", started_at=at(9, late))
            usage = self.record(device=card, reservation=reservation, start_at=at(9, late))
            before = DeviceUse.objects.values().get(pk=usage.pk)
            rejected = self.extend(usage, 120)
            self.assertEqual(rejected.status_code, 409, rejected.content)
            self.assertEqual(rejected.json()["message"], "按时长限制最多还可申请 60 分钟")
            self.assert_old(usage, before)
            success = self.extend(usage, 60)
            self.assertEqual(success.status_code, 200, success.content)
            self.assertEqual(success.json()["confirmed_duration_minutes"], 480)
            usage.refresh_from_db()
            self.assertEqual(self.extend(usage, 1).json()["remaining_extension_minutes"], 0)
            self.assertEqual(usage.initial_confirmed_end_at, at(16))
            usage.released_at = self.clock
            usage.save(update_fields=["released_at"])

    def test_strict_intake_endpoint_skips_business_recheck(self):
        """AC-06,12: receipt at 15:59:59 remains valid after lock delay; exactly 16:00 does not recheck."""
        usage = self.record(start_at=at(14))
        self.clock = at(16, 1)
        payload = {"request_id": str(uuid4()), "expected_end_at": at(16).isoformat(), "duration_minutes": 30}
        status, result = uses.extend_use(usage.pk, account_id=self.owner.pk, payload=payload,
                                        received_at=at(16) - timedelta(seconds=1))
        self.assertEqual((status, result["usage"]["end_at"]), (200, at(16, 30).isoformat()))
        with patch("devices.uses.extension_conflicts", side_effect=AssertionError("late request rechecked")):
            late = self.record(device=self.device("late"))
            self.clock = at(16)
            reply = self.extend(late)
        self.assertEqual(reply.json()["reason_code"], "EXTENSION_DEADLINE_PASSED")

    def test_conflicts_report_only_new_interval_and_actual_sources(self):
        """AC-07,13,11,14: same GPU, owner cross GPU and effective maintenance all intersect 16:15–16:30."""
        usage = self.record(start_at=at(14))
        card = self.device("cross")
        reservation = Reservation.objects.create(device=self.card, user=self.other, start_at=at(16, 15), end_at=at(17))
        own = Reservation.objects.create(device=card, user=self.owner, start_at=at(16, 15), end_at=at(17))
        maintenance = DeviceIssue.objects.create(device=self.card, start_at=at(16, 15), end_at=at(17))
        before = DeviceUse.objects.values().get(pk=usage.pk)
        reply = self.extend(usage)
        self.assertEqual(reply.status_code, 409, reply.content)
        conflicts = reply.json()["conflicts"]
        self.assertEqual({item["code"] for item in conflicts},
                         {"RESERVATION_OVERLAP", "OWN_RESERVATION_OVERLAP", "MAINTENANCE"})
        self.assertEqual({(item["overlap"]["start_at"], item["overlap"]["end_at"]) for item in conflicts},
                         {(at(16, 15).isoformat(), at(16, 30).isoformat())})
        self.assertEqual({(item["source"]["type"], item["source"]["id"]) for item in conflicts},
                         {("reservation", reservation.pk), ("reservation", own.pk), ("deviceissue", maintenance.pk)})
        self.assert_old(usage, before)
        self.assertEqual(self.extend(usage, 15).status_code, 200)

    def test_waiting_fault_and_affected_only(self):
        """AC-08,09,10: only WAITING peers prohibit; affected arrangements alone do not."""
        usage = self.record()
        waiter = DeviceWait.objects.create(device=self.card, user=self.other)
        self.assertEqual(self.extend(usage).json()["message"], "已有组员等待此 GPU，暂不能续用")
        waiter.status = "AFFECTED"
        waiter.save()
        Reservation.objects.create(device=self.card, user=self.other, start_at=at(16, 15), end_at=at(17), status="CLOSED")
        fault = DeviceIssue.objects.create(device=self.card, start_at=at(15), kind="FAULT")
        self.assertEqual(self.extend(usage).json()["message"], "设备故障")
        fault.status = "INACTIVE"
        fault.save()
        self.assertEqual(self.extend(usage).status_code, 200)

    def test_individual_sources_and_touching_boundaries(self):
        for index, code in enumerate(("RESERVATION_OVERLAP", "OWN_RESERVATION_OVERLAP", "MAINTENANCE",
                                      "USE_OVERLAP", "OWN_USE_OVERLAP", "HOLD_OVERLAP")):
            with self.subTest(source=code):
                card = self.device(f"isolated-{index}")
                other_card = self.device(f"other-{index}")
                usage = self.record(device=card)
                device = other_card if code.startswith("OWN_") else card
                user = self.owner if code.startswith("OWN_") else self.other
                if code.endswith("RESERVATION_OVERLAP"):
                    source = Reservation.objects.create(device=device, user=user, start_at=at(16, 15), end_at=at(17))
                elif code == "MAINTENANCE":
                    source = DeviceIssue.objects.create(device=card, start_at=at(16, 15), end_at=at(17))
                elif code.endswith("USE_OVERLAP"):
                    source = self.record(device=device, user=user, start_at=at(15), end_at=at(16, 20))
                else:
                    source = ClaimHold.objects.create(device=card, user=user, start_at=at(15), end_at=at(16, 20),
                                                      visible_at=at(15), expires_at=at(15, 20))
                before = DeviceUse.objects.values().get(pk=usage.pk)
                rejected = self.extend(usage)
                self.assertEqual(rejected.status_code, 409, rejected.content)
                conflict, = rejected.json()["conflicts"]
                self.assertEqual((conflict["code"], conflict["source"]["id"]), (code, source.pk))
                if code.endswith("USE_OVERLAP") or code == "HOLD_OVERLAP":
                    expected_start, expected_end = at(16), at(16, 20)
                else:
                    expected_start, expected_end = at(16, 15), at(16, 30)
                self.assertEqual(conflict["overlap"], {
                    "start_at": expected_start.isoformat(), "end_at": expected_end.isoformat(),
                })
                self.assert_old(usage, before)
                if code.endswith("USE_OVERLAP") or code == "HOLD_OVERLAP":
                    source.end_at = at(16)
                    source.save(update_fields=["end_at"])
                else:
                    source.start_at = at(16, 30)
                    source.save(update_fields=["start_at"])
                self.assertEqual(self.extend(usage).status_code, 200)
                DeviceUse.objects.all().update(released_at=self.clock)

    def test_durable_success_and_rejection_replay_and_changed_parameters(self):
        usage = self.record()
        request_id = str(uuid4())
        original = self.extend(usage, request_id=request_id)
        self.clock = at(17)
        self.assertEqual(self.extend(usage, request_id=request_id).json(), original.json())
        self.assertEqual(self.extend(usage, 31, request_id=request_id).json()["code"], "REQUEST_ID_ALREADY_USED")
        another = self.record(device=self.device("uuid-other-use"))
        snapshots = list(DeviceUse.objects.order_by("pk").values())
        receipt = DeviceUseExtension.objects.values().get(request_id=request_id)
        for changed_usage, changed_end in ((another, at(16)), (usage, at(16, 1))):
            conflict = self.extend(changed_usage, request_id=request_id, expected_end=changed_end)
            self.assertEqual((conflict.status_code, conflict.json()["code"]), (409, "REQUEST_ID_ALREADY_USED"))
            self.assertEqual(list(DeviceUse.objects.order_by("pk").values()), snapshots)
            self.assertEqual(DeviceUseExtension.objects.values().get(request_id=request_id), receipt)
        another.released_at = self.clock
        another.save(update_fields=["released_at"])
        self.assertEqual(DeviceUseExtension.objects.count(), 1)
        self.clock = at(15, 45)
        stale_id = str(uuid4())
        rejected = self.extend(usage, request_id=stale_id)
        self.assertEqual(rejected.json()["reason_code"], "STALE_USE_END")
        usage.refresh_from_db()
        self.assertEqual(self.extend(usage, request_id=stale_id, expected_end=at(16)).json(), rejected.json())
        self.assertEqual(self.extend(usage).status_code, 200)

    def test_permissions_input_and_release_state(self):
        usage = self.record()
        before = DeviceUse.objects.values().get(pk=usage.pk)
        other, other_headers = self.session(self.other)
        admin, admin_headers = self.session(self.admin)
        for _ in range(3):
            self.assertEqual(self.extend(usage, client=other, headers=other_headers).status_code, 404)
            self.assertEqual(self.extend(usage, client=admin, headers=admin_headers).status_code, 403)
            self.assertEqual(self.extend(usage, client=Client(enforce_csrf_checks=True), headers={}).status_code, 403)
            self.assertEqual(self.extend(usage, headers=self.headers | {"X-Application-Account": str(self.other.pk)}).json()["code"],
                             "SESSION_CHANGED")
            self.assertEqual(self.extend(usage, headers={}).json()["code"], "CSRF_FAILED")
        for duration in (0, -1, True, 1.5, "1.2", "", None):
            self.assertEqual(self.extend(usage, duration).status_code, 400)
        self.assert_old(usage, before)
        self.assertFalse(DeviceUseExtension.objects.exists())
        self.release(usage)
        self.assertEqual(self.extend(usage).json()["reason_code"], "USE_NOT_ACTIVE")

    def test_receipt_failure_rolls_back_end_and_baseline(self):
        usage = self.record()
        before = DeviceUse.objects.values().get(pk=usage.pk)
        payload = {"request_id": str(uuid4()), "expected_end_at": usage.end_at.isoformat(), "duration_minutes": 30}
        with patch("devices.uses.DeviceUseExtension.objects.create", side_effect=RuntimeError("receipt unavailable")):
            with self.assertRaises(RuntimeError):
                uses.extend_use(usage.pk, account_id=self.owner.pk, payload=payload, received_at=self.clock)
        self.assert_old(usage, before)
        self.assertFalse(DeviceUseExtension.objects.exists())

    def test_legacy_partial_minutes_keep_exact_quota(self):
        usage = self.record(start_at=at(15, 9) + timedelta(seconds=40), end_at=at(15, 10) + timedelta(seconds=10))
        before = DeviceUse.objects.values().get(pk=usage.pk)
        current = self.use_list()[0]
        self.assertEqual((current["initial_confirmed_duration_minutes"], current["remaining_extension_minutes"]), (0.5, 479))
        self.assertEqual(self.extend(usage, 480).json()["remaining_extension_minutes"], 479)
        self.assert_old(usage, before)
        approved = self.extend(usage, 479)
        self.assertEqual(approved.status_code, 200, approved.content)
        self.assertEqual((approved.json()["confirmed_duration_minutes"],
                          approved.json()["usage"]["remaining_extension_minutes"]), (479.5, 0))

    def test_datetime_overflow_is_a_durable_rejection(self):
        latest = datetime.max.replace(tzinfo=UTC)
        self.clock = latest - timedelta(minutes=30)
        usage = self.record(start_at=latest - timedelta(hours=1), end_at=latest)
        before = DeviceUse.objects.values().get(pk=usage.pk)
        request_id = str(uuid4())
        response = self.extend(usage, 1, request_id=request_id)
        self.assertEqual((response.status_code, response.json()["reason_code"]), (409, "END_OUT_OF_RANGE"))
        self.assert_old(usage, before)
        self.assertEqual(self.extend(usage, 1, request_id=request_id).json(), response.json())
        self.assertEqual(DeviceUseExtension.objects.count(), 1)

    def test_duration_integer_and_string_use_identical_numeric_bounds(self):
        usage = self.record()
        for duration in (9223372036854775807, "9223372036854775807", "000000000000000000000000000000000001"):
            response = self.extend(usage, duration)
            self.assertNotEqual(response.status_code, 400, response.content)
        for duration in (9223372036854775808, "9223372036854775808"):
            self.assertEqual(self.extend(usage, duration).status_code, 400)

    def test_extension_competes_with_real_reservation_entrypoint(self):
        for cross_card in (False, True):
            with self.subTest(cross_card=cross_card):
                card = self.device(f"compete-{cross_card}")
                target = self.device("compete-cross-target") if cross_card else card
                usage = self.record(device=card)
                applicant = self.owner if cross_card else self.other
                client, headers = self.session(applicant)
                barrier = Barrier(2)
                def submit_extension():
                    try:
                        barrier.wait(timeout=5)
                        return self.extend(usage)
                    finally:
                        connection.close()
                def submit_reservation():
                    try:
                        barrier.wait(timeout=5)
                        return client.post("/api/applications/", {
                            "request_id": str(uuid4()), "device_id": target.pk, "min_memory_gb": "16",
                            "start_mode": "scheduled", "start_at": at(16, 15).isoformat(), "duration_minutes": "30",
                        }, content_type="application/json", headers=headers)
                    finally:
                        connection.close()
                with ThreadPoolExecutor(max_workers=2) as pool:
                    extension, reservation = pool.submit(submit_extension), pool.submit(submit_reservation)
                    replies = [extension.result(timeout=10), reservation.result(timeout=10)]
                self.assertEqual(sorted(reply.status_code for reply in replies), [200, 409])
                usage.refresh_from_db()
                self.assertEqual(usage.end_at, at(16, 30) if replies[0].status_code == 200 else at(16))
                self.assertEqual(Reservation.objects.filter(device=target).count(), int(replies[1].status_code == 200))
                DeviceUse.objects.all().update(released_at=self.clock)

    def test_concurrent_same_request_and_competing_new_requests(self):
        usage = self.record()
        original_lock = uses.lock_devices
        def race(request_ids):
            barrier = Barrier(3)
            def coordinate(ids):
                barrier.wait(timeout=5)
                return original_lock(ids)
            def submit(request_id):
                try:
                    return self.extend(usage, request_id=request_id)
                finally:
                    connection.close()
            with patch("devices.uses.lock_devices", side_effect=coordinate), ThreadPoolExecutor(max_workers=2) as pool:
                first, second = [pool.submit(submit, request_id) for request_id in request_ids]
                barrier.wait(timeout=5)
                return first.result(timeout=8), second.result(timeout=8)
        request_id = str(uuid4())
        first, second = race([request_id, request_id])
        self.assertEqual(first.json(), second.json())
        self.assertEqual(DeviceUseExtension.objects.count(), 1)
        usage.refresh_from_db()
        first, second = race([str(uuid4()), str(uuid4())])
        self.assertEqual(sorted([first.status_code, second.status_code]), [200, 409])
        usage.refresh_from_db()
        self.assertEqual(usage.end_at, at(17))

    def lock_change(self, change):
        usage = self.record()
        original_lock = uses.lock_devices
        waiting = Queue()
        def signal(ids):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                waiting.put(cursor.fetchone()[0])
            return original_lock(ids)
        def submit():
            try:
                return self.extend(usage)
            finally:
                connection.close()
        with patch("devices.uses.lock_devices", side_effect=signal), ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Device.objects.select_for_update(no_key=True).get(pk=self.card.pk)
                result = pool.submit(submit)
                pid = waiting.get(timeout=5)
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    holder = cursor.fetchone()[0]
                    deadline = monotonic() + 5
                    while monotonic() < deadline:
                        cursor.execute("SELECT pg_blocking_pids(%s)", [pid])
                        if holder in cursor.fetchone()[0]:
                            break
                        sleep(0.01)
                    else:
                        self.fail("extension did not wait on the GPU lock")
                change(usage)
            reply = result.result(timeout=8)
        return usage, reply

    def test_fault_added_while_waiting_is_rechecked(self):
        usage, reply = self.lock_change(lambda _: DeviceIssue.objects.create(device=self.card, start_at=at(15), kind="FAULT"))
        self.assertEqual(reply.json()["reason_code"], "FAULT")
        usage.refresh_from_db()
        self.assertEqual(usage.end_at, at(16))

    def test_timely_http_intake_keeps_receipt_time_while_gpu_lock_delays_confirmation(self):
        self.clock = at(16) - timedelta(seconds=1)
        usage, reply = self.lock_change(lambda _: setattr(self, "clock", at(16, 1)))
        self.assertEqual(reply.status_code, 200, reply.content)
        result = reply.json()
        self.assertEqual(result["received_at"], (at(16) - timedelta(seconds=1)).isoformat())
        self.assertEqual(result["decided_at"], at(16, 1).isoformat())
        self.assertEqual(result["usage"]["end_at"], at(16, 30).isoformat())
        usage.refresh_from_db()
        self.assertEqual(usage.end_at, at(16, 30))

    def test_release_wins_while_extension_waits(self):
        def release(usage):
            self.assertEqual(uses.release_use(usage.pk, account_id=self.owner.pk)["code"], "USE_RELEASED")
        usage, reply = self.lock_change(release)
        self.assertEqual(reply.json()["reason_code"], "USE_NOT_ACTIVE")
        usage.refresh_from_db()
        self.assertEqual(usage.end_at, at(16))

    def test_membership_revoked_after_intake(self):
        _, reply = self.lock_change(lambda _: self.owner.groups.remove(Group.objects.get(name="member")))
        self.assertEqual((reply.status_code, reply.json()["code"]), (403, "FORBIDDEN"))
        self.assertFalse(DeviceUseExtension.objects.exists())

    def test_new_waiter_and_new_end_are_rechecked_after_lock_wait(self):
        usage, reply = self.lock_change(lambda _: DeviceWait.objects.create(device=self.card, user=self.other))
        self.assertEqual(reply.json()["reason_code"], "WAITING_PRIORITY")
        DeviceWait.objects.all().delete()
        DeviceUseExtension.objects.all().delete()
        DeviceUse.objects.all().delete()
        def change_end(usage):
            usage.initial_confirmed_end_at = usage.end_at
            usage.end_at += timedelta(minutes=15)
            usage.save(update_fields=["initial_confirmed_end_at", "end_at"])
        usage, reply = self.lock_change(change_end)
        self.assertEqual(reply.json()["reason_code"], "STALE_USE_END")
        usage.refresh_from_db()
        self.assertEqual(usage.end_at, at(16, 15))

    def test_existing_records_migrate_with_no_fabricated_extensions(self):
        usage = self.record(start_at=at(14))
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes("devices")
        try:
            executor.migrate([("devices", "0010_device_use_release_match")])
        finally:
            MigrationExecutor(connection).migrate(latest)

        usage.refresh_from_db()
        self.assertIsNone(usage.initial_confirmed_end_at)
        self.assertEqual(self.use_list()[0]["approved_extension_minutes"], 0)
        self.assertEqual(self.extend(usage).status_code, 200)
        usage.refresh_from_db()
        self.assertEqual(usage.initial_confirmed_end_at, at(16))
        try:
            with self.assertRaisesMessage(IrreversibleError, "已有续用回执"):
                MigrationExecutor(connection).migrate([("devices", "0010_device_use_release_match")])
        finally:
            MigrationExecutor(connection).migrate(latest)

    def test_downgrade_preserves_affected_wait_without_extension_receipts(self):
        waiting = DeviceWait.objects.create(device=self.card, user=self.other, status="AFFECTED")
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes("devices")
        try:
            with self.assertRaisesMessage(IrreversibleError, "已有受影响等待"):
                executor.migrate([("devices", "0010_device_use_release_match")])
        finally:
            MigrationExecutor(connection).migrate(latest)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, "AFFECTED")
