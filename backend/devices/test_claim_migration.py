"""Real 3.3 historical rows survive the 3.4 migration without invented facts."""
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TransactionTestCase, override_settings

from .models import ClaimAllocation, ClaimHold, DeviceUse, DeviceWait


@override_settings(APPLICATION_RECOVERY_AUTOSTART=False)
class ClaimHistoricalMigrationTests(TransactionTestCase):
    def test_0019_inactive_row_gets_explicit_unknown_terminal_without_fake_clock(self):
        before_target = [("devices", "0019_claim_publication")]
        executor = MigrationExecutor(connection)
        # Upgrade through 0020 to the current schema before exercising current
        # APIs, then restore that schema for subsequent regression classes.
        after_target = executor.loader.graph.leaf_nodes("devices")
        executor.migrate(before_target)
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(after_target))
        apps = executor.loader.project_state(before_target).apps
        User = apps.get_model("auth", "User")
        Server = apps.get_model("devices", "Server")
        Device = apps.get_model("devices", "Device")
        Wait = apps.get_model("devices", "DeviceWait")
        Hold = apps.get_model("devices", "ClaimHold")
        Allocation = apps.get_model("devices", "ClaimAllocation")
        Notice = apps.get_model("devices", "ClaimNotification")
        at = datetime(2026, 11, 1, 7, tzinfo=UTC)
        user = User.objects.create(username="migration-claim-member", is_active=True)
        server = Server.objects.create(name="历史3.3")
        card = Device.objects.create(server=server, gpu_identifier="legacy")
        snapshots = {}
        for active, state in ((False, "CLOSED"), (True, "READY")):
            waiting = Wait.objects.create(device=card, user=user, status=state,
                registered_at=at-timedelta(hours=1), sequence=1 if not active else 2, duration_minutes=30)
            hold = Hold.objects.create(device=card, user=user, status=state, start_at=at,
                end_at=at+timedelta(minutes=40), visible_at=at, expires_at=at+timedelta(minutes=10))
            allocation = Allocation.objects.create(wait=waiting, hold=hold, active=active,
                visible_at=at, expires_at=hold.expires_at, window_seconds=600, eligible_since=at-timedelta(seconds=2))
            notice = Notice.objects.create(allocation=allocation, recipient=user, visible_at=at)
            snapshots[active] = {"allocation": Allocation.objects.values().get(pk=allocation.pk),
                "wait": Wait.objects.values().get(pk=waiting.pk), "hold": Hold.objects.values().get(pk=hold.pk),
                "notice": Notice.objects.values().get(pk=notice.pk)}
        MigrationExecutor(connection).migrate(after_target)
        closed = ClaimAllocation.objects.get(pk=snapshots[False]["allocation"]["id"])
        live = ClaimAllocation.objects.get(pk=snapshots[True]["allocation"]["id"])
        for allocation, active in ((closed, False), (live, True)):
            original = snapshots[active]
            current = ClaimAllocation.objects.values().get(pk=allocation.pk)
            self.assertEqual({field: current[field] for field in original["allocation"]}, original["allocation"])
            self.assertEqual(ClaimHold.objects.values().get(pk=allocation.hold_id), original["hold"])
            # 核对全部旧登记事实；4.5新增派生顺序不能冒充旧字段变化。
            self.assertEqual(DeviceWait.objects.values(*original["wait"]).get(pk=allocation.wait_id), original["wait"])
            self.assertEqual(DeviceWait.objects.get(pk=allocation.wait_id).effective_order, 0)
            self.assertIsNone(allocation.received_at)
            self.assertIsNone(allocation.processing_deadline)
            self.assertIsNone(allocation.decided_at)
        self.assertEqual(closed.outcome, "LEGACY_CLOSED")
        self.assertEqual(closed.result["code"], "CLAIM_LEGACY_CLOSED")
        self.assertIsNone(closed.result["wait_status"])
        self.assertIsNone(closed.result["decided_at"])
        self.assertEqual(live.outcome, "")
        self.assertIsNone(live.result)
        self.assertFalse(DeviceUse.objects.exists())
        current_user = get_user_model().objects.get(pk=user.pk)
        current_user.groups.add(Group.objects.create(name="member"))
        client = Client(enforce_csrf_checks=True)
        client.force_login(current_user)
        headers = {"X-Application-Account": str(user.pk),
            "X-CSRFToken": client.get("/api/auth/csrf/").json()["csrf_token"]}
        read = client.get(f"/api/claim-allocations/{closed.pk}/", headers=headers)
        self.assertEqual(read.status_code, 200, read.content)
        self.assertEqual(read.json()["result"], closed.result)
        replay = client.post(f"/api/claim-allocations/{closed.pk}/claim/", data="{}",
            content_type="application/json", headers=headers)
        self.assertEqual(replay.status_code, 409, replay.content)
        self.assertEqual(replay.json(), closed.result)
        closed.refresh_from_db()
        self.assertIsNone(closed.decided_at)
        self.assertFalse(DeviceUse.objects.exists())
        if destination := os.environ.get("STORY34_EVIDENCE_DIR"):
            path = Path(destination)
            path.mkdir(parents=True, exist_ok=True)
            (path/"test_0019_to_0020_historical_inactive.json").write_text(json.dumps({
                "before_migration": before_target, "after_migration": after_target,
                "before": snapshots, "after": list(ClaimAllocation.objects.values()),
                "get": read.json(), "replay": replay.json(), "invented_decision_clocks": 0,
                "new_usages": 0}, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
