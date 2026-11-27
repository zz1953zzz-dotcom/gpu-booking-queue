import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.cookiejar import CookieJar
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import connection, connections, transaction
from django.test import LiveServerTestCase, override_settings

from . import search, starts
from .models import Device, DeviceIssue, DeviceUse, Reservation, ReservationCancellationMatch, ReservationStartRequest, Server


START = datetime(2026, 12, 31, 6, tzinfo=UTC)


class Session:
    def __init__(self, base, username="test-member"):
        self.base = base
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))
        self.account = None
        self.token = self.call("/api/auth/csrf/")[1]["csrf_token"]
        status, body = self.call("/api/auth/login/", {"username": username, "password": "test-password"})
        if status != 200:
            raise AssertionError(body)
        self.account = body["id"]
        self.token = self.call("/api/auth/csrf/")[1]["csrf_token"]

    def call(self, target, payload=None):
        headers = {}
        if self.account is not None:
            headers["X-Application-Account"] = str(self.account)
        if payload is not None:
            headers["X-CSRFToken"] = self.token
            headers["Content-Type"] = "application/json"
        request = Request(self.base + target, data=json.dumps(payload).encode() if payload is not None else None,
                          headers=headers)
        try:
            response = self.opener.open(request, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)


@override_settings(
    STATIC_URL="/static/", MEDIA_URL="/media/",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class ReservationStartHttpTests(LiveServerTestCase):
    def setUp(self):
        account = get_user_model().objects.create_user("test-member", password="test-password")
        account.groups.add(Group.objects.get_or_create(name="member")[0])
        server = Server.objects.create(name="start-http")
        self.device = Device.objects.create(server=server, gpu_identifier="GPU-START", memory_gb=24)
        self.reservation = Reservation.objects.create(
            user=account, device=self.device, start_at=START, end_at=START + timedelta(hours=2),
        )
        self.base_path = f"/api/reservations/{self.reservation.pk}"
        self.registering = Session(self.live_server_url)
        self.cancelling = Session(self.live_server_url)
        self.request_id = str(uuid4())
        self.clock = START + timedelta(minutes=10)
        publish_ingress = starts.lock_ingress
        self.published = self.enterContext(patch.object(
            starts, "lock_ingress", side_effect=lambda pk: publish_ingress(pk, received_at=self.clock),
        ))
        for target in ("devices.starts.now", "devices.cancellations.now", "devices.views.now"):
            timer = patch(target, side_effect=lambda: self.clock)
            timer.start()
            self.addCleanup(timer.stop)

    def register(self):
        return self.registering.call(self.base_path + "/start/", {"version": 1, "request_id": self.request_id})

    def cancel(self):
        return self.cancelling.call(self.base_path + "/cancel/", {"version": 1})

    def pause(self, function):
        entered, resume = Event(), Event()

        def paused(*args, **kwargs):
            entered.set()
            if not resume.wait(10):
                raise AssertionError(f"Timed out waiting to resume {function.__name__}")
            return function(*args, **kwargs)

        return entered, resume, paused

    def wait_for_database_waiters(self, query_pattern, count=1):
        deadline = monotonic() + 6
        while monotonic() < deadline:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_stat_clear_snapshot()")
                cursor.execute(
                    """SELECT count(*) FROM pg_stat_activity
                    WHERE datname=current_database() AND wait_event_type='Lock'
                      AND query LIKE %s AND pid <> pg_backend_pid()""",
                    [query_pattern],
                )
                if cursor.fetchone()[0] >= count:
                    return
            sleep(0.025)
        self.fail(f"Expected {count} PostgreSQL lock waiters matching {query_pattern}")

    def scan_on_own_connection(self):
        try:
            starts.scan_starts()
        finally:
            connections.close_all()

    def verify_state(self, status, uses, matches=0):
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, status)
        self.assertEqual(DeviceUse.objects.filter(reservation=self.reservation).count(), uses)
        self.assertEqual(ReservationCancellationMatch.objects.filter(reservation=self.reservation).count(), matches)

    def evidence(self, **result):
        if os.getenv("STORY26_EVIDENCE"):
            record = ReservationStartRequest.objects.filter(request_id=self.request_id).first()
            if record is not None:
                result["receipt"] = {
                    "status": record.status,
                    "received_at": record.received_at.isoformat(),
                    "registration_deadline": record.registration_deadline.isoformat(),
                    "processing_deadline": record.processing_deadline.isoformat(),
                    "decided_at": record.decided_at.isoformat(),
                }
            print("STORY26_HTTP " + json.dumps({"case": self._testMethodName, **result}, ensure_ascii=False), flush=True)

    def test_cancel_confirms_while_start_recheck_is_processing(self):
        self.clock = START + timedelta(minutes=15, seconds=-1)
        entered, resume, paused = self.pause(starts.perform_start_recheck)
        with patch.object(starts, "perform_start_recheck", side_effect=paused), ThreadPoolExecutor() as pool:
            future = pool.submit(self.register)
            try:
                self.assertTrue(entered.wait(6))
                self.assertTrue(ReservationStartRequest.objects.filter(
                    request_id=self.request_id, status="PROCESSING",
                ).exists())
                self.clock += timedelta(seconds=1)
                cancellation = self.cancel()
                self.assertEqual((cancellation[0], cancellation[1]["code"]), (200, "RESERVATION_CANCELLED"))
                self.clock += timedelta(seconds=1)
            finally:
                resume.set()
            registration = future.result(timeout=8)

        self.assertEqual((registration[0], registration[1]["reason_code"]), (409, "RESERVATION_CANCELLED"))
        self.verify_state(Reservation.Status.CANCELLED, 0, matches=1)
        self.evidence(cancellation=cancellation, registration=registration, usage_count=0, matching_count=1)

    def test_start_confirms_first_when_both_real_mutations_wait_for_gpu(self):
        self.clock = START + timedelta(minutes=15, seconds=-1)
        entered, resume, paused = self.pause(starts.perform_start_recheck)
        with patch.object(starts, "perform_start_recheck", side_effect=paused), ThreadPoolExecutor() as pool:
            future = pool.submit(self.register)
            try:
                self.assertTrue(entered.wait(6))
                with transaction.atomic():
                    Device.objects.select_for_update(no_key=True).get(pk=self.device.pk)
                    resume.set()
                    self.wait_for_database_waiters('%devices_device%FOR NO KEY UPDATE%', 1)
                    cancellation_future = pool.submit(self.cancel)
                    self.wait_for_database_waiters('%devices_device%FOR NO KEY UPDATE%', 2)
                    self.clock += timedelta(seconds=1)
            finally:
                resume.set()
            registration = future.result(timeout=8)
            cancellation = cancellation_future.result(timeout=8)

        self.assertEqual((registration[0], registration[1]["code"]), (200, "RESERVATION_STARTED"))
        self.assertEqual((cancellation[0], cancellation[1]["code"]), (409, "RESERVATION_ALREADY_STARTED"))
        self.verify_state(Reservation.Status.STARTED, 1)
        self.evidence(registration=registration, cancellation=cancellation, usage_count=1, matching_count=0)

    def test_scan_waits_before_admission_commit_and_during_committed_processing(self):
        intake, insert, paused_intake = self.pause(starts.persist_start_request)
        recheck, finish, paused_recheck = self.pause(starts.perform_start_recheck)
        self.clock = START + timedelta(minutes=15, seconds=-1)
        with (patch.object(starts, "persist_start_request", side_effect=paused_intake),
              patch.object(starts, "perform_start_recheck", side_effect=paused_recheck), ThreadPoolExecutor() as pool):
            future = pool.submit(self.register)
            try:
                self.assertTrue(intake.wait(6))
                self.clock += timedelta(seconds=1)
                starts.scan_starts()
                self.verify_state(Reservation.Status.CONFIRMED, 0)
                self.assertFalse(ReservationStartRequest.objects.filter(request_id=self.request_id).exists())
                insert.set()
                self.assertTrue(recheck.wait(6))
                starts.scan_starts()
                self.verify_state(Reservation.Status.CONFIRMED, 0)
                self.assertEqual(ReservationStartRequest.objects.get(request_id=self.request_id).status, "PROCESSING")
                self.clock += timedelta(seconds=1)
            finally:
                insert.set()
                finish.set()
            registration = future.result(timeout=8)

        self.assertEqual((registration[0], registration[1]["code"]), (200, "RESERVATION_STARTED"))
        self.verify_state(Reservation.Status.STARTED, 1)
        self.evidence(registration=registration, before_commit_receipts=0, processing_status="PROCESSING",
                      usage_count=1)

    def test_scanner_waits_when_receipt_timestamp_is_still_being_published(self):
        self.clock = START + timedelta(minutes=15, seconds=-1)
        received_at = self.clock
        marker = (received_at - starts.EPOCH) // starts.MICROSECOND
        with ThreadPoolExecutor() as pool:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_xact_lock(%s::bigint)", [marker])
                future = pool.submit(self.register)
                self.wait_for_database_waiters("/* reservation_start_ingress */%")
                self.assertEqual(starts.ingress_snapshot(self.reservation.pk), ([], True))
                self.clock = START + timedelta(minutes=15)
                pool.submit(self.scan_on_own_connection).result(timeout=6)
                self.verify_state(Reservation.Status.CONFIRMED, 0)
                self.assertFalse(ReservationStartRequest.objects.filter(request_id=self.request_id).exists())
                self.clock += timedelta(seconds=1)
            reply = future.result(timeout=10)

        self.assertEqual((reply[0], reply[1]["code"]), (200, "RESERVATION_STARTED"))
        self.verify_state(Reservation.Status.STARTED, 1)
        self.evidence(registration=reply, gate_visible_before_clock_marker=True, before_commit_receipts=0, usage_count=1)

    def test_exact_registration_cutoff_rejects_without_admission(self):
        self.clock = START + timedelta(minutes=15)
        registration = self.register()
        starts.scan_starts()
        self.assertEqual((registration[0], registration[1]["reason_code"]), (409, "REGISTRATION_DEADLINE_PASSED"))
        self.assertFalse(ReservationStartRequest.objects.filter(request_id=self.request_id).exists())
        self.verify_state(Reservation.Status.EXPIRED, 0)
        self.evidence(registration=registration, receipt_count=0, usage_count=0)

    def test_exact_processing_cutoff_scan_rejects_late_recheck(self):
        entered, resume, paused = self.pause(starts.perform_start_recheck)
        self.clock = START + timedelta(minutes=15, seconds=-1)
        with patch.object(starts, "perform_start_recheck", side_effect=paused), ThreadPoolExecutor() as pool:
            future = pool.submit(self.register)
            try:
                self.assertTrue(entered.wait(6))
                self.clock += timedelta(seconds=30)
                starts.scan_starts()
                self.verify_state(Reservation.Status.EXPIRED, 0)
                receipt = ReservationStartRequest.objects.get(request_id=self.request_id)
                self.assertEqual((receipt.status, receipt.processing_deadline), ("REJECTED", self.clock))
                self.clock += timedelta(seconds=1)
            finally:
                resume.set()
            registration = future.result(timeout=8)

        self.assertEqual((registration[0], registration[1]["reason_code"]), (409, "START_PROCESSING_TIMEOUT"))
        self.verify_state(Reservation.Status.EXPIRED, 0)
        self.evidence(registration=registration, cutoff=receipt.processing_deadline.isoformat(), usage_count=0)

    def test_use_insert_wait_cannot_confirm_at_or_after_original_end(self):
        for seconds_after in (0, 1):
            with self.subTest(seconds_after=seconds_after):
                end = START + timedelta(minutes=10)
                self.reservation = Reservation.objects.create(
                    device=self.device, user_id=self.registering.account, start_at=START, end_at=end,
                )
                self.base_path = f"/api/reservations/{self.reservation.pk}"
                self.request_id = str(uuid4())
                self.clock = end - timedelta(seconds=1)
                with ThreadPoolExecutor() as pool:
                    with transaction.atomic():
                        with connection.cursor() as cursor:
                            cursor.execute("LOCK TABLE devices_deviceuse IN SHARE MODE")
                        future = pool.submit(self.register)
                        self.wait_for_database_waiters('INSERT INTO "devices_deviceuse"%')
                        self.clock = end + timedelta(seconds=seconds_after)
                        pool.submit(self.scan_on_own_connection).result(timeout=6)
                        self.verify_state(Reservation.Status.CONFIRMED, 0)
                        pending = ReservationStartRequest.objects.get(request_id=self.request_id)
                        self.assertEqual((pending.status, pending.processing_deadline), ("PROCESSING", end))
                    reply = future.result(timeout=10)

                self.assertEqual((reply[0], reply[1]["reason_code"]), (409, "START_PROCESSING_TIMEOUT"))
                self.verify_state(Reservation.Status.EXPIRED, 0)
                self.assertEqual(self.reservation.version, 2)
                self.assertIsNone(self.reservation.started_at)
                self.evidence(registration=reply, postgres_insert_wait=True, usage_count=0,
                              write_released_at=self.clock.isoformat())

    def test_blocked_usage_insert_times_out_without_unlocking(self):
        end = START + timedelta(minutes=10)
        Reservation.objects.filter(pk=self.reservation.pk).update(end_at=end)
        self.clock = end - timedelta(seconds=2)
        with ThreadPoolExecutor() as pool:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("LOCK TABLE devices_deviceuse IN SHARE MODE")
                future = pool.submit(self.register)
                self.wait_for_database_waiters('INSERT INTO "devices_deviceuse"%')
                self.clock = end
                reply = future.result(timeout=6)
                self.assertEqual((reply[0], reply[1]["reason_code"]), (409, "START_PROCESSING_TIMEOUT"))
                self.verify_state(Reservation.Status.EXPIRED, 0)
        self.evidence(registration=reply, postgres_insert_wait=True, response_before_unlock=True, usage_count=0)

    def test_no_timely_request_at_cutoff_blocks_cancel_before_scan(self):
        self.clock = START + timedelta(minutes=15)
        status, data = self.registering.call("/api/reservations/")
        self.assertEqual(status, 200)
        row = next(item for item in data["reservations"] if item["id"] == self.reservation.pk)
        self.assertFalse(row["can_cancel"])
        cancellation = self.cancel()
        self.assertEqual((cancellation[0], cancellation[1]["code"]), (409, "RESERVATION_EXPIRED"))
        self.verify_state(Reservation.Status.EXPIRED, 0)
        self.evidence(cancellation=cancellation, can_cancel=row["can_cancel"], usage_count=0, matching_count=0)

    def test_nonowner_and_stale_version_never_publish_ingress(self):
        account = get_user_model().objects.create_user("other-member", password="test-password")
        account.groups.add(Group.objects.get(name="member"))
        other = Session(self.live_server_url, "other-member")
        endpoint = self.base_path + "/start/"
        foreign = other.call(endpoint, {"version": 1, "request_id": str(uuid4())})
        stale = self.registering.call(endpoint, {"version": 2, "request_id": self.request_id})
        self.assertEqual((foreign[0], stale[0], stale[1]["reason_code"]), (404, 409, "STALE_RESERVATION"))
        self.published.assert_not_called()
        self.clock = START + timedelta(minutes=15)
        starts.scan_starts()
        self.verify_state(Reservation.Status.EXPIRED, 0)
        self.evidence(foreign=foreign, stale=stale, gate_publications=0, usage_count=0)

    def test_expired_receipt_does_not_block_fresh_start_in_open_window(self):
        entered, resume = Event(), Event()
        original = starts.perform_start_recheck

        def pause_first(receipt):
            if str(receipt.request_id) == self.request_id:
                entered.set()
                self.assertTrue(resume.wait(10))
            return original(receipt)

        with patch.object(starts, "perform_start_recheck", side_effect=pause_first), ThreadPoolExecutor() as pool:
            future = pool.submit(self.register)
            try:
                self.assertTrue(entered.wait(6))
                self.clock += timedelta(seconds=30)
                fresh_id = str(uuid4())
                fresh = self.cancelling.call(self.base_path + "/start/", {"request_id": fresh_id, "version": 1})
            finally:
                resume.set()
            original_result = future.result(timeout=10)

        self.assertEqual((fresh[0], fresh[1]["code"]), (200, "RESERVATION_STARTED"))
        self.assertEqual((original_result[0], original_result[1]["reason_code"]), (409, "START_PROCESSING_TIMEOUT"))
        self.verify_state(Reservation.Status.STARTED, 1)
        self.evidence(registration=original_result, fresh=fresh, usage_count=1)

    def test_clock_rollback_does_not_create_usage_before_reservation(self):
        entered, resume, paused = self.pause(starts.perform_start_recheck)
        self.clock = START + timedelta(seconds=1)
        with patch.object(starts, "perform_start_recheck", side_effect=paused), ThreadPoolExecutor() as pool:
            future = pool.submit(self.register)
            try:
                self.assertTrue(entered.wait(6))
                self.clock = START - timedelta(seconds=1)
            finally:
                resume.set()
            reply = future.result(timeout=10)

        self.assertEqual((reply[0], reply[1]["reason_code"]), (409, "START_CLOCK_CHANGED"))
        self.verify_state(Reservation.Status.CONFIRMED, 0)
        self.evidence(registration=reply, clock_after_rollback=self.clock.isoformat(), usage_count=0)

    def test_continuous_scanner_processes_reservation_due_after_first_pass(self):
        passes = 0

        def next_pass(_interval):
            nonlocal passes
            passes += 1
            if passes == 1:
                self.verify_state(Reservation.Status.CONFIRMED, 0)
                self.clock = START + timedelta(minutes=15)
                return
            self.verify_state(Reservation.Status.EXPIRED, 0)
            raise KeyboardInterrupt

        with patch("devices.management.commands.scan_reservation_starts.sleep", side_effect=next_pass):
            call_command("scan_reservation_starts")
        self.assertEqual(passes, 2)
        self.evidence(passes=passes, reservation_status=self.reservation.status, usage_count=0)

    def test_newly_committed_device_fault_rejects_actual_start(self):
        entered, resume, paused = self.pause(starts.perform_start_recheck)
        with patch.object(starts, "perform_start_recheck", side_effect=paused), ThreadPoolExecutor() as pool:
            future = pool.submit(self.register)
            try:
                self.assertTrue(entered.wait(6))
                self.clock += timedelta(seconds=1)
                DeviceIssue.objects.create(device=self.device, kind=DeviceIssue.Kind.FAULT, start_at=self.clock)
            finally:
                resume.set()
            registration = future.result(timeout=8)

        self.assertEqual((registration[0], registration[1]["reason_code"]), (409, "HANDOFF_BLOCKED"))
        self.assertEqual([reason["code"] for reason in registration[1]["blockers"]], ["FAULT"])
        self.verify_state(Reservation.Status.CONFIRMED, 0)
        self.evidence(registration=registration, usage_count=0)

    def test_search_snapshot_keeps_reservation_until_next_query_sees_start(self):
        self.assert_search_snapshot_when_start_commits(cross_original_end=False)

    def test_search_snapshot_captures_time_before_registration_and_original_end(self):
        self.assert_search_snapshot_when_start_commits(cross_original_end=True)

    def assert_search_snapshot_when_start_commits(self, *, cross_original_end):
        entered, resume = Event(), Event()
        before_start = self.clock
        database_clock = search.now
        if cross_original_end:
            original_end = START + timedelta(minutes=11)
            Reservation.objects.filter(pk=self.reservation.pk).update(end_at=original_end)
        endpoint = "/api/devices/search/?start_mode=now&duration_minutes=40&min_memory_gb=16"

        def search_clock():
            database_clock()
            if entered.is_set():
                return self.clock
            entered.set()
            self.assertTrue(resume.wait(8))
            return before_start

        with patch("devices.search.now", side_effect=search_clock), ThreadPoolExecutor() as pool:
            in_flight = pool.submit(self.cancelling.call, endpoint)
            try:
                self.assertTrue(entered.wait(6))
                self.clock += timedelta(seconds=59 if cross_original_end else 1)
                registration = self.register()
                self.assertEqual((registration[0], registration[1]["code"]), (200, "RESERVATION_STARTED"))
                self.verify_state(Reservation.Status.STARTED, 1)
                if cross_original_end:
                    self.clock = original_end
            finally:
                resume.set()
            old_status, old = in_flight.result(timeout=8)
            new_status, new = self.cancelling.call(endpoint)

        self.assertEqual((old_status, new_status), (200, 200))
        self.assertEqual((old["queried_at"], new["queried_at"]), (before_start.isoformat(), self.clock.isoformat()))
        old_card = next(row["availability"] for row in old["matches"] if row["id"] == self.device.pk)
        new_card = next(row["availability"] for row in new["matches"] if row["id"] == self.device.pk)
        self.assertEqual([reason["code"] for reason in old_card["reasons"]], ["RESERVATION_OVERLAP"])
        self.assertEqual(old_card["reasons"][0]["reservation_id"], self.reservation.pk)
        new_reason = "CONFIRMED_END_UNRELEASED" if cross_original_end else "USE_OVERLAP"
        self.assertIn(new_reason, [reason["code"] for reason in new_card["reasons"]])
        self.assertNotIn("RESERVATION_OVERLAP", [reason["code"] for reason in new_card["reasons"]])
        self.evidence(queried_before=old["queried_at"], queried_after=new["queried_at"],
                      before=old_card, after=new_card, registration=registration)
