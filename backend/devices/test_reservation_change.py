from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, close_old_connections, connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TransactionTestCase

from . import reservations
from .models import ClaimHold, Device, DeviceIssue, Reservation, ScheduledApplication, Server


RECEIVED = datetime(2026, 12, 31, 3, tzinfo=UTC)
AT_14 = RECEIVED + timedelta(hours=3)
AT_15 = AT_14 + timedelta(hours=1)
AT_16 = AT_15 + timedelta(hours=1)
AT_17 = AT_16 + timedelta(hours=1)
RESERVATIONS = "/api/reservations/"
APPLICATIONS = "/api/applications/"


class ReservationChangeTests(TransactionTestCase):
    def setUp(self):
        member = Group.objects.create(name="member")
        admin = Group.objects.create(name="admin")
        users = get_user_model().objects
        self.owner = users.create_user("owner")
        self.other = users.create_user("other")
        self.admin = users.create_user("administrator")
        self.owner.groups.add(member, admin)
        self.other.groups.add(member)
        self.admin.groups.add(admin)
        self.server = Server.objects.create(name="服务器 A")
        self.a, self.b, self.c = [self.card(label) for label in ("GPU-A", "GPU-B", "GPU-C")]
        self.enterContext(patch("devices.views.now", return_value=RECEIVED))
        self.clock = self.enterContext(patch("devices.reservations.now", return_value=RECEIVED))

    def card(self, label):
        return Device.objects.create(server=self.server, gpu_identifier=label, memory_gb=24)

    def session(self, user):
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        return client, {"X-CSRFToken": csrf, "X-Application-Account": str(user.pk)}

    def original(self, **fields):
        return Reservation.objects.create(**({
            "device": self.a, "user": self.owner, "start_at": AT_14, "end_at": AT_16, "min_memory_gb": "16.5",
        } | fields))

    @staticmethod
    def snapshot(original):
        return Reservation.objects.values().get(pk=original.pk)

    def payload(self, **fields):
        return {
            "request_id": str(uuid4()), "device_id": self.a.pk, "version": 1,
            "start_at": AT_15.isoformat(), "duration_minutes": "120", **fields,
        }

    def change(self, original, payload, session=None):
        client, headers = session or self.session(self.owner)
        response = client.patch(f"{RESERVATIONS}{original.pk}/", payload, content_type="application/json", headers=headers)
        return response.status_code, response.json()

    @staticmethod
    def post(payload, session):
        client, headers = session
        response = client.post(APPLICATIONS, payload, content_type="application/json", headers=headers)
        return response.status_code, response.json()

    def application(self, **fields):
        return {
            "request_id": str(uuid4()), "start_mode": "scheduled", "device_id": self.a.pk,
            "start_at": AT_14.isoformat(), "duration_minutes": "120", "min_memory_gb": "16.5", **fields,
        }

    def assert_rejection(self, status_result, payload, reason, overlap=None):
        status, result = status_result
        self.assertEqual((status, result["code"], result.get("reason_code")),
                         (409, "RESERVATION_CHANGE_REJECTED", reason), result)
        persisted = ScheduledApplication.objects.get(request_id=payload["request_id"])
        self.assertEqual((persisted.status, persisted.original_payload, persisted.result),
                         ("REJECTED", payload, result))
        if overlap:
            self.assertIn({"start_at": overlap[0].isoformat(), "end_at": overlap[1].isoformat()},
                          [item["overlap"] for item in result["conflicts"] if item["code"] == reason])
        return result

    def test_same_card_and_switch_leave_original_receipt_frozen(self):
        session = self.session(self.owner)
        payload = self.application(start_at=AT_14.replace(microsecond=123456).isoformat())
        status, created = self.post(payload, session)
        self.assertEqual(status, 200)
        original = Reservation.objects.get(pk=created["reservation"]["id"])
        receipt = ScheduledApplication.objects.values().get(request_id=payload["request_id"])
        first = self.payload()
        status, changed = self.change(original, first, session)
        self.assertEqual((status, changed["reservation"]["id"], changed["reservation"]["version"]), (200, original.pk, 2))
        self.assertEqual(changed["reservation"]["start_at"], AT_15.isoformat())
        self.assertEqual(changed["reservation"]["end_at"], AT_17.isoformat())
        self.assertEqual(changed["sequence"], receipt["sequence"] + 1)
        self.assertEqual(ScheduledApplication.objects.get(request_id=first["request_id"]).result, changed)
        second = self.payload(version=2, device_id=self.b.pk)
        status, moved = self.change(original, second, session)
        listed = session[0].get(RESERVATIONS).json()["reservations"]
        self.assertEqual((status, listed), (200, [moved["reservation"]]))
        self.assertEqual((listed[0]["id"], listed[0]["device_id"], listed[0]["version"]), (original.pk, self.b.pk, 3))
        self.assertFalse(Reservation.objects.filter(device=self.a).exists())
        self.assertEqual(ScheduledApplication.objects.values().get(pk=receipt["id"]), receipt)
        self.assertEqual(self.change(original, second, session)[1]["code"], "REQUEST_ID_ALREADY_USED")

    def test_conflicts_include_target_and_own_intersections_and_keep_live_record(self):
        session = self.session(self.owner)
        original = self.original()
        original_data = self.snapshot(original)
        self.assertTrue(session[0].get(RESERVATIONS).json()["reservations"][0]["can_edit"])
        half_past = AT_16 + timedelta(minutes=30)
        self.original(device=self.a, user=self.other, start_at=half_past, end_at=AT_17 + timedelta(minutes=30))
        self.original(device=self.b, start_at=AT_16, end_at=AT_17 + timedelta(minutes=30))
        payload = self.payload()
        result = self.assert_rejection(self.change(original, payload, session), payload,
                                       "OWN_RESERVATION_OVERLAP", (AT_16, AT_17))
        self.assertIn({"start_at": half_past.isoformat(), "end_at": AT_17.isoformat()},
                      [item["overlap"] for item in result["conflicts"] if item["code"] == "RESERVATION_OVERLAP"])
        self.assertEqual(self.snapshot(original), original_data)

    def test_memory_fault_and_hold_each_preserve_reservation(self):
        session = self.session(self.owner)
        original = self.original()
        original_data = self.snapshot(original)
        Device.objects.filter(pk=self.b.pk).update(memory_gb=16)
        payload = self.payload(device_id=self.b.pk, min_memory_gb="1")
        self.assert_rejection(self.change(original, payload, session), payload, "INSUFFICIENT_MEMORY")
        self.assertEqual(self.snapshot(original), original_data)
        Device.objects.filter(pk=self.b.pk).update(memory_gb=24)
        fault = DeviceIssue.objects.create(device=self.b, kind=DeviceIssue.Kind.FAULT, start_at=RECEIVED)
        payload = self.payload(device_id=self.b.pk)
        self.assert_rejection(self.change(original, payload, session), payload, "FAULT", (AT_15, AT_17))
        self.assertEqual(self.snapshot(original), original_data)
        fault.delete()
        ClaimHold.objects.create(device=self.b, user=self.other, start_at=AT_16, end_at=AT_17, visible_at=RECEIVED,
                                 expires_at=RECEIVED + timedelta(minutes=1))
        payload = self.payload(device_id=self.b.pk)
        self.assert_rejection(self.change(original, payload, session), payload, "HOLD_OVERLAP", (AT_16, AT_17))
        self.assertEqual(self.snapshot(original), original_data)

    def test_fallback_memory_input_limits_and_old_form(self):
        session = self.session(self.owner)
        original = self.original(min_memory_gb=None)
        listed = session[0].get(RESERVATIONS).json()["reservations"][0]
        self.assertIsNone(listed["min_memory_gb"])
        status, invalid = self.change(original, self.payload(), session)
        self.assertEqual((status, set(invalid["field_errors"])), (400, {"min_memory_gb"}))
        maximum = RECEIVED + timedelta(days=7)
        invalid = self.payload(start_at=(maximum + timedelta(microseconds=1)).isoformat(),
                               duration_minutes="481", min_memory_gb="17.25")
        status, result = self.change(original, invalid, session)
        self.assertEqual((status, set(result["field_errors"])), (400, {"start_at", "duration_minutes"}))
        self.assertFalse(ScheduledApplication.objects.exists())
        valid = self.payload(start_at=maximum.isoformat(), duration_minutes="480", min_memory_gb="17.25")
        self.assertEqual(self.change(original, valid, session)[0], 200)
        self.assertEqual(self.snapshot(original)["min_memory_gb"], "17.25")
        stale = self.payload(device_id=self.b.pk, min_memory_gb="12")
        result = self.assert_rejection(self.change(original, stale, session), stale, "STALE_RESERVATION")
        self.assertIn("刷新", result["message"])
        self.assertEqual(self.snapshot(original)["version"], 2)

    def test_malformed_provided_minimum_is_rejected_even_when_original_is_known(self):
        original = self.original()
        before = self.snapshot(original)
        session = self.session(self.owner)
        for minimum in ("16\0", None, [], {"min": "16"}, "0"):
            with self.subTest(minimum=minimum):
                status, result = self.change(original, self.payload(min_memory_gb=minimum), session)
                self.assertEqual((status, result["code"], set(result["field_errors"])),
                                 (400, "INVALID_INPUT", {"min_memory_gb"}))
        self.assertFalse(ScheduledApplication.objects.exists())
        self.assertEqual(self.snapshot(original), before)

    def test_malformed_legacy_receipt_minimum_is_missing(self):
        session = self.session(self.owner)
        for sequence, legacy_payload in enumerate(("旧数据", ["16.5"], {"min_memory_gb": []}), start=1):
            with self.subTest(legacy_payload=legacy_payload):
                original = self.original(min_memory_gb=None)
                ScheduledApplication.objects.create(
                    account=self.owner, reservation=original, device_id=self.a.pk, request_id=uuid4(),
                    original_payload=legacy_payload, sequence=sequence * 2 - 1, status="CONFIRMED",
                    received_at=RECEIVED, decided_at=RECEIVED, start_at=AT_14, end_at=AT_16,
                    result={"code": "RESERVATION_CONFIRMED"},
                )
                listed = session[0].get(RESERVATIONS).json()["reservations"]
                self.assertIsNone(next(item for item in listed if item["id"] == original.pk)["min_memory_gb"])
                self.assertEqual(self.change(original, self.payload(), session)[0], 400)
                self.assertEqual(self.change(original, self.payload(min_memory_gb="16.5"), session)[0], 200)
                Reservation.objects.filter(pk=original.pk).update(status=Reservation.Status.CLOSED)

    def test_only_owner_with_member_session_can_read_or_change(self):
        original = self.original()
        before = self.snapshot(original)
        attacker = self.session(self.other)
        self.assertEqual(attacker[0].get(RESERVATIONS).json()["reservations"], [])
        self.assertEqual(attacker[0].get(RESERVATIONS, headers={"X-Application-Account": str(self.owner.pk)}).status_code, 409)
        self.assertEqual(self.session(self.admin)[0].get(RESERVATIONS).status_code, 403)
        for _ in range(3):
            status, result = self.change(original, self.payload(), attacker)
            self.assertEqual((status, result["code"]), (404, "RESERVATION_NOT_FOUND"))
            self.assertEqual(self.snapshot(original), before)
        self.assertFalse(ScheduledApplication.objects.exists())
        own = self.session(self.owner)
        self.assertEqual(own[0].get(RESERVATIONS).json()["reservations"][0]["id"], original.pk)
        self.assertEqual(self.change(original, self.payload(), own)[0], 200)

    def test_original_period_and_start_registration_take_precedence(self):
        session = self.session(self.owner)
        original = self.original(start_at=RECEIVED)
        started = self.original(started_at=RECEIVED, device=self.b)
        for item, reason in ((original, "RESERVATION_STARTED_PERIOD"), (started, "RESERVATION_ALREADY_STARTED")):
            with self.subTest(reason=reason):
                before = self.snapshot(item)
                payload = self.payload()
                self.assert_rejection(self.change(item, payload, session), payload, reason)
                self.assertEqual(self.snapshot(item), before)
        self.assertFalse(any(row["can_edit"] for row in session[0].get(RESERVATIONS).json()["reservations"]))

    def test_receipt_write_failure_rolls_back_live_change(self):
        original = self.original()
        before = self.snapshot(original)
        payload = self.payload(device_id=self.b.pk)
        save = ScheduledApplication.save

        def fail_confirmation(receipt, *args, **kwargs):
            if receipt.start_mode == ScheduledApplication.Mode.CHANGE and receipt.status == "CONFIRMED":
                raise DatabaseError("模拟修改回执写入失败")
            return save(receipt, *args, **kwargs)

        with (self.assertLogs("devices.reservations", level="ERROR"),
              patch.object(ScheduledApplication, "save", autospec=True, side_effect=fail_confirmation)):
            self.assert_rejection(self.change(original, payload), payload, "CONFIRMATION_WRITE_FAILED")
        self.assertEqual(self.snapshot(original), before)

    @staticmethod
    def worker(action, *args):
        close_old_connections()
        try:
            return action(*args)
        finally:
            close_old_connections()

    def test_shared_queue_honors_acceptance_order_and_rechecks_after_first_rejection(self):
        change_session = self.session(self.owner)
        new_session = self.session(self.other)
        for index, (change_first, fail_first) in enumerate(((True, False), (False, False), (True, True))):
            with self.subTest(change_first=change_first, fail_first=fail_first):
                target = self.card(f"目标-{index}")
                target.memory_gb = 48
                target.save(update_fields=["memory_gb"])
                original = self.original(min_memory_gb="32" if fail_first else "16.5")
                before = self.snapshot(original)
                change = self.payload(device_id=target.pk)
                new = self.application(device_id=target.pk, start_at=AT_15.isoformat())
                change_action = (self.change, original, change, change_session)
                new_action = (self.post, new, new_session)
                first_action, later_action = (change_action, new_action) if change_first else (new_action, change_action)
                first_seen, later_seen, finish = Event(), Event(), Event()
                settle = reservations.settle
                wait = reservations.wait_for_earlier_requests

                def pause_first(intake, minimum):
                    if intake.sequence == 1:
                        first_seen.set()
                        if not finish.wait(10):
                            raise TimeoutError("等待放行在先请求超时")
                    return settle(intake, minimum)

                def observe_wait(intake):
                    if intake.sequence == 2:
                        later_seen.set()
                    return wait(intake)

                with (ThreadPoolExecutor(max_workers=2) as threads,
                      patch("devices.reservations.settle", side_effect=pause_first),
                      patch("devices.reservations.wait_for_earlier_requests", side_effect=observe_wait)):
                    first = threads.submit(self.worker, *first_action)
                    try:
                        self.assertTrue(first_seen.wait(10))
                        later = threads.submit(self.worker, *later_action)
                        self.assertTrue(later_seen.wait(10))
                        pending = list(ScheduledApplication.objects.filter(device_id=target.pk).order_by("sequence")
                                       .values_list("sequence", "status", "start_mode"))
                        self.assertEqual(pending, [
                            (1, "PROCESSING", "change" if change_first else "scheduled"),
                            (2, "PROCESSING", "scheduled" if change_first else "change"),
                        ])
                        self.assertFalse(later.done())
                        if fail_first:
                            Device.objects.filter(pk=target.pk).update(memory_gb=24)
                    finally:
                        finish.set()
                    first_result, later_result = first.result(10), later.result(10)
                status, decision = first_result
                self.assertEqual((status, decision["sequence"]), (409 if fail_first else 200, 1))
                self.assertEqual((later_result[0], later_result[1]["sequence"]), (200 if fail_first else 409, 2))
                if fail_first:
                    self.assertEqual(decision["reason_code"], "INSUFFICIENT_MEMORY")
                else:
                    self.assertEqual(later_result[1]["reason_code"], "RESERVATION_OVERLAP")
                self.assertEqual(Reservation.objects.filter(device=target).count(), 1)
                if change_first and not fail_first:
                    self.assertEqual(self.snapshot(original)["device_id"], target.pk)
                else:
                    self.assertEqual(self.snapshot(original), before)
                # Keep the next independent scenario free of these same-account time intervals.
                Reservation.objects.filter(pk=original.pk).update(status=Reservation.Status.CLOSED)
                Reservation.objects.filter(device=target).update(status=Reservation.Status.CLOSED)

    def test_source_switch_while_waiting_retries_full_lock_set_and_rejects_stale_form(self):
        original = self.original()
        first = self.payload(device_id=self.b.pk)
        second = self.payload(device_id=self.c.pk)
        sessions = [self.session(self.owner), self.session(self.owner)]
        attempt_started, retry = Event(), Event()
        try_once = reservations.settle_once
        source_ids = []

        def delay_initial_source_lock(intake, minimum, source_device_id):
            if str(intake.request_id) == first["request_id"]:
                source_ids.append(source_device_id)
                if len(source_ids) == 1:
                    attempt_started.set()
                    if not retry.wait(10):
                        raise TimeoutError("等待另一份表单完成换卡超时")
            return try_once(intake, minimum, source_device_id)

        with (ThreadPoolExecutor(max_workers=1) as threads,
              patch("devices.reservations.settle_once", side_effect=delay_initial_source_lock)):
            earlier_form = threads.submit(self.worker, self.change, original, first, sessions[0])
            try:
                self.assertTrue(attempt_started.wait(10))
                self.assertEqual(self.change(original, second, sessions[1])[0], 200)
            finally:
                retry.set()
            self.assert_rejection(earlier_form.result(10), first, "STALE_RESERVATION")
        self.assertEqual(source_ids, [self.a.pk, self.c.pk])
        persisted = sessions[0][0].get(RESERVATIONS).json()["reservations"]
        self.assertEqual([(item["id"], item["device_id"], item["version"]) for item in persisted],
                         [(original.pk, self.c.pk, 2)])

    def test_migration_preserves_legacy_receipt_minimum_and_prevents_unsafe_reverse(self):
        before = [("devices", "0005_immediate_application")]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes("devices")
        executor.migrate(before)
        try:
            historical = executor.loader.project_state(before).apps
            old_reservation = historical.get_model("devices", "Reservation").objects.create(
                device_id=self.a.pk, user_id=self.owner.pk, start_at=AT_14, end_at=AT_16,
            )
            request = self.application(min_memory_gb="16.75")
            result = {"code": "RESERVATION_CONFIRMED", "reservation": {"id": old_reservation.pk}}
            historical.get_model("devices", "ScheduledApplication").objects.create(
                account_id=self.owner.pk, reservation_id=old_reservation.pk, device_id=self.a.pk,
                request_id=request["request_id"], original_payload=request, sequence=1, status="CONFIRMED",
                received_at=RECEIVED, decided_at=RECEIVED, start_at=AT_14, end_at=AT_16, result=result,
            )
        finally:
            MigrationExecutor(connection).migrate(latest)

        original = Reservation.objects.get(pk=old_reservation.pk)
        self.assertIsNone(original.min_memory_gb)
        session = self.session(self.owner)
        listed = session[0].get(RESERVATIONS).json()["reservations"]
        self.assertEqual((listed[0]["min_memory_gb"], listed[0]["version"]), ("16.75", 1))
        change = self.payload(device_id=self.b.pk)
        self.assertEqual(self.change(original, change, session)[0], 200)
        with self.assertRaisesMessage(IrreversibleError, "已有预约修改或开始记录"):
            MigrationExecutor(connection).migrate(before)
        MigrationExecutor(connection).migrate(latest)
        self.assertEqual(ScheduledApplication.objects.get(request_id=request["request_id"]).result, result)
        self.assertEqual(self.snapshot(original)["device_id"], self.b.pk)
        self.assertTrue(ScheduledApplication.objects.filter(request_id=change["request_id"], status="CONFIRMED").exists())
