from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event, get_ident
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import OperationalError, close_old_connections, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TransactionTestCase

from . import cancellations, starts
from .models import ClaimHold, Device, DeviceIssue, DeviceUse, Reservation, ReservationStartRequest, Server


def at(hour, minute=0, second=0):
    return datetime(2026, 12, 31, hour, minute, second, tzinfo=UTC)


class ReservationStartTests(TransactionTestCase):
    def setUp(self):
        self.member_group = Group.objects.create(name="member")
        self.owner = self.member("owner")
        self.previous = self.member("previous")
        self.server = Server.objects.create(name="登记测试")
        self.clock = at(14, 10)
        publish_ingress = starts.lock_ingress
        self.enterContext(patch.object(starts, "lock_ingress", side_effect=lambda pk: publish_ingress(pk, received_at=self.clock)))
        for target in ("devices.starts.now", "devices.views.now", "devices.cancellations.now"):
            clock = patch(target, side_effect=lambda: self.clock)
            clock.start()
            self.addCleanup(clock.stop)
        self.client, self.headers = self.session(self.owner)

    def member(self, username):
        user = get_user_model().objects.create_user(username, password="postgres-test-password")
        user.groups.add(self.member_group)
        return user

    def session(self, user):
        client = Client(enforce_csrf_checks=True)
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        response = client.post("/api/auth/login/", {"username": user.username, "password": "postgres-test-password"},
                               content_type="application/json", headers={"X-CSRFToken": csrf})
        self.assertEqual(response.status_code, 200)
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        return client, {"X-CSRFToken": csrf, "X-Application-Account": str(user.pk)}

    def reservation(self, *, end=None, user=None):
        device = Device.objects.create(server=self.server, memory_gb=24, gpu_identifier=str(uuid4()))
        return Reservation.objects.create(
            device=device, user=user or self.owner, start_at=at(14), end_at=end or at(16),
        )

    def post(self, reservation, payload, *, suffix="start", client=None, headers=None):
        response = (client or self.client).post(
            f"/api/reservations/{reservation.pk}/{suffix}/", payload, content_type="application/json",
            headers=self.headers if headers is None else headers,
        )
        return response.status_code, response.json()

    def row(self, reservation):
        rows = self.client.get("/api/reservations/", headers=self.headers).json()["reservations"]
        return next(row for row in rows if row["id"] == reservation.pk)

    def obstruction(self, reservation, *, recovered, issue_end=None):
        DeviceIssue.objects.create(
            device=reservation.device, kind=DeviceIssue.Kind.FAULT, start_at=at(14, 8), end_at=issue_end,
        )
        return DeviceUse.objects.create(
            device=reservation.device, user=self.previous, start_at=at(13), end_at=at(14),
            released_at=at(14, 12), release_verified_at=recovered,
            release_pending_verification=recovered is None,
        )

    def payload(self, **fields):
        return {"request_id": str(uuid4()), "version": 1, **fields}

    def test_success_estimate_duplicate_and_old_migration(self):
        reservation = self.reservation()
        payload = self.payload(estimated_end_at=at(15, 50).isoformat())
        status, result = self.post(reservation, payload)
        self.assertEqual((status, result["code"]), (200, "RESERVATION_STARTED"))
        self.assertEqual(self.post(reservation, payload), (status, result))
        self.assertEqual(self.post(reservation, payload | {"estimated_end_at": None})[1]["reason_code"],
                         "REQUEST_ID_ALREADY_USED")
        reservation.refresh_from_db()
        request = ReservationStartRequest.objects.get(request_id=payload["request_id"])
        usage = DeviceUse.objects.get(reservation=reservation)
        self.assertEqual((reservation.status, reservation.version, reservation.started_at), ("STARTED", 2, self.clock))
        self.assertEqual((usage.start_at, usage.end_at, usage.estimated_end_at, usage.estimate_updated_at),
                         (self.clock, at(16), at(15, 50), self.clock))
        self.assertEqual((request.received_at, request.decided_at, request.result), (self.clock, self.clock, result))
        self.assertEqual(result["reservation"], self.row(reservation))
        self.assertEqual(result["usage"]["reservation_id"], reservation.pk)
        self.assertEqual(self.post(reservation, {"version": 1}, suffix="cancel")[1]["code"],
                         "RESERVATION_ALREADY_STARTED")
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes("devices")
        try:
            with self.assertRaisesMessage(IrreversibleError, "已有预约登记或交接恢复记录"):
                executor.migrate([("devices", "0007_reservation_cancellation")])
        finally:
            MigrationExecutor(connection).migrate(latest)

    def test_scan_deadline_and_post_expiry_obstruction(self):
        short = self.reservation(end=at(14, 10))
        expired, late_obstruction = self.reservation(), self.reservation()
        self.assertEqual(self.row(short)["registration_deadline"], at(14, 10).isoformat())
        self.clock = at(14, 15)
        starts.scan_start(expired.pk)
        for reservation in (expired, late_obstruction):
            DeviceIssue.objects.create(device=reservation.device, kind="FAULT", start_at=at(14, 16), end_at=at(14, 20))
        self.clock = at(14, 21)
        call_command("scan_reservation_starts", "--once")
        for reservation in (short, expired, late_obstruction):
            reservation.refresh_from_db()
            self.assertEqual(reservation.status, "EXPIRED")
        self.assertEqual(expired.start_decided_at, at(14, 15))
        self.assertIsNone(late_obstruction.recovery_at)

    def test_scan_recovers_at_the_last_cleared_obstruction_and_caps_deadline(self):
        for recovered, expected in ((at(14, 25), at(14, 40)), (at(15, 55), at(16))):
            with self.subTest(recovered=recovered):
                reservation = self.reservation()
                self.obstruction(reservation, issue_end=at(14, 20), recovered=recovered)
                self.clock = at(14, 21)
                starts.scan_start(reservation.pk)
                self.assertEqual([reason["code"] for reason in self.row(reservation)["start_blockers"]],
                                 ["RELEASE_PENDING_VERIFICATION"])
                self.clock = recovered + timedelta(seconds=10)
                call_command("scan_reservation_starts", "--once")
                reservation.refresh_from_db()
                self.assertEqual((reservation.status, reservation.recovery_at, reservation.registration_deadline),
                                 ("CONFIRMED", recovered, expected))

    def test_reports_all_obstructions_at_original_end(self):
        reservation = self.reservation()
        self.obstruction(reservation, recovered=None)
        self.clock = at(16)
        call_command("scan_reservation_starts", "--once")
        row = self.row(reservation)
        self.assertEqual(row["status"], "UNABLE_TO_START")
        self.assertEqual({reason["code"] for reason in row["start_reasons"]},
                         {"FAULT", "RELEASE_PENDING_VERIFICATION"})

    def test_committed_issue_recovery_clears_start_search_and_cancel_handoff(self):
        reservation = self.reservation()
        DeviceIssue.objects.create(
            device=reservation.device, kind="FAULT", start_at=at(14, 2), recovered_at=at(14, 20),
        )
        self.clock = at(14, 20)
        self.assertTrue(self.row(reservation)["can_start"])
        self.assertTrue(cancellations.can_handoff(reservation.device_id, self.clock))
        with patch("devices.search.now", return_value=self.clock):
            search = self.client.get("/api/devices/search/", {
                "min_memory_gb": "16", "duration_minutes": "60", "start_mode": "now",
            }).json()
        reasons = search["matches"][0]["availability"]["reasons"]
        self.assertNotIn("FAULT", {reason["code"] for reason in reasons})

    def test_late_or_unauthorized_posts_never_enter_recheck(self):
        own = self.reservation()
        self.obstruction(own, issue_end=at(14, 20), recovered=at(14, 25))
        other = self.reservation(user=self.previous)
        cancelled = self.reservation()
        self.clock = at(14, 10)
        self.assertEqual(self.post(cancelled, {"version": 1}, suffix="cancel")[0], 200)
        self.clock = at(14, 40)
        with patch("devices.starts.perform_start_recheck") as recheck:
            self.assertEqual(self.post(own, self.payload())[1]["reason_code"], "REGISTRATION_DEADLINE_PASSED")
            self.assertEqual(self.post(other, self.payload())[0], 404)
            self.assertEqual(self.post(cancelled, self.payload())[1]["reason_code"], "RESERVATION_CANCELLED")
            self.assertEqual(self.post(own, self.payload(), headers={"X-Application-Account": str(self.owner.pk)})[0], 403)
            recheck.assert_not_called()
        self.assertFalse(ReservationStartRequest.objects.exists())
        self.assertFalse(DeviceUse.objects.filter(reservation__isnull=False).exists())

    def run_in_thread(self, reservation, payload):
        close_old_connections()
        try:
            client, headers = self.session(self.owner)
            return self.post(reservation, payload, client=client, headers=headers)
        finally:
            connection.close()

    def pause_hook(self, call, entered, resume, *, transaction_expected):
        def pause(*args, **kwargs):
            self.assertEqual(connection.in_atomic_block, transaction_expected)
            entered.set()
            self.assertTrue(resume.wait(15))
            return call(*args, **kwargs)
        return pause

    def scan_in_thread(self):
        close_old_connections()
        try:
            starts.scan_starts()
        finally:
            connection.close()

    def test_scan_defers_receipt_locked_by_fresh_intake_and_revisits_next_sweep(self):
        contended = self.reservation()
        overdue = self.reservation(user=self.previous, end=at(14, 10))
        old = ReservationStartRequest.objects.create(
            reservation=contended, account=self.owner, request_id=uuid4(),
            original_payload={"version": 1, "estimated_end_at": None},
            received_at=at(14, 10), processing_deadline=at(14, 10, 30), registration_deadline=at(14, 15),
        )
        payload = self.payload()
        replacing, persist, rechecking, finish = Event(), Event(), Event(), Event()
        original_persist = starts.persist_start_request

        def pause_replacement(*args, **kwargs):
            self.assertTrue(connection.in_atomic_block)
            self.assertEqual(ReservationStartRequest.objects.get(pk=old.pk).status, "REJECTED")
            replacing.set()
            self.assertTrue(persist.wait(15))
            return original_persist(*args, **kwargs)

        self.clock = at(14, 11)
        with (ThreadPoolExecutor(max_workers=2) as pool,
              patch("devices.starts.persist_start_request", side_effect=pause_replacement),
              patch("devices.starts.perform_start_recheck", self.pause_hook(
                  starts.perform_start_recheck, rechecking, finish, transaction_expected=False,
              ))):
            replacement = pool.submit(self.run_in_thread, contended, payload)
            try:
                self.assertTrue(replacing.wait(10))
                pool.submit(self.scan_in_thread).result(timeout=5)
                contended.refresh_from_db()
                overdue.refresh_from_db()
                old.refresh_from_db()
                self.assertEqual((contended.status, contended.registration_deadline), ("CONFIRMED", None))
                self.assertEqual((overdue.status, old.status), ("EXPIRED", "PROCESSING"))
                persist.set()
                self.assertTrue(rechecking.wait(10))

                self.clock = at(14, 15)
                pool.submit(self.scan_in_thread).result(timeout=5)
                contended.refresh_from_db()
                old.refresh_from_db()
                fresh = ReservationStartRequest.objects.get(request_id=payload["request_id"])
                self.assertEqual((contended.status, old.status, fresh.status), ("EXPIRED", "REJECTED", "REJECTED"))
                self.assertEqual(fresh.result["reason_code"], "START_PROCESSING_TIMEOUT")
            finally:
                persist.set()
                finish.set()
            self.assertEqual(replacement.result(timeout=10)[1]["reason_code"], "START_PROCESSING_TIMEOUT")
        self.assertFalse(DeviceUse.objects.filter(reservation=contended).exists())

    def test_scan_refreshes_clock_after_a_new_receipt_commits(self):
        reservation = self.reservation()
        before_pending, resume = Event(), Event()
        original_window = starts.registration_window

        def pause_before_reading_receipts(row, checked_at, **kwargs):
            if row.pk == reservation.pk and checked_at == at(14, 10) and not before_pending.is_set():
                before_pending.set()
                self.assertTrue(resume.wait(10))
            return original_window(row, checked_at, **kwargs)

        self.clock = at(14, 10)
        with (patch.object(starts, "registration_window", side_effect=pause_before_reading_receipts),
              ThreadPoolExecutor() as pool):
            scan = pool.submit(self.scan_in_thread)
            try:
                self.assertTrue(before_pending.wait(6))
                self.clock = at(14, 11)
                receipt = starts.receive_start_request(reservation.pk, account_id=self.owner.pk, payload=self.payload())
                self.assertIsInstance(receipt, ReservationStartRequest)
            finally:
                resume.set()
            scan.result(timeout=6)

        receipt.refresh_from_db()
        self.assertEqual((receipt.status, receipt.received_at), ("PROCESSING", at(14, 11)))
        self.assertEqual(starts.settle_start_request(receipt, None)[0], 200)
        self.assertEqual(DeviceUse.objects.filter(reservation=reservation).count(), 1)

    def test_scanner_skips_locked_gpu_without_gating_timely_receipt(self):
        contended = self.reservation()
        overdue = self.reservation(end=at(14, 12))
        payload = self.payload()
        self.clock = at(14, 14, 59)
        admitted, resume = Event(), Event()
        real_recheck = starts.perform_start_recheck
        with (ThreadPoolExecutor(max_workers=2) as pool,
              patch("devices.starts.perform_start_recheck",
                    self.pause_hook(real_recheck, admitted, resume, transaction_expected=False))):
            try:
                with transaction.atomic():
                    Device.objects.select_for_update(no_key=True).get(pk=contended.device_id)
                    pool.submit(self.scan_in_thread).result(5)
                    overdue.refresh_from_db()
                    self.assertEqual(overdue.status, "EXPIRED")
                    future = pool.submit(self.run_in_thread, contended, payload)
                    self.assertTrue(admitted.wait(5))
                    request = ReservationStartRequest.objects.get(request_id=payload["request_id"])
                    self.assertEqual(request.received_at, self.clock)
                    self.clock = at(14, 15, 1)
            finally:
                resume.set()
            self.assertEqual(future.result(15)[0], 200)
        self.assertEqual(DeviceUse.objects.get(reservation=contended).start_at, self.clock)

    def hold(self, reservation, *, visible=None, expires=None):
        return ClaimHold.objects.create(
            device=reservation.device, user=self.previous, start_at=at(14, 10), end_at=at(15),
            visible_at=visible or at(14, 2), expires_at=expires or at(14, 12),
        )

    def test_final_current_conflict_wins_over_unlocked_snapshot(self):
        for fresh_conflict in (False, True):
            with self.subTest(fresh_conflict=fresh_conflict):
                reservation = self.reservation()
                payload = self.payload()
                captured, resume = Event(), Event()
                self.clock = at(14, 10)
                hold = None if fresh_conflict else self.hold(reservation)
                recheck = starts.perform_start_recheck

                def capture(request):
                    result = recheck(request)
                    self.assertEqual(None if result is None else result[0], None if fresh_conflict else "HOLD_OVERLAP")
                    captured.set()
                    self.assertTrue(resume.wait(15))
                    return result

                with (ThreadPoolExecutor(max_workers=1) as pool,
                      patch("devices.starts.perform_start_recheck", side_effect=capture)):
                    future = pool.submit(self.run_in_thread, reservation, payload)
                    try:
                        self.assertTrue(captured.wait(15))
                        with transaction.atomic():
                            Device.objects.select_for_update(no_key=True).get(pk=reservation.device_id)
                            if fresh_conflict:
                                self.hold(reservation)
                            else:
                                hold.status = ClaimHold.Status.CLOSED
                                hold.save(update_fields=["status"])
                        self.clock = at(14, 10, 1)
                    finally:
                        resume.set()
                    status, result = future.result(15)
                if fresh_conflict:
                    self.assertEqual((status, result["reason_code"]), (409, "HOLD_OVERLAP"))
                else:
                    self.assertEqual(status, 200)
                self.assertEqual(DeviceUse.objects.filter(reservation=reservation).count(), int(not fresh_conflict))
                if not fresh_conflict:
                    DeviceUse.objects.filter(reservation=reservation).update(released_at=self.clock)

    def test_scheduled_issue_and_hold_are_evaluated_at_confirmation_clock(self):
        for code in ("HANDOFF_BLOCKED", "HOLD_OVERLAP"):
            with self.subTest(code=code):
                reservation = self.reservation()
                becoming_effective = at(14, 10, 1)
                self.clock = at(14, 10)
                if code == "HANDOFF_BLOCKED":
                    DeviceIssue.objects.create(
                        device=reservation.device, kind="MAINTENANCE", start_at=becoming_effective, end_at=at(15),
                    )
                else:
                    self.hold(reservation, visible=becoming_effective)
                active_member = starts.active_member

                def cross_boundary(account):
                    self.assertTrue(connection.in_atomic_block)
                    eligible = active_member(account)
                    self.clock = becoming_effective
                    return eligible

                with patch("devices.starts.active_member", side_effect=cross_boundary):
                    status, result = self.post(reservation, self.payload())
                self.assertEqual((status, result["reason_code"]), (409, code))
                self.assertFalse(DeviceUse.objects.filter(reservation=reservation).exists())

    def test_unlocked_operational_error_recovers_via_final_current_facts(self):
        reservation = self.reservation()
        payload = self.payload()
        with patch("devices.starts.perform_start_recheck", side_effect=OperationalError):
            status, result = self.post(reservation, payload)
        self.assertEqual((status, result["code"]), (200, "RESERVATION_STARTED"))
        self.assertEqual(ReservationStartRequest.objects.get(request_id=payload["request_id"]).result, result)

    def test_ingress_is_visible_before_commit_and_pending_reserves_the_original_period(self):
        reservation = self.reservation()
        self.obstruction(reservation, issue_end=at(14, 20), recovered=at(14, 25))
        payload = self.payload()
        entering, persist, rechecking, confirm = Event(), Event(), Event(), Event()
        call_persist = starts.persist_start_request
        call_recheck = starts.perform_start_recheck
        self.clock = at(14, 39, 59)
        with (ThreadPoolExecutor(max_workers=1) as pool,
              patch("devices.starts.persist_start_request",
                    self.pause_hook(call_persist, entering, persist, transaction_expected=True)),
              patch("devices.starts.perform_start_recheck",
                    self.pause_hook(call_recheck, rechecking, confirm, transaction_expected=False))):
            future = pool.submit(self.run_in_thread, reservation, payload)
            try:
                self.assertTrue(entering.wait(15))
                self.assertFalse(ReservationStartRequest.objects.exists())
                self.assertEqual(starts.ingress_snapshot(reservation.pk), ([at(14, 39, 59)], False))
                self.clock = at(14, 40)
                call_command("scan_reservation_starts", "--once")
                reservation.refresh_from_db()
                self.assertEqual(reservation.status, "CONFIRMED")
                persist.set()
                self.assertTrue(rechecking.wait(15))
                self.assertEqual(self.post(reservation, payload)[0], 202)
                call_command("scan_reservation_starts", "--once")
                self.assertTrue(self.row(reservation)["start_pending"])
                with patch("devices.search.now", return_value=self.clock):
                    search = self.client.get("/api/devices/search/", {
                        "min_memory_gb": "16", "duration_minutes": "80", "start_mode": "now",
                    }).json()
                reasons = search["matches"][0]["availability"]["reasons"]
                self.assertTrue(any(reason.get("reservation_id") == reservation.pk for reason in reasons))
                self.clock = at(14, 40, 1)
            finally:
                persist.set()
                confirm.set()
            status, result = future.result(20)
        self.assertEqual((status, result["usage"]["end_at"]), (200, at(16).isoformat()))
        self.assertEqual(DeviceUse.objects.filter(reservation=reservation).count(), 1)

    def test_expiring_prior_receipt_waits_for_a_fresh_timely_intake(self):
        reservation = self.reservation()
        old_payload, fresh_payload = self.payload(), self.payload()
        fresh_client, fresh_headers = self.session(self.owner)
        held, resume, published = Event(), Event(), Event()
        original_recheck = starts.perform_start_recheck
        read_obstructions = starts.recorded_obstructions
        publish = starts.lock_ingress
        old_worker = None

        def record_old_worker(request):
            nonlocal old_worker
            if str(request.request_id) == old_payload["request_id"]:
                old_worker = get_ident()
            return original_recheck(request)

        def pause_old_worker(row):
            if get_ident() == old_worker:
                held.set()
                self.assertTrue(resume.wait(15))
            return list(read_obstructions(row))

        def record_publication(reservation_id):
            received_at = publish(reservation_id)
            if received_at == at(14, 14, 59):
                published.set()
            return received_at

        def submit_fresh():
            try:
                return self.post(reservation, fresh_payload, client=fresh_client, headers=fresh_headers)
            finally:
                connection.close()

        self.clock = at(14, 14)
        with (patch.object(starts, "perform_start_recheck", side_effect=record_old_worker),
              patch.object(starts, "recorded_obstructions", side_effect=pause_old_worker),
              patch.object(starts, "lock_ingress", side_effect=record_publication),
              ThreadPoolExecutor() as pool):
            old = pool.submit(self.run_in_thread, reservation, old_payload)
            try:
                self.assertTrue(held.wait(15))
                self.clock = at(14, 14, 59)
                fresh = pool.submit(submit_fresh)
                self.assertTrue(published.wait(15))
                self.assertEqual(starts.ingress_snapshot(reservation.pk), ([self.clock], False))
                self.clock = at(14, 15, 1)
            finally:
                resume.set()
            old_status, old_result = old.result(15)
            fresh_status, fresh_result = fresh.result(15)

        self.assertEqual((old_status, old_result["reason_code"]), (409, "START_PROCESSING_TIMEOUT"))
        self.assertEqual((fresh_status, fresh_result["code"]), (200, "RESERVATION_STARTED"))
        self.assertEqual(DeviceUse.objects.filter(reservation=reservation).count(), 1)

    def test_same_id_at_registration_cutoff_joins_original_precommit_receipt(self):
        reservation = self.reservation()
        payload = self.payload()
        original_entering, persist, replay_entering = Event(), Event(), Event()
        rechecking, confirm = Event(), Event()
        lock_identity = starts.lock_request_identity

        def observe_identity_lock(account_id, request_id):
            if original_entering.is_set():
                replay_entering.set()
            return lock_identity(account_id, request_id)

        self.clock = at(14, 14, 59)
        with (ThreadPoolExecutor(max_workers=2) as pool,
              patch("devices.starts.lock_request_identity", side_effect=observe_identity_lock),
              patch("devices.starts.persist_start_request",
                    self.pause_hook(starts.persist_start_request, original_entering, persist, transaction_expected=True)),
              patch("devices.starts.perform_start_recheck",
                    self.pause_hook(starts.perform_start_recheck, rechecking, confirm, transaction_expected=False))):
            original = pool.submit(self.run_in_thread, reservation, payload)
            try:
                self.assertTrue(original_entering.wait(15))
                self.clock = at(14, 15)
                replay = pool.submit(self.run_in_thread, reservation, payload)
                self.assertTrue(replay_entering.wait(15))
                self.assertFalse(replay.done())
                persist.set()
                self.assertTrue(rechecking.wait(15))
                status, result = replay.result(15)
                self.assertEqual((status, result["code"], result["request_id"]),
                                 (202, "RESERVATION_START_PENDING", payload["request_id"]))
            finally:
                persist.set()
                confirm.set()
            self.assertEqual(original.result(15)[0], 200)
        self.assertEqual(ReservationStartRequest.objects.filter(reservation=reservation).count(), 1)

    def test_recheck_timeout_failure_and_cancel_first_cannot_write_usage(self):
        cases = (
            (at(14, 40, 29), at(16), True, None, "START_PROCESSING_TIMEOUT", "EXPIRED"),
            (at(14, 40, 30), at(16), False, None, "START_PROCESSING_TIMEOUT", "EXPIRED"),
            (at(14, 40, 29), at(16), False, ("RECHECK_FAILED", "复检失败"),
             "START_PROCESSING_TIMEOUT", "EXPIRED"),
            (at(14, 40, 10), at(14, 40, 10), True, None, "START_PROCESSING_TIMEOUT", "EXPIRED"),
            (at(14, 40, 1), at(16), False, ("RECHECK_FAILED", "复检失败"), "RECHECK_FAILED", "EXPIRED"),
            (at(14, 40, 1), at(16), False, "cancel", "RESERVATION_CANCELLED", "CANCELLED"),
            (at(14, 40, 1), at(16), True, "role", "START_ELIGIBILITY_LOST", "EXPIRED"),
        )
        for checked, end, scan, obstruction, expected_reason, status in cases:
            with self.subTest(checked=checked, scan=scan, obstruction=obstruction):
                reservation = self.reservation(end=end)
                self.obstruction(reservation, issue_end=at(14, 20), recovered=at(14, 25))
                payload = self.payload()
                entered, resume = Event(), Event()
                self.clock = at(14, 39, 59)
                failure = obstruction if isinstance(obstruction, tuple) else None
                with (ThreadPoolExecutor(max_workers=1) as pool,
                      patch("devices.starts.perform_start_recheck",
                            self.pause_hook(lambda request: failure, entered, resume, transaction_expected=False))):
                    future = pool.submit(self.run_in_thread, reservation, payload)
                    try:
                        self.assertTrue(entered.wait(15))
                        request = ReservationStartRequest.objects.get(request_id=payload["request_id"])
                        self.assertEqual(request.processing_deadline, min(end, at(14, 40, 29)))
                        self.clock = checked
                        if obstruction == "cancel":
                            self.assertEqual(self.post(reservation, {"version": 1}, suffix="cancel")[0], 200)
                        if obstruction == "role":
                            self.owner.groups.remove(self.member_group)
                        if scan:
                            call_command("scan_reservation_starts", "--once")
                    finally:
                        resume.set()
                    actual, result = future.result(20)
                self.assertEqual((actual, result["reason_code"]), (409, expected_reason))
                request.refresh_from_db()
                reservation.refresh_from_db()
                self.assertEqual((reservation.status, request.status, request.result), (status, "REJECTED", result))
                self.assertFalse(DeviceUse.objects.filter(reservation=reservation).exists())
