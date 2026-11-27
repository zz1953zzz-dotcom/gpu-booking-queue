from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from django.db import connection
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from . import reservations
from .models import DeviceUse, DeviceWait, ScheduledApplication


class ImmediateMigrationTests(TransactionTestCase):
    def test_upgrade_preserves_scheduled_receipt_sequence_and_legacy_fixtures(self):
        before = [("devices", "0004_scheduled_application")]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes("devices")
        executor.migrate(before)
        try:
            old = executor.loader.project_state(before).apps
            user = old.get_model("auth", "User").objects.create(username="legacy-member")
            member = old.get_model("auth", "Group").objects.create(name="member")
            user.groups.add(member)
            server = old.get_model("devices", "Server").objects.create(name="旧服务器")
            card = old.get_model("devices", "Device").objects.create(server=server, gpu_identifier="GPU-A", memory_gb=24)
            received = datetime(2026, 12, 31, 2, 6, tzinfo=UTC)
            start = received + timedelta(hours=2)
            end = start + timedelta(minutes=30)
            reservation = old.get_model("devices", "Reservation").objects.create(
                device=card, user=user, start_at=start, end_at=end,
            )
            earlier_use = old.get_model("devices", "DeviceUse").objects.create(
                device=card, user=user, start_at=received - timedelta(hours=1),
                end_at=received, released_at=received,
            )
            waiting = old.get_model("devices", "DeviceWait").objects.create(device=card, user=user, status="WAITING")
            request_id = uuid4()
            payload = {"request_id": str(request_id), "start_mode": "scheduled"}
            result = {"code": "RESERVATION_CONFIRMED", "reservation": {"id": reservation.pk}}
            old.get_model("devices", "ScheduledApplication").objects.create(
                account=user, device_id=card.pk, request_id=request_id, sequence=7, reservation=reservation,
                received_at=received, start_at=start, end_at=end, original_payload=payload, status="CONFIRMED",
                decided_at=received, result=result,
            )
        finally:
            MigrationExecutor(connection).migrate(latest)

        saved = ScheduledApplication.objects.get(request_id=request_id)
        self.assertEqual((saved.start_mode, saved.sequence, saved.reservation_id), ("scheduled", 7, reservation.pk))
        self.assertEqual((saved.original_payload, saved.result), (payload, result))
        self.assertIsNone(saved.usage_id)
        usage = DeviceUse.objects.get(pk=earlier_use.pk)
        self.assertEqual(usage.released_at, received)
        self.assertFalse(usage.release_pending_verification)
        self.assertIsNone(usage.release_verified_at)
        wait = DeviceWait.objects.get(pk=waiting.pk)
        self.assertEqual(wait.status, DeviceWait.Status.WAITING)
        self.assertIsNone(wait.registered_at)
        self.assertIsNone(wait.sequence)
        self.assertIsNone(wait.duration_minutes)

        with patch("devices.reservations.now", return_value=received):
            status, next_result = reservations.submit_application({
                "request_id": str(uuid4()), "start_mode": "now", "device_id": card.pk,
                "min_memory_gb": "16", "duration_minutes": "30",
            }, account_id=user.pk, received_at=received)
        self.assertEqual((status, next_result["code"], next_result["sequence"]), (200, "USE_CONFIRMED", 8))
        with self.assertRaisesMessage(IrreversibleError, "已有立即使用回执"):
            MigrationExecutor(connection).migrate(before)
        MigrationExecutor(connection).migrate(latest)
        self.assertTrue(ScheduledApplication.objects.filter(start_mode="now", sequence=8).exists())
        self.assertTrue(DeviceUse.objects.filter(pk=next_result["usage"]["id"]).exists())
