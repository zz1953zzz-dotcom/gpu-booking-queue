from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from queue import Queue
from threading import Barrier
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TransactionTestCase

from . import uses
from .models import (
    ClaimHold, Device, DeviceIssue, DeviceUse, DeviceUseReleaseMatch, DeviceWait, Reservation, Server,
)


def at(hour, minute=0):
    return datetime(2026, 12, 31, hour, minute, tzinfo=UTC)


class DeviceUseTests(TransactionTestCase):
    def setUp(self):
        members = Group.objects.create(name="member")
        administrators = Group.objects.create(name="admin")
        users = get_user_model().objects
        self.owner = users.create_user("owner")
        self.owner.groups.add(members, administrators)
        self.other = users.create_user("other")
        self.other.groups.add(members)
        self.admin = users.create_user("admin")
        self.admin.groups.add(administrators)
        self.server = Server.objects.create(name="用卡测试")
        self.card = self.device("A")
        self.clock = at(15, 10)
        for target in ("devices.uses.now", "devices.search.now", "devices.views.now", "devices.reservations.now"):
            self.enterContext(patch(target, side_effect=lambda: self.clock))
        self.client, self.headers = self.session(self.owner)

    def device(self, identifier):
        return Device.objects.create(server=self.server, gpu_identifier=identifier, memory_gb=24)

    def session(self, account):
        client = Client(enforce_csrf_checks=True)
        client.force_login(account)
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        return client, {"X-CSRFToken": csrf, "X-Application-Account": str(account.pk)}

    def record(self, **fields):
        return DeviceUse.objects.create(**({
            "device": self.card, "user": self.owner, "start_at": at(14, 10), "end_at": at(16),
        } | fields))

    def use_list(self, client=None):
        response = (client or self.client).get("/api/uses/")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["uses"]

    def estimate(self, usage, value, *, client=None, headers=None):
        return (client or self.client).patch(
            f"/api/uses/{usage.pk}/estimate/", {"estimated_end_at": value}, content_type="application/json",
            headers=self.headers if headers is None else headers,
        )

    def release(self, usage, *, client=None, headers=None):
        return (client or self.client).post(
            f"/api/uses/{usage.pk}/release/", {}, content_type="application/json",
            headers=self.headers if headers is None else headers,
        )

    def query_card(self, device=None, duration=60):
        reply = self.client.get("/api/devices/search/", {
            "min_memory_gb": "16", "start_mode": "now", "duration_minutes": str(duration),
        })
        self.assertEqual(reply.status_code, 200, reply.content)
        return next(row["availability"] for row in reply.json()["matches"] if row["id"] == (device or self.card).pk)

    def test_estimate_empty_updated_and_cleared_preserves_period_and_quota(self):
        """AC-2.7-01、02、03、11"""
        for index, old_estimate in enumerate((None, at(15, 40))):
            with self.subTest(old_estimate=old_estimate):
                device = self.device(f"Estimate-{index}")
                reservation = Reservation.objects.create(
                    device=device, user=self.owner, status="STARTED", start_at=at(14), end_at=at(16),
                    started_at=at(14, 10),
                )
                usage = self.record(
                    device=device, reservation=reservation, estimated_end_at=old_estimate,
                    estimate_updated_at=at(14, 30) if old_estimate else None,
                )
                if old_estimate is None:
                    missing = next(reason for reason in self.query_card(device)["reasons"]
                                   if reason["code"] == "ESTIMATE_MISSING")
                    self.assertEqual((missing["message"], missing["estimated_end_at"]), ("未填写，需联系确认", None))
                before = next(row for row in self.use_list() if row["id"] == usage.pk)
                self.assertEqual(before["remaining_extension_minutes"], 360)
                response = self.estimate(usage, at(16, 20).isoformat())
                self.assertEqual(response.status_code, 200, response.content)
                result = response.json()
                self.assertEqual(result["code"], "USE_ESTIMATE_UPDATED")
                updated = result["usage"]
                self.assertEqual(updated, before | {
                    "estimated_end_at": at(16, 20).isoformat(), "estimate_updated_at": self.clock.isoformat(),
                })
                self.assertEqual(updated, next(row for row in self.use_list() if row["id"] == usage.pk))
                group = next(reason for reason in self.query_card(device)["reasons"] if reason["code"] == "USE_OVERLAP")
                self.assertEqual((group["estimated_end_at"], group["estimate_updated_at"], group["period"]["end_at"]),
                                 (at(16, 20).isoformat(), self.clock.isoformat(), at(16).isoformat()))

                self.clock = at(15, 11)
                cleared = self.estimate(usage, None)
                self.assertEqual(cleared.status_code, 200, cleared.content)
                self.assertEqual(cleared.json()["usage"], updated | {
                    "estimated_end_at": None, "estimate_updated_at": self.clock.isoformat(),
                })
                reservation.refresh_from_db()
                self.assertEqual((reservation.start_at, reservation.end_at), (at(14), at(16)))
                self.clock = at(15, 10)

    def test_release_exact_time_replays_and_search_keeps_next_reservation(self):
        """AC-2.7-06、09、12"""
        usage = self.record(estimated_end_at=at(15, 30), estimate_updated_at=at(15, 10))
        future = Reservation.objects.create(device=self.card, user=self.other, start_at=at(16), end_at=at(17))
        self.clock = at(15, 30)
        self.assertIsNone(self.query_card()["handoff_window"])
        first = self.release(usage)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json()["code"], "USE_RELEASED")
        event = DeviceUseReleaseMatch.objects.get(usage=usage)
        self.assertEqual((event.created_at, event.ready_at), (self.clock, self.clock))
        self.assertEqual(first.json()["usage"], self.use_list()[0])
        self.assertEqual((first.json()["usage"]["released_at"], first.json()["usage"]["release_event_id"]),
                         (self.clock.isoformat(), event.pk))
        availability = self.query_card()
        self.assertEqual(availability["handoff_window"], {
            "start_at": at(15, 30).isoformat(), "end_at": at(16).isoformat(),
        })
        self.assertEqual([(reason["code"], reason["reservation_id"]) for reason in availability["reasons"]],
                         [("RESERVATION_OVERLAP", future.pk)])
        self.clock = at(15, 31)
        self.assertEqual(self.release(usage).json(), first.json())
        self.assertEqual(DeviceUseReleaseMatch.objects.filter(usage=usage).count(), 1)
        self.assertFalse(ClaimHold.objects.exists())
        usage.refresh_from_db()
        self.assertEqual((usage.released_at, usage.end_at, usage.estimated_end_at), (at(15, 30), at(16), at(15, 30)))
        self.assertEqual(self.estimate(usage, None).json()["code"], "USE_NOT_ACTIVE")

    def test_release_preserves_linked_reservation(self):
        """AC-2.7-04"""
        reservation = Reservation.objects.create(
            device=self.card, user=self.owner, status="STARTED", start_at=at(14), end_at=at(16),
            started_at=at(14, 10),
        )
        usage = self.record(reservation=reservation)
        before = Reservation.objects.values().get(pk=reservation.pk)
        self.clock = at(15, 35)
        result = self.release(usage).json()
        self.assertEqual((result["usage"]["released_at"], result["usage"]["reservation_id"]),
                         (at(15, 35).isoformat(), reservation.pk))
        self.assertEqual(Reservation.objects.values().get(pk=reservation.pk), before)

    def test_overdue_use_can_release_and_clear_handoff_obstruction(self):
        for index, released_at in enumerate((at(16), at(16) + timedelta(seconds=1))):
            with self.subTest(released_at=released_at):
                device = self.device(f"Overdue-{index}")
                usage = self.record(device=device)
                self.clock = released_at
                before = self.query_card(device)
                self.assertIn("CONFIRMED_END_UNRELEASED", [reason["code"] for reason in before["reasons"]])
                self.assertIsNone(before["handoff_window"])
                response = self.release(usage)
                self.assertEqual(response.status_code, 200, response.content)
                current = response.json()["usage"]
                self.assertEqual(current["released_at"], released_at.isoformat())
                self.assertEqual(current["end_at"], at(16).isoformat())
                self.assertEqual(DeviceUseReleaseMatch.objects.filter(usage=usage).count(), 1)
                after = self.query_card(device)
                self.assertEqual(after["reasons"], [])
                self.assertEqual(after["handoff_window"]["start_at"], released_at.isoformat())

    def test_immediate_use_can_release_at_confirmed_start_without_a_task(self):
        """AC-2.7-05"""
        response = self.client.post("/api/applications/", {
            "request_id": str(uuid4()), "device_id": self.card.pk, "min_memory_gb": "16",
            "duration_minutes": "30", "start_mode": "now",
        }, content_type="application/json", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.content)
        usage = DeviceUse.objects.get(pk=response.json()["usage"]["id"])
        released = self.release(usage)
        self.assertEqual(released.status_code, 200, released.content)
        row = released.json()["usage"]
        self.assertEqual((row["status"], row["start_at"], row["released_at"], row["reservation_id"]),
                         ("RELEASED", self.clock.isoformat(), self.clock.isoformat(), None))

    def test_release_saves_waiting_match_when_handoff_blocked(self):
        """AC-2.7-07"""
        for blocker in ("FAULT", "MAINTENANCE", "VERIFY", "OTHER_USE"):
            with self.subTest(blocker=blocker):
                device = self.device(blocker)
                usage = self.record(device=device, release_pending_verification=blocker == "VERIFY")
                DeviceWait.objects.create(
                    device=device, user=self.other, registered_at=at(15), sequence=1, duration_minutes=15,
                )
                if blocker in {"FAULT", "MAINTENANCE"}:
                    DeviceIssue.objects.create(device=device, kind=blocker, start_at=at(15), end_at=at(16))
                if blocker == "OTHER_USE":
                    self.record(device=device, user=self.other)
                self.clock = at(15, 30)
                response = self.release(usage)
                self.assertEqual(response.status_code, 200, response.content)
                event = DeviceUseReleaseMatch.objects.get(usage=usage)
                self.assertEqual(event.created_at, self.clock)
                self.assertIsNone(event.ready_at)
                self.assertEqual(response.json()["usage"]["release_event_id"], event.pk)
                self.assertIsNone(response.json()["usage"]["release_ready_at"])
                self.assertFalse(ClaimHold.objects.filter(device=device).exists())
                self.assertIsNone(self.query_card(device)["handoff_window"])

    def test_only_bound_member_owner_can_read_or_mutate(self):
        """AC-2.7-08"""
        usage = self.record()
        before = DeviceUse.objects.values().get(pk=usage.pk)
        other, other_headers = self.session(self.other)
        admin, admin_headers = self.session(self.admin)
        anonymous = Client(enforce_csrf_checks=True)
        self.assertEqual(self.use_list(other), [])
        self.assertEqual(admin.get("/api/uses/").status_code, 403)
        self.assertEqual(anonymous.get("/api/uses/").status_code, 401)
        for action in (lambda **kwargs: self.estimate(usage, at(16).isoformat(), **kwargs),
                       lambda **kwargs: self.release(usage, **kwargs)):
            self.assertEqual(action(client=other, headers=other_headers).json()["code"], "USE_NOT_FOUND")
            self.assertEqual(action(client=admin, headers=admin_headers).json()["code"], "FORBIDDEN")
            self.assertEqual(action(headers=self.headers | {"X-Application-Account": str(self.other.pk)}).json()["code"],
                             "SESSION_CHANGED")
            self.assertEqual(action(headers={}).json()["code"], "CSRF_FAILED")
        self.assertEqual(DeviceUse.objects.values().get(pk=usage.pk), before)
        self.assertFalse(DeviceUseReleaseMatch.objects.exists())

    def test_current_hold_and_future_maintenance_clip_handoff_window(self):
        maintenance = DeviceIssue.objects.create(
            device=self.card, start_at=at(15, 45), end_at=at(16, 15), kind="MAINTENANCE",
        )
        self.assertEqual(self.query_card()["handoff_window"]["end_at"], maintenance.start_at.isoformat())
        hold = ClaimHold.objects.create(
            device=self.card, user=self.other, start_at=at(15, 20), end_at=at(16), visible_at=at(15),
            expires_at=at(15, 30),
        )
        self.assertEqual(self.query_card()["handoff_window"]["end_at"], hold.start_at.isoformat())
        self.clock = at(15, 20)
        self.assertIsNone(self.query_card()["handoff_window"])
        self.clock = at(15, 30)
        self.assertEqual(self.query_card()["handoff_window"]["end_at"], maintenance.start_at.isoformat())

    def test_release_checks_current_membership_after_waiting_for_gpu(self):
        usage = self.record()
        before = DeviceUse.objects.values().get(pk=usage.pk)
        writer = Queue()
        lock_devices = uses.lock_devices

        def expose_writer(device_ids):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                writer.put(cursor.fetchone()[0])
            return lock_devices(device_ids)

        def release():
            try:
                return self.release(usage)
            finally:
                connection.close()

        with patch("devices.uses.lock_devices", side_effect=expose_writer), ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Device.objects.select_for_update(no_key=True).get(pk=self.card.pk)
                result = pool.submit(release)
                pid = writer.get(timeout=5)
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
                        self.fail("释放请求未在独立连接上等待 GPU 行锁")
                self.owner.groups.remove(Group.objects.get(name="member"))
            response = result.result(timeout=5)

        self.assertEqual((response.status_code, response.json()["code"]), (403, "FORBIDDEN"))
        self.assertEqual(DeviceUse.objects.values().get(pk=usage.pk), before)
        self.assertFalse(DeviceUseReleaseMatch.objects.exists())

    def test_legacy_release_keeps_timestamp_and_event_failure_rolls_back(self):
        legacy = self.record(released_at=at(15, 5))
        before = [("devices", "0009_start_contact_references")]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes("devices")
        try:
            executor.migrate(before)
        finally:
            MigrationExecutor(connection).migrate(latest)
        released = self.release(legacy)
        self.assertEqual(released.status_code, 200, released.content)
        self.assertEqual(released.json()["usage"]["released_at"], at(15, 5).isoformat())
        self.assertIsNone(released.json()["usage"]["release_event_id"])
        self.assertFalse(DeviceUseReleaseMatch.objects.exists())

        usage = self.record()
        with patch("devices.uses.DeviceUseReleaseMatch.objects.create", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                uses.release_use(usage.pk, account_id=self.owner.pk)
        usage.refresh_from_db()
        self.assertIsNone(usage.released_at)
        self.assertFalse(DeviceUseReleaseMatch.objects.exists())
        self.assertEqual(self.release(usage).status_code, 200)
        try:
            with self.assertRaisesMessage(IrreversibleError, "已有释放匹配待办"):
                MigrationExecutor(connection).migrate(before)
        finally:
            MigrationExecutor(connection).migrate(latest)

    def test_concurrent_release_replays_single_result_on_independent_connections(self):
        """AC-2.7-10"""
        usage = self.record()
        DeviceWait.objects.create(
            device=self.card, user=self.other, registered_at=at(15), sequence=1, duration_minutes=15,
        )
        self.clock = at(15, 30)
        waiting_for_gpu = Barrier(3)
        lock_devices = uses.lock_devices

        def coordinate(device_ids):
            waiting_for_gpu.wait(timeout=5)
            return lock_devices(device_ids)

        def release():
            try:
                return uses.release_use(usage.pk, account_id=self.owner.pk)
            finally:
                connection.close()

        with patch("devices.uses.lock_devices", side_effect=coordinate), ThreadPoolExecutor(max_workers=2) as pool:
            with transaction.atomic():
                Device.objects.select_for_update(no_key=True).get(pk=self.card.pk)
                first, second = pool.submit(release), pool.submit(release)
                waiting_for_gpu.wait(timeout=5)
                self.clock = at(15, 31)
            self.assertEqual(first.result(timeout=5), second.result(timeout=5))

        event = DeviceUseReleaseMatch.objects.get(usage=usage)
        self.assertEqual(first.result()["usage"]["release_event_id"], event.pk)
        self.clock = at(15, 32)
        self.assertEqual(self.release(usage).json(), first.result())
        usage.refresh_from_db()
        self.assertEqual((usage.released_at, event.created_at, event.ready_at), (at(15, 31),) * 3)
        self.assertEqual(first.result()["usage"]["released_at"], at(15, 31).isoformat())
