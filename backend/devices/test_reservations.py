import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection
from pathlib import Path
from queue import Queue
from threading import Barrier, Event
from time import monotonic, monotonic_ns, sleep
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.serializers.json import DjangoJSONEncoder
from django.db import DatabaseError, connection, transaction
from django.test import Client, LiveServerTestCase, override_settings

from . import reservations
from .models import ClaimHold, Device, DeviceIssue, DeviceUse, DeviceWait, Reservation, ScheduledApplication, Server


RECEIVED = datetime(2026, 12, 31, 6, 50, tzinfo=UTC)
AT_15 = RECEIVED + timedelta(minutes=10)
AT_1540 = AT_15 + timedelta(minutes=40)
AT_16 = AT_15 + timedelta(hours=1)
APP_PATH = "/api/applications/"
SEARCH_PATH = "/api/devices/search/"


@override_settings(STATIC_URL="/assets/")
class ScheduledReservationTests(LiveServerTestCase):
    def setUp(self):
        members = Group.objects.create(name="member")
        self.users = [get_user_model().objects.create_user(f"reservation-{i}") for i in range(2)]
        for user in self.users:
            user.groups.add(members)
        server = Server.objects.create(name="服务器 A")
        self.cards = [Device.objects.create(server=server, gpu_identifier=f"GPU-{i}", memory_gb=24) for i in range(2)]
        self.clock = self.enterContext(patch("devices.reservations.now", return_value=RECEIVED))
        self.received_clock = self.enterContext(patch("devices.views.now", return_value=RECEIVED))
        self.enterContext(patch("devices.search.now", return_value=RECEIVED))

    def session(self, user):
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        return client, {"X-CSRFToken": csrf, "X-Application-Account": str(user.pk)}

    def payload(self, start=AT_1540, duration="30", device=None, **overrides):
        return {
            "request_id": str(uuid4()), "device_id": (device or self.cards[0]).pk, "min_memory_gb": "16.5",
            "start_mode": "scheduled", "start_at": start.isoformat(), "duration_minutes": duration,
            **overrides,
        }

    def post(self, payload, session=None):
        client, headers = session or self.session(self.users[0])
        response = client.post(APP_PATH, payload, content_type="application/json", headers=headers)
        return response.status_code, response.json()

    def live_post(self, payload, session):
        client, headers = session
        cookie = "; ".join(f"{item.key}={item.value}" for item in client.cookies.values())
        server = urlsplit(self.live_server_url)
        http = HTTPConnection(server.hostname, server.port, timeout=10)
        try:
            http.request("POST", APP_PATH, json.dumps(payload).encode(),
                         {"Content-Type": "application/json", "Cookie": cookie, **headers})
            with http.getresponse() as response:
                return response.status, json.load(response)
        finally:
            http.close()

    def refresh(self, client, payload):
        filters = {key: value for key, value in payload.items() if key not in {"device_id", "request_id"}}
        response = client.get(SEARCH_PATH, filters)
        self.assertEqual(response.status_code, 200)
        return next(card["availability"] for card in response.json()["matches"] if card["id"] == payload["device_id"])

    def assert_conflict(self, payload, response, code, start=AT_1540, end=AT_16):
        status, result = response
        self.assertEqual((status, result["code"], result["reason_code"]), (409, "RESERVATION_REJECTED", code))
        self.assertIn({"start_at": start.isoformat(), "end_at": end.isoformat()},
                      [item["overlap"] for item in result["conflicts"] if item["code"] == code])
        record = ScheduledApplication.objects.get(request_id=payload["request_id"])
        self.assertEqual(record.original_payload, payload)
        self.assertEqual(record.result, result)
        self.assertIsNone(record.reservation_id)
        return result

    def hold(self, **overrides):
        return ClaimHold.objects.create(**({
            "device": self.cards[0], "user": self.users[1], "start_at": AT_15, "end_at": AT_16,
            "visible_at": RECEIVED - timedelta(minutes=10), "expires_at": RECEIVED + timedelta(minutes=1),
        } | overrides))

    def test_reads_new_committed_facts_after_search(self):
        session = self.session(self.users[0])
        payload = self.payload()
        period = {"device": self.cards[0], "start_at": AT_15, "end_at": AT_16}
        for create, code, intersection_end in (
            (lambda: Reservation.objects.create(**period, user=self.users[1]), "RESERVATION_OVERLAP", AT_16),
            (lambda: self.hold(), "HOLD_OVERLAP", AT_16),
            (lambda: DeviceIssue.objects.create(**period), "MAINTENANCE", AT_16),
            (lambda: DeviceIssue.objects.create(
                device=self.cards[0], kind=DeviceIssue.Kind.FAULT, start_at=RECEIVED,
            ), "FAULT", AT_1540 + timedelta(minutes=30)),
            (lambda: DeviceUse.objects.create(**(period | {"start_at": RECEIVED}), user=self.users[1]),
             "USE_OVERLAP", AT_16),
            (lambda: Reservation.objects.create(**(period | {"device": self.cards[1]}), user=self.users[0]),
             "OWN_RESERVATION_OVERLAP", AT_16),
            (lambda: DeviceUse.objects.create(
                **(period | {"device": self.cards[1], "start_at": RECEIVED}), user=self.users[0],
            ), "OWN_USE_OVERLAP", AT_16),
        ):
            with self.subTest(code=code):
                self.assertEqual(self.refresh(session[0], payload)["status"], "NO_KNOWN_CONFLICT")
                with transaction.atomic():
                    fact = create()
                self.assert_conflict(payload, self.post(payload, session), code, end=intersection_end)
                fact.delete()
                payload = self.payload()
        self.assertEqual(Reservation.objects.count(), 0)

    def test_half_open_and_expired_or_inactive_facts_leave_slot_open(self):
        card = self.cards[0]
        user = self.users[1]
        Reservation.objects.create(device=card, user=user, start_at=AT_15, end_at=AT_1540)
        Reservation.objects.create(
            device=card, user=user, start_at=AT_1540, end_at=AT_16, status=Reservation.Status.CLOSED,
        )
        self.hold(expires_at=RECEIVED)
        self.hold(status=ClaimHold.Status.PROCESSING, expires_at=RECEIVED - timedelta(minutes=1),
                  processing_started_at=RECEIVED - timedelta(minutes=2), processing_deadline_at=RECEIVED)
        DeviceIssue.objects.create(
            device=card, start_at=AT_15, end_at=AT_16, status=DeviceIssue.Status.INACTIVE,
        )
        DeviceIssue.objects.create(device=card, start_at=AT_15, kind=DeviceIssue.Kind.FAULT)
        DeviceUse.objects.create(device=card, user=user, start_at=RECEIVED, end_at=AT_16, released_at=RECEIVED)
        DeviceUse.objects.create(device=card, user=user, start_at=RECEIVED,
                                 end_at=AT_1540, estimated_end_at=AT_16, estimate_updated_at=RECEIVED)
        payload = self.payload()
        status, result = self.post(payload)
        self.assertEqual((status, result["code"]), (200, "RESERVATION_CONFIRMED"))
        self.assertEqual(result["reservation"]["start_at"], AT_1540.isoformat())

    def test_timely_processing_hold_blocks_until_its_processing_deadline(self):
        hold = self.hold(
            status=ClaimHold.Status.PROCESSING, expires_at=RECEIVED - timedelta(minutes=1),
            processing_started_at=RECEIVED - timedelta(minutes=2), processing_deadline_at=RECEIVED + timedelta(seconds=1),
        )
        first = self.payload()
        self.assert_conflict(first, self.post(first), "HOLD_OVERLAP")
        self.clock.return_value = hold.processing_deadline_at
        self.assertEqual(self.post(self.payload())[0], 200)

    def test_device_memory_latest_clock_and_duplicate_number(self):
        session = self.session(self.users[0])
        payload = self.payload()
        self.refresh(session[0], payload)
        Device.objects.filter(pk=self.cards[0].pk).update(memory_gb=None)
        status, result = self.post(payload, session)
        self.assertEqual((status, result["reason_code"]), (409, "INSUFFICIENT_MEMORY"))
        for duplicate in (payload, payload | {"device_id": self.cards[1].pk}):
            status, result = self.post(duplicate, session)
            expected = "RESERVATION_REJECTED" if duplicate == payload else "REQUEST_ID_ALREADY_USED"
            self.assertEqual((status, result["code"]), (409, expected))
        self.assertEqual(ScheduledApplication.objects.count(), 1)

        missing = self.payload(device_id=9_000_000)
        status, result = self.post(missing, session)
        self.assertEqual((status, result["reason_code"]), (409, "DEVICE_NOT_FOUND"))
        self.clock.return_value = AT_1540 + timedelta(microseconds=1)
        late = self.payload(device=self.cards[1])
        status, result = self.post(late, session)
        self.assertEqual((status, result["reason_code"]), (409, "START_IN_PAST"))
        self.assertEqual(result["field_errors"], {"start_at": "请重新选择开始时间"})
        self.assertEqual(Reservation.objects.count(), 0)

    def test_invalid_uuid_and_window_fail_before_intake(self):
        session = self.session(self.users[0])
        for value in (None, 42, "bad", "0" * 32):
            status, result = self.post(self.payload(request_id=value), session)
            self.assertEqual((status, result["code"]), (400, "INVALID_INPUT"))
            self.assertIn("request_id", result["field_errors"])
        status, result = self.post(self.payload(start=RECEIVED + timedelta(days=7, microseconds=1)), session)
        self.assertEqual((status, result["field_errors"]), (400, {"start_at": "开始时间超出提前预约窗口"}))
        self.assertEqual(ScheduledApplication.objects.count(), 0)

    def test_used_uuid_precedes_start_validation_and_is_scoped_to_account(self):
        first, second = [self.session(user) for user in self.users]
        payload = self.payload()
        self.assertEqual(self.post(payload, first)[0], 200)
        self.received_clock.return_value = AT_16
        status, response = self.post(payload, first)
        self.assertEqual((status, response["code"]), (200, "RESERVATION_CONFIRMED"))
        other = self.payload(start=AT_16 + timedelta(hours=1), request_id=payload["request_id"])
        self.assertEqual(self.post(other, second)[0], 200)
        self.assertEqual(ScheduledApplication.objects.filter(request_id=payload["request_id"]).count(), 2)

    @override_settings(APPLICATION_ADVANCE_WINDOW=timedelta(days=2), APPLICATION_MAX_DURATION_MINUTES=90)
    def test_search_and_submit_use_shared_configured_limits(self):
        client, headers = self.session(self.users[0])
        latest = RECEIVED + timedelta(days=2)
        for start, duration, notices in (
            (latest, "90", set()),
            (latest + timedelta(microseconds=1), "91", {"DURATION_LIMIT", "ADVANCE_WINDOW"}),
        ):
            with self.subTest(start=start, duration=duration):
                payload = self.payload(start=start, duration=duration)
                filters = {key: value for key, value in payload.items() if key not in {"device_id", "request_id"}}
                search = client.get(SEARCH_PATH, filters)
                self.assertEqual(search.status_code, 200)
                self.assertEqual({notice["code"] for notice in search.json()["notices"]}, notices)
                status, result = self.post(payload, (client, headers))
                if notices:
                    self.assertEqual((status, result["field_errors"]), (400, {
                        "duration_minutes": "申请时长超限", "start_at": "开始时间超出提前预约窗口",
                    }))
                else:
                    self.assertEqual((status, result["code"]), (200, "RESERVATION_CONFIRMED"))

    def test_failure_saving_result_rolls_back_and_releases_later_overlap(self):
        first, second = self.payload(), self.payload()
        sessions = [self.session(user) for user in self.users]
        attempted, later_waiting, release = Event(), Event(), Event()
        original_save = ScheduledApplication.save
        original_wait = reservations.wait_for_earlier_requests

        def fail_final_save(record, *args, **kwargs):
            if str(record.request_id) == first["request_id"] and record.status == ScheduledApplication.Status.CONFIRMED:
                self.assertTrue(Reservation.objects.filter(pk=record.reservation_id).exists())
                attempted.set()
                self.assertTrue(release.wait(8))
                raise DatabaseError("验收：结案写入失败")
            return original_save(record, *args, **kwargs)

        def trace_wait(intake):
            if str(intake.request_id) == second["request_id"]:
                later_waiting.set()
            return original_wait(intake)

        with (
            ThreadPoolExecutor(max_workers=2) as pool,
            patch.object(ScheduledApplication, "save", fail_final_save),
            patch("devices.reservations.wait_for_earlier_requests", side_effect=trace_wait),
            self.assertLogs("devices.reservations", level="ERROR"),
        ):
            early = pool.submit(self.live_post, first, sessions[0])
            try:
                self.assertTrue(attempted.wait(5))
                late = pool.submit(self.live_post, second, sessions[1])
                self.assertTrue(later_waiting.wait(5))
                self.assertFalse(late.done())
                self.assertFalse(Reservation.objects.exists())
            finally:
                release.set()
            status, rejection = early.result(timeout=10)
            self.assertEqual((status, rejection["reason_code"]), (409, "CONFIRMATION_WRITE_FAILED"))
            status, confirmation = late.result(timeout=10)
            self.assertEqual((status, confirmation["code"]), (200, "RESERVATION_CONFIRMED"))
        intake = ScheduledApplication.objects.get(request_id=first["request_id"])
        self.assertEqual(intake.status, ScheduledApplication.Status.REJECTED)
        self.assertIsNone(intake.reservation_id)
        self.assertEqual(intake.result, rejection)
        self.assertEqual(list(Reservation.objects.values_list("pk", flat=True)), [confirmation["reservation"]["id"]])

    def test_database_error_after_commit_preserves_terminal_confirmation(self):
        original = reservations.settle

        def lose_commit_response(intake, memory):
            original(intake, memory)
            raise DatabaseError("验收：提交后连接失效")

        with (
            patch("devices.reservations.settle", side_effect=lose_commit_response),
            self.assertLogs("devices.reservations", level="ERROR"),
        ):
            status, outcome = self.post(self.payload())
        self.assertEqual((status, outcome["code"]), (200, "RESERVATION_CONFIRMED"))
        self.assertEqual(ScheduledApplication.objects.get().result, outcome)
        self.assertEqual(Reservation.objects.count(), 1)

    def test_start_passing_while_postgres_gpu_lock_blocks_recheck(self):
        payload = self.payload()
        session = self.session(self.users[0])
        backend_pid = Queue()
        original = reservations.settle

        def trace_backend(intake, memory):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                backend_pid.put(cursor.fetchone()[0])
            return original(intake, memory)

        with ThreadPoolExecutor(max_workers=1) as pool, patch("devices.reservations.settle", side_effect=trace_backend):
            with transaction.atomic(), connection.cursor() as cursor:
                Device.objects.select_for_update().get(pk=self.cards[0].pk)
                pending = pool.submit(self.live_post, payload, session)
                pid = backend_pid.get(timeout=5)
                deadline = monotonic() + 5
                blocked = False
                while not blocked and monotonic() < deadline:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                    blocked = cursor.fetchone()[0]
                    if not blocked:
                        sleep(0.02)
                self.assertTrue(blocked)
                self.assertFalse(pending.done())
                self.clock.return_value = AT_1540 + timedelta(microseconds=1)
            status, result = pending.result(timeout=10)
        self.assertEqual((status, result["reason_code"]), (409, "START_IN_PAST"))
        self.assertEqual(result["field_errors"], {"start_at": "请重新选择开始时间"})
        self.assertFalse(Reservation.objects.exists())

    def test_later_adjacent_request_can_confirm_while_first_is_paused(self):
        early = self.payload(start=AT_15, duration="40")
        adjacent = self.payload()
        sessions = [self.session(user) for user in self.users]
        paused, release = Event(), Event()
        original = reservations.settle

        def pause_first(intake, memory):
            if str(intake.request_id) == early["request_id"]:
                paused.set()
                self.assertTrue(release.wait(8))
            return original(intake, memory)

        with ThreadPoolExecutor(max_workers=2) as pool, patch("devices.reservations.settle", side_effect=pause_first):
            first = pool.submit(self.live_post, early, sessions[0])
            try:
                self.assertTrue(paused.wait(5))
                second = pool.submit(self.live_post, adjacent, sessions[1])
                late_status, late_result = second.result(timeout=5)
                self.assertEqual((late_status, late_result["sequence"]), (200, 2))
                self.assertFalse(first.done())
                self.assertEqual(ScheduledApplication.objects.get(sequence=1).status, "PROCESSING")
            finally:
                release.set()
            early_status, early_result = first.result(timeout=10)
        self.assertEqual((early_status, early_result["sequence"]), (200, 1))
        self.assertEqual(early_result["reservation"]["end_at"], late_result["reservation"]["start_at"])
        self.assertEqual(Reservation.objects.count(), 2)

    def auxiliary_snapshot(self):
        return {model.__name__: list(model.objects.order_by("pk").values()) for model in (DeviceWait, ClaimHold, DeviceUse)}

    def test_30_live_http_races_preserve_order_and_refresh(self):
        DeviceWait.objects.create(device=self.cards[0], user=self.users[0])
        self.hold(start_at=RECEIVED, end_at=AT_15)
        sessions = [self.session(user) for user in self.users]
        baseline = self.auxiliary_snapshot()
        rounds = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            for idx in range(30):
                ScheduledApplication.objects.all().delete()
                Reservation.objects.all().delete()
                payloads = [self.payload(start=AT_15, duration="60"), self.payload()]
                first_index = idx % 2
                first_id = payloads[first_index]["request_id"]
                ready = Barrier(3, timeout=5)
                first_arrived = Event()
                later_waiting = Event()
                release_first = Event()
                backend_pids = {}
                arrival_order = {}
                original_record = reservations.record_intake
                original_wait = reservations.wait_for_earlier_requests
                original_settle = reservations.settle

                def trace_intake(application, payload):
                    arrival_order[payload["request_id"]] = monotonic_ns()
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_backend_pid()")
                        backend_pids[payload["request_id"]] = cursor.fetchone()[0]
                    if payload["request_id"] == first_id:
                        first_arrived.set()
                    return original_record(application, payload)

                def trace_wait(intake):
                    if str(intake.request_id) != first_id:
                        later_waiting.set()
                    return original_wait(intake)

                def hold_first_settle(intake, memory):
                    if str(intake.request_id) == first_id:
                        self.assertTrue(release_first.wait(5))
                    return original_settle(intake, memory)

                def send(i):
                    ready.wait()
                    if i != first_index:
                        self.assertTrue(first_arrived.wait(5))
                    return self.live_post(payloads[i], sessions[i])

                with (
                    patch("devices.reservations.record_intake", side_effect=trace_intake),
                    patch("devices.reservations.wait_for_earlier_requests", side_effect=trace_wait),
                    patch("devices.reservations.settle", side_effect=hold_first_settle),
                ):
                    pending = [pool.submit(send, i) for i in range(2)]
                    receipt_fields = ("request_id", "sequence", "account_id", "received_at", "status", "decided_at",
                                      "reservation_id", "start_at", "end_at")
                    try:
                        ready.wait()
                        self.assertTrue(later_waiting.wait(5))
                        overlap_observed_ns = monotonic_ns()
                        in_flight = list(ScheduledApplication.objects.order_by("sequence").values(*receipt_fields))
                        self.assertEqual([row["status"] for row in in_flight], ["PROCESSING", "PROCESSING"])
                        self.assertFalse(Reservation.objects.exists())
                        self.assertTrue(all(not future.done() for future in pending))
                    finally:
                        release_first.set()
                    outcomes = [future.result(timeout=12) for future in pending]

                winner = first_index
                loser = 1 - winner
                before, after = baseline, self.auxiliary_snapshot()
                self.assertEqual(before, after)
                self.assertEqual(len(set(backend_pids.values())), 2)
                self.assertEqual(Reservation.objects.count(), 1)
                confirmed = outcomes[winner][1]
                self.assertEqual((outcomes[winner][0], confirmed["code"], confirmed["sequence"]),
                                 (200, "RESERVATION_CONFIRMED", 1))
                rejected = self.assert_conflict(payloads[loser], outcomes[loser], "RESERVATION_OVERLAP")
                self.assertEqual(rejected["sequence"], 2)
                settled = list(ScheduledApplication.objects.order_by("sequence").values(*receipt_fields))
                committed = Reservation.objects.get()
                self.assertEqual(ScheduledApplication.objects.get(request_id=first_id).result, confirmed)
                self.assertEqual((committed.pk, committed.start_at.isoformat(), committed.end_at.isoformat()), (
                    confirmed["reservation"]["id"], confirmed["reservation"]["start_at"],
                    confirmed["reservation"]["end_at"],
                ))
                refreshed = self.refresh(sessions[loser][0], payloads[loser])
                self.assertEqual(refreshed["status"], "CONFLICT")
                self.assertEqual([entry["code"] for entry in refreshed["reasons"]], ["RESERVATION_OVERLAP"])
                self.assertEqual([entry["overlap"] for entry in refreshed["reasons"]],
                                 [entry["overlap"] for entry in rejected["conflicts"]])
                rounds.append({
                    "round": idx + 1, "first_to_intake": first_id, "backend_pids": backend_pids,
                    "intake_monotonic_ns": arrival_order, "in_flight_observed_monotonic_ns": overlap_observed_ns,
                    "in_flight": in_flight, "settled": settled,
                    "reservation": {"id": committed.pk, "start_at": committed.start_at, "end_at": committed.end_at},
                    "payloads": payloads, "confirmed": confirmed, "rejected": rejected, "refreshed": refreshed,
                    "snapshot_unchanged": before == after, "before": before, "after": after,
                })
        if path := os.getenv("STORY22_CONCURRENCY_EVIDENCE"):
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database(), current_setting('server_version')")
                db_name, db_version = cursor.fetchone()
            Path(path).write_text(json.dumps(
                {"database": db_name, "postgresql": db_version, "rounds": rounds},
                ensure_ascii=False, indent=2, cls=DjangoJSONEncoder,
            ) + "\n", encoding="utf-8")

    def test_slow_first_intake_and_recheck_keep_later_overlap_waiting(self):
        self.exercise_waiting_overlap(change="maintenance")

    def test_later_overlap_rechecks_clock_after_waiting(self):
        self.exercise_waiting_overlap(change="clock")

    def exercise_waiting_overlap(self, change):
        first, second = self.payload(start=AT_15, duration="20"), self.payload(start=AT_15 + timedelta(minutes=15))
        sessions = [self.session(user) for user in self.users]
        intake_started, release_intake = Event(), Event()
        recheck_started, release_recheck, later_waiting = Event(), Event(), Event()
        original_record = reservations.record_intake
        original_settle = reservations.settle
        original_wait = reservations.wait_for_earlier_requests

        def delay_intake(application, payload):
            if payload == first:
                intake_started.set()
                self.assertTrue(release_intake.wait(8))
            return original_record(application, payload)

        def delay_recheck(intake, memory):
            if str(intake.request_id) == first["request_id"]:
                recheck_started.set()
                self.assertTrue(release_recheck.wait(8))
            return original_settle(intake, memory)

        def trace_wait(intake):
            if str(intake.request_id) == second["request_id"]:
                later_waiting.set()
            return original_wait(intake)

        with (
            ThreadPoolExecutor(max_workers=2) as pool,
            patch("devices.reservations.record_intake", side_effect=delay_intake),
            patch("devices.reservations.settle", side_effect=delay_recheck),
            patch("devices.reservations.wait_for_earlier_requests", side_effect=trace_wait),
        ):
            early = pool.submit(self.live_post, first, sessions[0])
            try:
                self.assertTrue(intake_started.wait(5))
                late = pool.submit(self.live_post, second, sessions[1])
                with reservations._progress:
                    self.assertTrue(reservations._progress.wait_for(
                        lambda: len(reservations._intake_by_device.get(self.cards[0].pk, ())) == 2,
                        timeout=3,
                    ))
                self.assertFalse(ScheduledApplication.objects.exists())
                release_intake.set()
                self.assertTrue(recheck_started.wait(5))
                self.assertTrue(later_waiting.wait(5))
                self.assertFalse(late.done())
                self.assertEqual(list(ScheduledApplication.objects.order_by("sequence").values_list("status", flat=True)),
                                 ["PROCESSING", "PROCESSING"])
                self.assertEqual(Reservation.objects.count(), 0)
                if change == "maintenance":
                    DeviceIssue.objects.create(
                        device=self.cards[0], start_at=AT_15, end_at=AT_15 + timedelta(minutes=15),
                    )
                    expected = "MAINTENANCE"
                else:
                    self.clock.return_value = AT_15 + timedelta(minutes=16)
                    expected = "START_IN_PAST"
            finally:
                release_intake.set()
                release_recheck.set()
            self.assertEqual(early.result(timeout=10)[1]["reason_code"], expected)
            later_result = late.result(timeout=10)[1]
            if change == "maintenance":
                self.assertEqual(later_result["code"], "RESERVATION_CONFIRMED")
            else:
                self.assertEqual(later_result["reason_code"], "START_IN_PAST")

    def test_same_account_concurrent_cross_card_confirms_once(self):
        sessions = [self.session(self.users[0]) for _ in range(2)]
        payloads = [self.payload(device=card) for card in self.cards]
        ready = Barrier(2, timeout=5)
        original_settle = reservations.settle

        def concurrent_settle(intake, memory):
            ready.wait()
            return original_settle(intake, memory)

        with ThreadPoolExecutor(max_workers=2) as pool, patch(
            "devices.reservations.settle", side_effect=concurrent_settle,
        ):
            pending = [pool.submit(self.live_post, payload, session) for payload, session in zip(payloads, sessions)]
            outcomes = [future.result(timeout=12) for future in pending]
        self.assertEqual(sorted(status for status, _ in outcomes), [200, 409])
        for payload, outcome in zip(payloads, outcomes):
            if outcome[0] == 409:
                self.assert_conflict(payload, outcome, "OWN_RESERVATION_OVERLAP", end=AT_1540 + timedelta(minutes=30))
        self.assertEqual(Reservation.objects.count(), 1)
