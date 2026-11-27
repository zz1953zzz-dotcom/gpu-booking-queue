from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from queue import Queue
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, connection, connections, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TransactionTestCase, override_settings

from . import cancellations
from .models import (
    ClaimHold,
    Device,
    DeviceIssue,
    DeviceUse,
    DeviceWait,
    Reservation,
    ReservationCancellationMatch,
    ScheduledApplication,
    Server,
)


NOON = datetime(2026, 12, 31, 4, tzinfo=UTC)
START = NOON + timedelta(hours=2)
END = START + timedelta(hours=2)
RESERVATIONS = "/api/reservations/"
APPLICATIONS = "/api/applications/"


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ReservationCancellationTests(TransactionTestCase):
    def setUp(self):
        member = Group.objects.create(name="member")
        admin = Group.objects.create(name="admin")
        self.owner = self.account("owner", member, admin)
        self.other = self.account("other", member)
        self.admin = self.account("admin", admin)
        self.server = Server.objects.create(name="服务器 A")
        self.card = self.device("GPU-A")
        self.clock = self.enterContext(patch("devices.cancellations.now", return_value=NOON))
        self.list_clock = self.enterContext(patch("devices.views.now", return_value=NOON))
        self.enterContext(patch("devices.reservations.now", return_value=NOON))
        self.search_clock = self.enterContext(patch("devices.search.now", return_value=NOON))
        self.session = self.login(self.owner)

    def account(self, username, *groups):
        user = get_user_model().objects.create_user(username, password="story25-test")
        user.groups.add(*groups)
        return user

    def login(self, user, client=None):
        client = client if client is not None else Client(enforce_csrf_checks=True)
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        response = client.post("/api/auth/login/", {"username": user.username, "password": "story25-test"},
                               content_type="application/json", headers={"X-CSRFToken": csrf})
        self.assertEqual(response.status_code, 200)
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        return client, {"X-CSRFToken": csrf, "X-Application-Account": str(user.pk)}

    def device(self, identifier):
        return Device.objects.create(server=self.server, gpu_identifier=identifier, memory_gb=24)

    def original(self, **fields):
        return Reservation.objects.create(**({
            "device": self.card, "user": self.owner, "start_at": START, "end_at": END, "min_memory_gb": "16",
        } | fields))

    def cancel(self, reservation, session=None, *, version=1):
        client, headers = session or self.session
        response = client.post(f"{RESERVATIONS}{reservation.pk}/cancel/", {"version": version},
                               content_type="application/json", headers=headers)
        return response.status_code, response.json()

    def list_record(self, reservation_id):
        items = self.session[0].get(RESERVATIONS, headers=self.session[1]).json()["reservations"]
        return next(item for item in items if item["id"] == reservation_id)

    def card_reasons(self):
        result = self.session[0].get("/api/devices/search/", {
            "min_memory_gb": "16", "start_mode": "scheduled", "start_at": START.isoformat(),
            "duration_minutes": "120",
        }).json()
        card = next(item for item in result["matches"] if item["id"] == self.card.pk)
        return [reason["code"] for reason in card["availability"]["reasons"]]

    def assert_denied(self, reservation, status, code, session=None, *, version=1):
        actual_status, result = self.cancel(reservation, session, version=version)
        self.assertEqual((actual_status, result["code"]), (status, code), result)
        return result

    def test_starts_and_finishes_are_independent_from_editing(self):
        original_end = END - timedelta(microseconds=1)
        grace_end = START + settings.RESERVATION_START_GRACE
        for index, checked_at in enumerate((NOON, START, START + timedelta(minutes=5),
                                            grace_end - timedelta(microseconds=1), original_end)):
            with self.subTest(checked_at=checked_at):
                original = self.original(device=self.device(f"时间-{index}"))
                if checked_at == original_end:
                    DeviceIssue.objects.create(device=original.device, kind=DeviceIssue.Kind.FAULT, start_at=START)
                self.clock.return_value = checked_at
                self.list_clock.return_value = checked_at
                listed = self.list_record(original.pk)
                self.assertEqual((listed["can_cancel"], listed["can_edit"], listed["cancelled_at"]),
                                 (True, checked_at < START, None))
                code, result = self.cancel(original)
                self.assertEqual((code, result["code"]), (200, "RESERVATION_CANCELLED"))
                record = result["reservation"]
                self.assertEqual(record, self.list_record(original.pk))
                self.assertEqual((record["id"], record["device_id"], record["start_at"], record["end_at"]),
                                 (original.pk, original.device_id, START.isoformat(), END.isoformat()))
                self.assertEqual((record["status"], record["version"], record["cancelled_at"]),
                                 ("CANCELLED", 2, checked_at.isoformat()))
                self.assertFalse(record["can_cancel"])
                self.assertFalse(record["can_edit"])
                if checked_at == original_end:
                    self.assertFalse(ReservationCancellationMatch.objects.filter(reservation=original).exists())
        expired = self.original()
        self.clock.return_value = END
        self.list_clock.return_value = END
        self.assert_denied(expired, 409, "RESERVATION_EXPIRED")
        self.assertFalse(self.list_record(expired.pk)["can_cancel"])
        self.assertFalse(ReservationCancellationMatch.objects.filter(reservation=expired).exists())

    def test_search_receipt_and_matching_handoff_follow_committed_state(self):
        client, headers = self.session
        payload = {
            "request_id": str(uuid4()), "start_mode": "scheduled", "device_id": self.card.pk,
            "start_at": START.isoformat(), "duration_minutes": "120", "min_memory_gb": "16",
        }
        created = client.post(APPLICATIONS, payload, content_type="application/json", headers=headers)
        self.assertEqual(created.status_code, 200)
        reservation = Reservation.objects.get(pk=created.json()["reservation"]["id"])
        receipt = ScheduledApplication.objects.values().get(reservation=reservation)
        next_period = self.original(user=self.other, start_at=START + timedelta(minutes=40))
        candidate = DeviceWait.objects.create(device=self.card, user=self.other, registered_at=NOON,
                                              sequence=1, duration_minutes=30)
        self.assertEqual(settings.CLAIM_WINDOW + timedelta(minutes=candidate.duration_minutes),
                         next_period.start_at - START)
        self.search_clock.return_value = START

        # 查卡探针只覆盖取消后空出的 40 分钟。
        def released_window_reasons():
            result = client.get("/api/devices/search/", {
                "min_memory_gb": "16", "start_mode": "now", "duration_minutes": "40",
            }).json()
            return [reason["code"] for reason in result["matches"][0]["availability"]["reasons"]]

        self.clock.return_value = START
        self.assertEqual(released_window_reasons(), ["RESERVATION_OVERLAP"])
        first = self.cancel(reservation)
        self.assertEqual(first[0], 200)
        self.assertEqual(released_window_reasons(), [])
        self.assertEqual(ScheduledApplication.objects.values().get(reservation=reservation), receipt)
        self.assertEqual(ReservationCancellationMatch.objects.get(reservation=reservation).created_at, START)
        self.assertFalse(ClaimHold.objects.exists())
        candidate.refresh_from_db()
        self.assertEqual(candidate.status, DeviceWait.Status.WAITING)

        self.clock.return_value = END
        Server.objects.filter(pk=self.server.pk).update(name="服务器改名")
        self.assertEqual(self.cancel(reservation), first)
        self.assertEqual(self.cancel(reservation, version=2), first)
        self.assertEqual(self.list_record(reservation.pk), first[1]["reservation"])
        self.assertEqual(ReservationCancellationMatch.objects.filter(reservation=reservation).count(), 1)

    def test_each_handoff_barrier_skips_matching_and_still_cancels(self):
        for blocker in ("unreleased", "verification", "fault", "active_maintenance"):
            with self.subTest(blocker=blocker):
                card = self.device(blocker)
                reservation = self.original(device=card)
                candidate = DeviceWait.objects.create(device=card, user=self.other, registered_at=NOON,
                                                      sequence=1, duration_minutes=30)
                if blocker in ("unreleased", "verification"):
                    pending = blocker == "verification"
                    DeviceUse.objects.create(
                        device=card, user=self.other, start_at=NOON - timedelta(hours=2), end_at=NOON,
                        estimated_end_at=NOON, estimate_updated_at=NOON - timedelta(hours=1),
                        released_at=NOON if pending else None, release_pending_verification=pending,
                    )
                else:
                    DeviceIssue.objects.create(
                        device=card, start_at=NOON,
                        kind=DeviceIssue.Kind.FAULT if blocker == "fault" else DeviceIssue.Kind.MAINTENANCE,
                        end_at=None if blocker == "fault" else START,
                    )
                self.assertEqual(self.cancel(reservation)[0], 200)
                self.assertFalse(ReservationCancellationMatch.objects.filter(reservation=reservation).exists())
                candidate.refresh_from_db()
                self.assertEqual(candidate.status, DeviceWait.Status.WAITING)
        self.assertFalse(ClaimHold.objects.exists())

    def test_completed_handoff_and_future_or_inactive_maintenance_allow_matching(self):
        reservation = self.original()
        DeviceUse.objects.create(device=self.card, user=self.other, start_at=NOON - timedelta(hours=1),
                                 end_at=NOON, released_at=NOON)
        DeviceIssue.objects.create(device=self.card, start_at=START, end_at=END)
        DeviceIssue.objects.create(device=self.card, start_at=NOON, end_at=START, status=DeviceIssue.Status.INACTIVE)
        DeviceIssue.objects.create(device=self.card, start_at=NOON - timedelta(hours=1), end_at=NOON)
        self.assertEqual(self.cancel(reservation)[0], 200)
        self.assertTrue(ReservationCancellationMatch.objects.filter(reservation=reservation).exists())

    def test_real_sessions_require_owner_member_role_and_csrf(self):
        original = self.original()
        before = Reservation.objects.values().get(pk=original.pk)
        other = self.login(self.other)
        for _ in range(3):
            self.assert_denied(original, 404, "RESERVATION_NOT_FOUND", other)
            self.assertEqual(Reservation.objects.values().get(pk=original.pk), before)
            self.assertFalse(ReservationCancellationMatch.objects.exists())
        self.assert_denied(original, 403, "FORBIDDEN", self.login(self.admin))
        self.assert_denied(original, 403, "CSRF_FAILED",
                           (self.session[0], {"X-Application-Account": str(self.owner.pk)}))
        switched, current_headers = self.login(self.other, client=self.session[0])
        old_form = current_headers | {"X-Application-Account": str(self.owner.pk)}
        self.assert_denied(original, 409, "SESSION_CHANGED", (switched, old_form))
        self.assertEqual(Reservation.objects.values().get(pk=original.pk), before)
        self.assertFalse(ReservationCancellationMatch.objects.exists())
        self.assertEqual(self.cancel(original, self.login(self.owner))[0], 200)

    def test_closed_invalid_version_and_real_move_leave_original_state_untouched(self):
        closed = self.original(status=Reservation.Status.CLOSED)
        self.assert_denied(closed, 409, "RESERVATION_NOT_CANCELLABLE")
        original = self.original()
        for version in (0, True, "1", None):
            self.assert_denied(original, 400, "INVALID_INPUT", version=version)
        target = self.device("GPU-B")
        client, headers = self.session
        moved = client.patch(f"{RESERVATIONS}{original.pk}/", {
            "request_id": str(uuid4()), "version": 1, "device_id": target.pk,
            "start_at": (START + timedelta(minutes=15)).isoformat(), "duration_minutes": "60",
        }, content_type="application/json", headers=headers)
        self.assertEqual(moved.status_code, 200)
        self.assert_denied(original, 409, "STALE_RESERVATION")
        self.assertEqual(self.list_record(original.pk), moved.json()["reservation"])
        self.assertFalse(ReservationCancellationMatch.objects.exists())
        first = self.cancel(original, version=2)
        self.assertEqual(first[0], 200)
        self.assert_denied(original, 409, "STALE_RESERVATION")
        self.assertEqual(self.cancel(original, version=2), first)
        self.assertEqual(ReservationCancellationMatch.objects.get(reservation=original).reservation.device_id, target.pk)

    def test_cancelled_period_can_be_confirmed_by_a_new_application(self):
        original = self.original()
        client, headers = self.login(self.other)
        payload = {"start_mode": "scheduled", "device_id": self.card.pk, "start_at": START.isoformat(),
                   "duration_minutes": "120", "min_memory_gb": "16"}
        rejected = client.post(APPLICATIONS, payload | {"request_id": str(uuid4())},
                               content_type="application/json", headers=headers)
        self.assertEqual((rejected.status_code, rejected.json()["reason_code"]), (409, "RESERVATION_OVERLAP"))
        self.assertEqual(self.cancel(original)[0], 200)
        confirmed = client.post(APPLICATIONS, payload | {"request_id": str(uuid4())},
                                content_type="application/json", headers=headers)
        self.assertEqual((confirmed.status_code, confirmed.json()["code"]), (200, "RESERVATION_CONFIRMED"))
        active = Reservation.objects.get(device=self.card, status=Reservation.Status.CONFIRMED)
        self.assertEqual((active.user_id, active.start_at, active.end_at), (self.other.pk, START, END))

    def test_matching_write_failure_rolls_back_cancellation(self):
        original = self.original()
        before = Reservation.objects.values().get(pk=original.pk)
        with patch.object(ReservationCancellationMatch.objects, "create", side_effect=DatabaseError("模拟写入故障")):
            with self.assertRaises(DatabaseError):
                self.cancel(original)
        self.assertEqual(Reservation.objects.values().get(pk=original.pk), before)
        self.assertEqual(self.card_reasons(), ["RESERVATION_OVERLAP"])
        self.assertEqual(self.cancel(original)[0], 200)
        self.assertEqual(ReservationCancellationMatch.objects.filter(reservation=original).count(), 1)

    @staticmethod
    def backend_pid():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            return cursor.fetchone()[0]

    @classmethod
    def worker(cls, pid_channel, action, *args):
        try:
            pid_channel.put(cls.backend_pid())
            return action(*args)
        finally:
            connections.close_all()

    def wait_for_lock(self, waiter, holder=None):
        self.assertNotEqual(waiter, holder)
        until = monotonic() + 10
        with connection.cursor() as cursor:
            while monotonic() < until:
                cursor.execute("SELECT COALESCE(%s::int = ANY(blockers), cardinality(blockers) > 0) "
                               "FROM (SELECT pg_blocking_pids(%s) AS blockers) state",
                               [holder, waiter])
                if cursor.fetchone()[0]:
                    return
                sleep(0.01)
        self.fail("未观测到两个独立 PostgreSQL 连接之间的行锁等待")

    def lock_original(self, original):
        cancellations.lock_devices([original.device_id])
        get_user_model().objects.select_for_update(no_key=True).get(pk=self.owner.pk)
        return Reservation.objects.select_for_update(no_key=True).get(pk=original.pk)

    def confirm_start(self, original):
        with transaction.atomic():
            locked = self.lock_original(original)
            if locked.status != Reservation.Status.CONFIRMED or locked.started_at is not None:
                return None
            locked.started_at = START
            locked.version += 1
            locked.save(update_fields=["started_at", "version"])
            return DeviceUse.objects.create(device_id=locked.device_id, user_id=locked.user_id,
                                            start_at=START, end_at=END)

    def test_cancel_wins_and_match_is_visible_only_after_commit(self):
        original = self.original()
        self.clock.return_value = START
        written, release = Event(), Event()
        create_match = ReservationCancellationMatch.objects.create

        def pause_after_match(*args, **kwargs):
            match = create_match(*args, **kwargs)
            written.set()
            if not release.wait(10):
                raise TimeoutError("等待取消事务提交超时")
            return match

        with (ThreadPoolExecutor(max_workers=2) as threads,
              patch.object(ReservationCancellationMatch.objects, "create", side_effect=pause_after_match)):
            cancel_pid, start_pid = Queue(), Queue()
            cancel = threads.submit(self.worker, cancel_pid, self.cancel, original)
            try:
                self.assertTrue(written.wait(10))
                start = threads.submit(self.worker, start_pid, self.confirm_start, original)
                self.wait_for_lock(start_pid.get(timeout=10), cancel_pid.get(timeout=10))
                self.assertEqual(self.card_reasons(), ["RESERVATION_OVERLAP"])
                self.assertFalse(ReservationCancellationMatch.objects.filter(reservation=original).exists())
            finally:
                release.set()
            self.assertEqual(cancel.result(10)[0], 200)
            self.assertIsNone(start.result(10))

        self.assertEqual(self.card_reasons(), [])
        self.assertEqual(ReservationCancellationMatch.objects.filter(reservation=original).count(), 1)
        self.assertFalse(DeviceUse.objects.exists())

    def test_start_wins_with_one_active_usage_and_release_instruction(self):
        original = self.original()
        self.clock.return_value = START
        with ThreadPoolExecutor(max_workers=1) as threads:
            with transaction.atomic():
                started = self.confirm_start(original)
                self.assertIsNotNone(started)
                cancel_pid = Queue()
                cancel = threads.submit(self.worker, cancel_pid, self.cancel, original)
                self.wait_for_lock(cancel_pid.get(timeout=10), self.backend_pid())
            status, result = cancel.result(10)
        self.assertEqual((status, result["code"]), (409, "RESERVATION_ALREADY_STARTED"))
        self.assertIn("通过『结束使用』登记释放", result["message"])
        self.assertEqual(DeviceUse.objects.filter(device=self.card, released_at__isnull=True).count(), 1)
        self.assertFalse(ReservationCancellationMatch.objects.exists())
        original.refresh_from_db()
        self.assertEqual((original.status, original.started_at, original.cancelled_at), ("CONFIRMED", START, None))

    def test_duplicate_cancel_waits_for_gpu_before_account_and_replays_once(self):
        original = self.original()
        repeat_session = self.login(self.owner)

        def lock_account_without_waiting():
            with transaction.atomic():
                row = get_user_model().objects.select_for_update(no_key=True, nowait=True).get(pk=self.owner.pk)
                return row.pk

        with ThreadPoolExecutor(max_workers=3) as threads:
            with transaction.atomic():
                cancellations.lock_devices([self.card.pk])
                first_pid, repeat_pid = Queue(), Queue()
                first = threads.submit(self.worker, first_pid, self.cancel, original)
                self.wait_for_lock(first_pid.get(timeout=10), self.backend_pid())
                repeat = threads.submit(self.worker, repeat_pid, self.cancel, original, repeat_session)
                self.wait_for_lock(repeat_pid.get(timeout=10))
                probe = threads.submit(self.worker, Queue(), lock_account_without_waiting)
                self.assertEqual(probe.result(10), self.owner.pk)
            first_result = first.result(10)
            self.assertEqual((first_result[0], first_result[1]["code"]), (200, "RESERVATION_CANCELLED"))
            self.assertEqual(repeat.result(10), first_result)
        original.refresh_from_db()
        self.assertEqual(original.version, 2)
        self.assertEqual(ReservationCancellationMatch.objects.filter(reservation=original).count(), 1)

    def test_clock_is_sampled_after_the_request_waits_for_the_lock(self):
        original = self.original()
        self.clock.return_value = END - timedelta(microseconds=1)
        with ThreadPoolExecutor(max_workers=1) as threads:
            with transaction.atomic():
                self.lock_original(original)
                cancel_pid = Queue()
                cancel = threads.submit(self.worker, cancel_pid, self.cancel, original)
                self.wait_for_lock(cancel_pid.get(timeout=10), self.backend_pid())
                self.clock.assert_not_called()
                self.clock.return_value = END
            status, result = cancel.result(10)
        self.assertEqual((status, result["code"]), (409, "RESERVATION_EXPIRED"))
        self.clock.assert_called_once()
        self.assertTrue(Reservation.objects.filter(pk=original.pk, status="CONFIRMED", version=1).exists())
        self.assertFalse(ReservationCancellationMatch.objects.exists())

    def test_move_during_lock_wait_retries_under_new_gpu_lock(self):
        original = self.original()
        target = self.device("GPU-B")
        lock_devices = cancellations.lock_devices
        with (ThreadPoolExecutor(max_workers=1) as threads,
              patch("devices.cancellations.lock_devices", wraps=lock_devices) as cancel_locks):
            with transaction.atomic():
                lock_devices([self.card.pk, target.pk])
                locked = self.lock_original(original)
                cancel_locks.reset_mock()
                cancel_pid = Queue()
                cancel = threads.submit(self.worker, cancel_pid, self.cancel, original)
                self.wait_for_lock(cancel_pid.get(timeout=10), self.backend_pid())
                locked.device = target
                locked.version += 1
                locked.save(update_fields=["device", "version"])
            status, result = cancel.result(10)
        self.assertEqual((status, result["code"]), (409, "STALE_RESERVATION"))
        self.assertEqual([attempt.args[0] for attempt in cancel_locks.call_args_list], [[self.card.pk], [target.pk]])
        self.assertFalse(ReservationCancellationMatch.objects.exists())

    def test_migration_reverse_protects_committed_cancellation(self):
        original = self.original()
        self.assertEqual(self.cancel(original)[0], 200)
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes("devices")
        try:
            with self.assertRaisesMessage(IrreversibleError, "已有预约取消记录"):
                executor.migrate([("devices", "0006_reservation_change")])
        finally:
            MigrationExecutor(connection).migrate(latest)
        self.assertEqual(self.list_record(original.pk)["status"], "CANCELLED")
        self.assertTrue(ReservationCancellationMatch.objects.filter(reservation=original).exists())
