from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TransactionTestCase

from . import starts
from .models import Device, DeviceIssue, DeviceUse, GroupContact, Reservation, ReservationStartRequest, Server


AT_START = datetime(2026, 12, 31, 14, tzinfo=UTC)
AT_END = AT_START + timedelta(hours=2)
RECEIVED = AT_START + timedelta(minutes=10)


class RegistrationContactTests(TransactionTestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner = users.create_user("owner")
        self.owner.groups.add(Group.objects.create(name="member"))
        self.contact_user = users.create_user("contact", first_name="原姓名")
        self.contact_user.groups.add(Group.objects.create(name="admin"))
        self.contact = GroupContact.objects.create(
            user=self.contact_user, value="原联系方式", visible_to_group=True,
        )
        self.device = Device.objects.create(
            server=Server.objects.create(name="服务器"), gpu_identifier="GPU-A",
            administrator=self.contact_user,
        )
        self.reservation = Reservation.objects.create(
            device=self.device, user=self.owner, start_at=AT_START, end_at=AT_END,
        )
        self.payload = {"request_id": str(uuid4()), "version": 1}
        self.client = Client()
        self.client.force_login(self.owner)
        self.headers = {"X-Application-Account": str(self.owner.pk), "X-CSRFToken": "test"}
        lock_ingress = starts.lock_ingress
        controlled_ingress = patch(
            "devices.starts.lock_ingress", side_effect=lambda reservation_id: lock_ingress(
                reservation_id, received_at=RECEIVED,
            ),
        )
        controlled_ingress.start()
        self.addCleanup(controlled_ingress.stop)

    def submit(self):
        return self.client.post(
            f"/api/reservations/{self.reservation.pk}/start/", self.payload,
            content_type="application/json", headers=self.headers,
        )

    def row(self):
        response = self.client.get("/api/reservations/", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        return response.json()["reservations"][0]

    def live_contact(self, name, value):
        return {"user_id": self.contact_user.pk, "name": name, "value": value}

    def remove_visibility_and_rename(self):
        self.contact.visible_to_group = False
        self.contact.save(update_fields=["visible_to_group"])
        self.contact_user.first_name = "当前姓名"
        self.contact_user.save(update_fields=["first_name"])

    def test_rejected_receipt_replays_with_live_contact_visibility(self):
        def add_fault(request):
            DeviceIssue.objects.create(device=self.device, kind="FAULT", start_at=RECEIVED)

        with (patch("devices.starts.now", return_value=RECEIVED),
              patch("devices.starts.perform_start_recheck", side_effect=add_fault)):
            first = self.submit()
            self.assertEqual(first.status_code, 409)
            self.assertEqual(first.json()["blockers"][0]["contact"], self.live_contact("原姓名", "原联系方式"))
            saved = ReservationStartRequest.objects.get(request_id=self.payload["request_id"]).result
            self.assertEqual(saved["blockers"][0], {
                "code": "FAULT", "message": "设备故障", "contact_user_id": self.contact_user.pk,
            })

            self.remove_visibility_and_rename()
            replay = self.submit()
            self.assertEqual(replay.status_code, 409)
            self.assertEqual(replay.json()["blockers"][0]["contact"], self.live_contact("当前姓名", None))
            self.assertNotContains(replay, "原联系方式", status_code=409)
            self.contact.value = "新联系方式"
            self.contact.visible_to_group = True
            self.contact.save(update_fields=["value", "visible_to_group"])
            self.assertEqual(self.submit().json()["blockers"][0]["contact"], self.live_contact("当前姓名", "新联系方式"))

    def test_persisted_reservation_reasons_respect_visibility_changes(self):
        DeviceUse.objects.create(
            device=self.device, user=self.contact_user, start_at=AT_START - timedelta(hours=1), end_at=AT_START,
        )
        with (patch("devices.starts.now", return_value=AT_END),
              patch("devices.views.now", return_value=AT_END)):
            starts.scan_start(self.reservation.pk)
            self.reservation.refresh_from_db()
            self.assertEqual(self.reservation.status, "UNABLE_TO_START")
            self.assertEqual(self.reservation.start_reasons[0]["contact_user_id"], self.contact_user.pk)
            self.assertNotIn("contact", self.reservation.start_reasons[0])
            self.assertEqual(self.row()["start_reasons"][0]["contact"], self.live_contact("原姓名", "原联系方式"))

            self.remove_visibility_and_rename()
            self.assertEqual(self.row()["start_reasons"][0]["contact"], self.live_contact("当前姓名", None))
            self.contact_user.is_active = False
            self.contact_user.save(update_fields=["is_active"])
            self.assertIsNone(self.row()["start_reasons"][0]["contact"])

    def test_legacy_json_is_sanitized_on_read_and_migration(self):
        before = [("devices", "0008_reservation_start")]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes("devices")
        executor.migrate(before)
        try:
            reason = {"code": "FAULT", "message": "设备故障", "contact": self.live_contact("旧缓存名", "旧缓存联系方式")}
            self.reservation.status = "UNABLE_TO_START"
            self.reservation.start_reasons = [reason]
            self.reservation.save(update_fields=["status", "start_reasons"])
            saved = ReservationStartRequest.objects.create(
                reservation=self.reservation, account=self.owner, request_id=self.payload["request_id"],
                original_payload={"version": 1, "estimated_end_at": None},
                registration_deadline=AT_START + timedelta(minutes=15), received_at=RECEIVED,
                processing_deadline=RECEIVED + timedelta(seconds=30), status="REJECTED", decided_at=RECEIVED,
                result={
                    "code": "RESERVATION_START_REJECTED", "request_id": self.payload["request_id"],
                    "reason_code": "HANDOFF_BLOCKED", "message": "GPU 暂无法交接", "blockers": [reason],
                },
            )
            self.remove_visibility_and_rename()
        finally:
            MigrationExecutor(connection).migrate(latest)

        self.reservation.refresh_from_db()
        saved.refresh_from_db()
        expected = {"code": "FAULT", "message": "设备故障", "contact_user_id": self.contact_user.pk}
        self.assertEqual(self.reservation.start_reasons, [expected])
        self.assertEqual(saved.result["blockers"], [expected])
        self.reservation.start_reasons = [reason]
        self.reservation.save(update_fields=["start_reasons"])
        saved.result["blockers"] = [reason]
        saved.save(update_fields=["result"])
        with (patch("devices.starts.now", return_value=RECEIVED),
              patch("devices.views.now", return_value=AT_END)):
            self.assertEqual(self.row()["start_reasons"][0]["contact"], self.live_contact("当前姓名", None))
            self.assertEqual(self.submit().json()["blockers"][0]["contact"], self.live_contact("当前姓名", None))
