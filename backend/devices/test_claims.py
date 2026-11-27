"""3.4: real PostgreSQL transactions, HTTP and independent-connection races."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from threading import Barrier, Event, Thread, local
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import IntegrityError, connection, connections, transaction
from django.test import Client, TransactionTestCase, override_settings

from . import claims, matching, reservations
from .availability import valid_hold_at
from .models import (ClaimAllocation, ClaimConflictSuppression, ClaimHold, ClaimNotification,
                     Device, DeviceIssue, DeviceUse, DeviceWait, MatchHandoff, Reservation,
                     ScheduledApplication, Server)

AT = datetime(2026, 12, 31, 7, 0, tzinfo=UTC)


@override_settings(APPLICATION_RECOVERY_AUTOSTART=False)
class ClaimTests(TransactionTestCase):
    def setUp(self):
        self.member = Group.objects.create(name="member")
        self.users = [get_user_model().objects.create_user(f"claim-{index}") for index in range(5)]
        for user in self.users:
            user.groups.add(self.member)
        self.server = Server.objects.create(name="领取复检")
        self.card = Device.objects.create(server=self.server, gpu_identifier="GPU-0", memory_gb=24)
        self.at = AT
        for module in ("claims", "matching", "views", "reservations", "uses", "search"):
            self.enterContext(patch(f"devices.{module}.now", side_effect=lambda: self.at))
        ingress = claims.lock_ingress
        self.enterContext(patch("devices.claims.lock_ingress", side_effect=lambda allocation_id, **kwargs:
            ingress(allocation_id, received_at=kwargs.get("received_at") or self.at)))
        self.observations = []

    def tearDown(self):
        if destination := os.environ.get("STORY34_EVIDENCE_DIR"):
            path = Path(destination)
            path.mkdir(parents=True, exist_ok=True)
            snapshot = {model.__name__: list(model.objects.order_by("pk").values()) for model in (
                DeviceWait, ClaimAllocation, ClaimHold, ClaimNotification, ClaimConflictSuppression,
                DeviceUse, Reservation, DeviceIssue, MatchHandoff)}
            snapshot["observations"] = self.observations
            (path/f"{self._testMethodName}.json").write_text(json.dumps(snapshot, ensure_ascii=False,
                default=str, indent=2), encoding="utf-8")
        super().tearDown()

    def fixture(self, *, card=None, user=None, duration=30):
        card, user = card or self.card, user or self.users[0]
        wait = DeviceWait.objects.create(device=card, user=user, registered_at=AT-timedelta(hours=1),
            duration_minutes=duration, sequence=1)
        claims._rematch(card.pk)
        return ClaimAllocation.objects.get(wait=wait)

    def client_for(self, user=None):
        user = user or self.users[0]
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        return client, {"X-CSRFToken": client.get("/api/auth/csrf/").json()["csrf_token"],
                        "X-Application-Account": str(user.pk)}

    def worker(self, function, *args, **kwargs):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pid = cursor.fetchone()[0]
            result = function(*args, **kwargs)
            return pid, result
        finally:
            connections.close_all()

    def test_ac01_02_timely_processing_preserves_hold_at_original_deadline(self):
        allocation = self.fixture()
        self.at = AT+timedelta(minutes=9, seconds=58)
        accepted = claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
        self.assertIsInstance(accepted, ClaimAllocation)
        self.assertEqual(accepted.received_at, self.at)
        self.assertEqual(accepted.processing_deadline, self.at+timedelta(seconds=30))
        self.at = AT+timedelta(minutes=10)
        claims.close_allocation(allocation.pk, reason="CLAIM_EXPIRED")
        self.assertEqual(ClaimHold.objects.filter(pk=allocation.hold_id).filter(valid_hold_at(self.at)).count(), 1)
        self.assertEqual(DeviceWait.objects.get(pk=allocation.wait_id).status, "PROCESSING")

    def test_ac03_04_11_12_http_unique_use_idempotence_and_readonly_original_result(self):
        allocation = self.fixture()
        original = (allocation.visible_at, allocation.expires_at, allocation.hold.start_at, allocation.hold.end_at)
        self.at = AT+timedelta(minutes=4)
        client, headers = self.client_for()
        url = f"/api/claim-allocations/{allocation.pk}/claim/"
        first = client.post(url, data="{}", content_type="application/json", headers=headers)
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(first.json()["usage"]["start_at"], self.at.isoformat())
        self.assertEqual(first.json()["usage"]["end_at"], (self.at+timedelta(minutes=30)).isoformat())
        for _ in range(3):
            self.assertEqual(client.post(url, data="{}", content_type="application/json", headers=headers).json(), first.json())
        allocation.refresh_from_db()
        allocation.hold.refresh_from_db()
        self.assertFalse(allocation.active)
        self.assertEqual((allocation.visible_at, allocation.expires_at, allocation.hold.start_at, allocation.hold.end_at), original)
        self.assertEqual(DeviceUse.objects.filter(allocation=allocation).count(), 1)
        waiting = DeviceWait.objects.get(pk=allocation.wait_id)
        self.assertEqual(waiting.status, "CLAIMED")
        self.assertFalse(DeviceWait.objects.filter(pk=waiting.pk, status__in=["READY", "PROCESSING", "WAITING", "AFFECTED"]).exists())
        before = list(ClaimAllocation.objects.values())
        self.at += timedelta(hours=1)
        read = client.get(f"/api/claim-allocations/{allocation.pk}/", headers=headers)
        self.assertEqual(read.json()["result"], first.json())
        self.assertEqual(list(ClaimAllocation.objects.values()), before)
        self.observations.append({"http_result": first.json(), "original_replay": read.json()})

    def test_ac05_08_13_14_15_reservation_first_three_seconds_and_original_queue_metadata(self):
        allocation = self.fixture()
        waiting = allocation.wait
        original = (waiting.registered_at, waiting.sequence, waiting.duration_minutes)
        Reservation.objects.create(device=self.card, user=self.users[1], start_at=AT+timedelta(minutes=40),
            end_at=AT+timedelta(hours=2))
        self.at = AT+timedelta(minutes=9, seconds=59)
        claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
        self.at = AT+timedelta(minutes=10, seconds=3)
        status, result = claims.settle_claim(allocation.pk)
        self.assertEqual(status, 409)
        self.assertEqual(result["conflicts"][0]["overlap"], {"start_at": (AT+timedelta(minutes=40)).isoformat(),
            "end_at": (AT+timedelta(minutes=40, seconds=3)).isoformat()})
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, "WAITING")
        self.assertEqual((waiting.registered_at, waiting.sequence, waiting.duration_minutes), original)
        self.assertEqual(ClaimHold.objects.filter(pk=allocation.hold_id).filter(valid_hold_at(self.at)).count(), 0)
        self.observations.append(result)

    def test_ac06_claim_first_later_reservation_reports_same_three_seconds(self):
        allocation = self.fixture()
        self.at = AT+timedelta(minutes=9, seconds=59)
        claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
        self.at = AT+timedelta(minutes=10, seconds=3)
        status, result = claims.settle_claim(allocation.pk)
        self.assertEqual(status, 200)
        intake = ScheduledApplication.objects.create(account=self.users[1], request_id=uuid4(), original_payload={},
            device_id=self.card.pk, sequence=1, received_at=self.at,
            start_at=AT+timedelta(minutes=40), end_at=AT+timedelta(hours=2))
        conflicts = list(reservations.conflicts_for(intake,
            reservations.active_conflict_sources(reservations.conflict_queries(intake), self.at)))
        self.assertEqual(conflicts[0]["overlap"], {"start_at": (AT+timedelta(minutes=40)).isoformat(),
            "end_at": (AT+timedelta(minutes=40, seconds=3)).isoformat()})
        self.observations.extend([result, {"reservation_conflicts": conflicts}])

    def test_ac07_08_09_10_13_14_15_cross_gpu_conflict_suppression_and_next_order(self):
        allocation = self.fixture()
        original = (allocation.wait.registered_at, allocation.wait.sequence, allocation.wait.duration_minutes)
        other = Device.objects.create(server=self.server, gpu_identifier="other")
        source = Reservation.objects.create(device=other, user=self.users[0], start_at=AT+timedelta(minutes=20),
            end_at=AT+timedelta(hours=1))
        zhou = DeviceWait.objects.create(device=self.card, user=self.users[1], registered_at=AT-timedelta(minutes=50),
            duration_minutes=30, sequence=2)
        DeviceWait.objects.create(device=self.card, user=self.users[2], registered_at=AT-timedelta(minutes=40),
            duration_minutes=30, sequence=3)
        self.at = AT+timedelta(minutes=4)
        status, result = claims.submit_claim(allocation.pk, account_id=self.users[0].pk)
        self.assertEqual(status, 409)
        own = result["conflicts"][0]
        self.assertEqual(own["code"], "OWN_RESERVATION_OVERLAP")
        self.assertEqual(own["source"]["id"], source.pk)
        self.assertEqual(own["overlap"], {"start_at": (AT+timedelta(minutes=20)).isoformat(),
            "end_at": (AT+timedelta(minutes=34)).isoformat()})
        waiting = DeviceWait.objects.get(pk=allocation.wait_id)
        self.assertEqual(waiting.status, "WAITING")
        self.assertEqual((waiting.registered_at, waiting.sequence, waiting.duration_minutes), original)
        self.assertEqual(ClaimAllocation.objects.get(active=True).wait_id, zhou.pk)
        for seconds in (1, 20, 70):
            self.at += timedelta(seconds=seconds)
            matching.scan_matching()
        self.assertEqual(ClaimNotification.objects.filter(allocation__wait_id=waiting.pk).count(), 1)
        self.assertEqual(ClaimHold.objects.filter(pk=allocation.hold_id).filter(valid_hold_at(self.at)).count(), 0)
        # Cancel a future reservation on the TARGET card: it never interrupted
        # this handoff opportunity and cannot reset the causal suppression.
        future = Reservation.objects.create(device=self.card, user=self.users[3],
            start_at=AT+timedelta(hours=3), end_at=AT+timedelta(hours=4))
        key = claims.opportunity_key(self.card.pk, self.at)
        Reservation.objects.filter(pk=future.pk).update(status="CANCELLED", cancelled_at=self.at,
            cancellation_result={"code": "fixture"})
        self.assertEqual(claims.opportunity_key(self.card.pk, self.at), key)
        self.assertTrue(claims.suppressed(waiting, self.at))
        Reservation.objects.filter(pk=source.pk).update(status="CANCELLED", cancelled_at=self.at,
            cancellation_result={"code": "fixture"})
        self.assertFalse(claims.suppressed(waiting, self.at))
        self.observations.append(result)

    def test_exact_claim_cutoff_expires_and_releases_quota(self):
        allocation = self.fixture()
        self.at = allocation.expires_at
        status, result = claims.submit_claim(allocation.pk, account_id=self.users[0].pk)
        self.assertEqual(status, 409)
        self.assertEqual(result["outcome"], "CLAIM_EXPIRED")
        self.assertEqual(DeviceWait.objects.get(pk=allocation.wait_id).status, "CLOSED")
        self.assertFalse(DeviceUse.objects.exists())

    def test_late_expiry_scan_and_cancellation_publish_next_with_original_handoff_origin(self):
        allocation = self.fixture()
        next_wait = DeviceWait.objects.create(device=self.card, user=self.users[1],
            registered_at=AT-timedelta(minutes=30), sequence=2, duration_minutes=30)
        self.at = allocation.expires_at+timedelta(seconds=3)
        claims.scan_claims()
        next_allocation = ClaimAllocation.objects.get(active=True)
        self.assertEqual(next_allocation.wait_id, next_wait.pk)
        self.assertEqual(next_allocation.eligible_since, allocation.expires_at)
        self.at += timedelta(minutes=1)
        claims.close_allocation(next_allocation.pk, account_id=self.users[1].pk)
        self.assertEqual(matching._eligible_since(self.card.pk, self.at), self.at)
        self.observations.append({"original_expiry": allocation.expires_at, "late_scan": self.at-timedelta(minutes=1),
            "next_allocation_origin": next_allocation.eligible_since, "cancel_handoff_origin": self.at})

    def test_late_processing_timeout_scan_keeps_processing_cutoff_as_handoff_origin(self):
        allocation = self.fixture()
        self.at += timedelta(minutes=4)
        intake = claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
        self.at = intake.processing_deadline+timedelta(seconds=7)
        claims.scan_claims()
        new = ClaimAllocation.objects.get(active=True)
        self.assertEqual(new.eligible_since, intake.processing_deadline)
        self.assertEqual(new.wait_id, allocation.wait_id)

    def test_exact_processing_cutoff_and_late_old_result_do_not_touch_new_allocation(self):
        allocation = self.fixture()
        self.at = AT+timedelta(minutes=4)
        intake = claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
        self.at = intake.processing_deadline
        status, original = claims.settle_claim(allocation.pk)
        self.assertEqual(status, 409)
        self.assertEqual(original["outcome"], "CLAIM_PROCESSING_TIMEOUT")
        new = ClaimAllocation.objects.get(active=True)
        self.assertNotEqual(new.pk, allocation.pk)
        snapshot = list(ClaimAllocation.objects.filter(pk=new.pk).values())
        self.assertEqual(claims.settle_claim(allocation.pk)[1], original)
        self.assertEqual(claims.close_allocation(allocation.pk, reason="CANCELLED", account_id=self.users[0].pk)[1], original)
        self.assertEqual(list(ClaimAllocation.objects.filter(pk=new.pk).values()), snapshot)
        self.assertFalse(DeviceUse.objects.exists())

    def test_effective_maintenance_wins_with_scanner_paused_and_old_timeout_keeps_reason(self):
        allocation = self.fixture()
        self.at = AT+timedelta(minutes=4)
        claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
        issue = DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", start_at=self.at,
            end_at=self.at+timedelta(hours=1))
        status, original = claims.settle_claim(allocation.pk)
        self.assertEqual(original["outcome"], "MAINTENANCE")
        self.assertEqual(DeviceWait.objects.get(pk=allocation.wait_id).status, "AFFECTED")
        self.at += timedelta(minutes=5)
        for _ in range(3):
            claims.scan_claims()
            self.assertEqual(claims.close_allocation(allocation.pk, reason="CLAIM_PROCESSING_TIMEOUT")[1], original)
        DeviceIssue.objects.filter(pk=issue.pk).update(status="INACTIVE", recovered_at=self.at)
        claims.scan_claims()
        new = ClaimAllocation.objects.get(active=True)
        self.assertNotEqual(new.pk, allocation.pk)
        self.assertEqual(claims.settle_claim(allocation.pk)[1], original)
        self.assertTrue(ClaimAllocation.objects.get(pk=new.pk).active)
        self.assertFalse(DeviceUse.objects.exists())

    def test_http_roles_binding_csrf_foreign_id_and_extra_fields(self):
        allocation = self.fixture()
        client, headers = self.client_for()
        url = f"/api/claim-allocations/{allocation.pk}/claim/"
        self.assertEqual(client.post(url, data="{}", content_type="application/json").status_code, 403)
        self.assertEqual(client.post(url, data='{"duration_minutes": 1}', content_type="application/json", headers=headers).status_code, 400)
        self.assertEqual(client.post(url, data="{}", content_type="application/json", headers=headers|{"X-Application-Account": "999"}).status_code, 409)
        foreign, foreign_headers = self.client_for(self.users[1])
        self.assertEqual(foreign.post(url, data="{}", content_type="application/json", headers=foreign_headers).status_code, 404)
        self.assertEqual(foreign.get(f"/api/claim-allocations/{allocation.pk}/", headers=foreign_headers).status_code, 404)
        self.users[0].groups.clear()
        self.users[0].groups.add(Group.objects.create(name="admin"))
        self.assertEqual(client.post(url, data="{}", content_type="application/json", headers=headers).status_code, 403)
        self.users[0].groups.add(self.member)
        self.assertEqual(client.post(url, data="{}", content_type="application/json", headers=headers).status_code, 200)

    def test_clock_rollback_does_not_write_future_usage_or_change_original_times(self):
        allocation = self.fixture()
        self.at = AT+timedelta(minutes=4)
        claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
        self.at -= timedelta(seconds=1)
        self.assertEqual(claims.settle_claim(allocation.pk)[1]["outcome"], "CLAIM_CLOCK_CHANGED")
        self.assertFalse(DeviceUse.objects.exists())

    def assert_earliest_published_ingress_wins(self, later_at):
        allocation = self.fixture()
        self.at = AT+timedelta(minutes=9, seconds=58)
        earliest = self.at
        published, resume = Event(), Event()
        original_lock = claims._lock
        def paused_lock(*args, **kwargs):
            if not published.is_set():
                published.set()
                self.assertTrue(resume.wait(8))
            return original_lock(*args, **kwargs)
        with patch("devices.claims._lock", side_effect=paused_lock), ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.worker, claims.receive_claim, allocation.pk, account_id=self.users[0].pk)
            try:
                self.assertTrue(published.wait(5))
                self.at = later_at
                later = claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
                self.assertEqual(later[0], 202)
                allocation.refresh_from_db()
                self.assertTrue(allocation.active)
                self.assertEqual(allocation.received_at, earliest)
                self.assertEqual(allocation.processing_deadline, earliest+timedelta(seconds=30))
                self.assertEqual(ClaimHold.objects.get(pk=allocation.hold_id).processing_started_at, earliest)
            finally:
                resume.set()
            first_pid, first = future.result(timeout=8)
        self.assertNotEqual(first_pid, connection.connection.info.backend_pid)
        self.assertIsInstance(first, ClaimAllocation)
        allocation.refresh_from_db()
        self.assertEqual(allocation.received_at, earliest)
        self.assertEqual(allocation.processing_deadline, earliest+timedelta(seconds=30))
        self.observations.append({"earliest_published": earliest, "later_received": later_at,
            "adopted": allocation.received_at, "original_deadline": allocation.processing_deadline,
            "first_pid": first_pid, "later_pid": connection.connection.info.backend_pid})

    def test_late_retry_cannot_expire_earliest_published_timely_ingress(self):
        self.assert_earliest_published_ingress_wins(AT+timedelta(minutes=10, seconds=1))

    def test_later_timely_retry_cannot_extend_earliest_published_processing_deadline(self):
        self.assert_earliest_published_ingress_wins(AT+timedelta(minutes=9, seconds=59))

    def test_claim_gpu_lock_does_not_lock_shared_server_or_skip_another_gpu_scan(self):
        first = self.fixture()
        other_card = Device.objects.create(server=self.server, gpu_identifier="same-server-second")
        second = self.fixture(card=other_card, user=self.users[1])
        self.at = first.expires_at
        held, resume = Event(), Event()
        def hold_first():
            with transaction.atomic():
                claims._lock(first.pk)
                held.set()
                self.assertTrue(resume.wait(8))
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.worker, hold_first)
            try:
                self.assertTrue(held.wait(5))
                claims.scan_claims()
                self.assertTrue(ClaimAllocation.objects.get(pk=first.pk).active)
                self.assertEqual(ClaimAllocation.objects.get(pk=second.pk).outcome, "CLAIM_EXPIRED")
            finally:
                resume.set()
            future.result(timeout=8)

    def test_processing_timestamps_reject_both_one_null_combinations(self):
        allocation = self.fixture()
        for fields in ({"received_at": AT, "processing_deadline": None},
                       {"received_at": None, "processing_deadline": AT+timedelta(seconds=30)}):
            with self.subTest(fields=fields), self.assertRaises(IntegrityError), transaction.atomic():
                ClaimAllocation.objects.filter(pk=allocation.pk).update(**fields)
        allocation.refresh_from_db()
        self.assertIsNone(allocation.received_at)
        self.assertIsNone(allocation.processing_deadline)

    def test_cross_gpu_preexisting_use_rejects_claim_with_exact_source_and_preserves_original_wait(self):
        allocation = self.fixture()
        original = (allocation.wait.registered_at, allocation.wait.sequence, allocation.wait.duration_minutes)
        other = Device.objects.create(server=self.server, gpu_identifier="own-use-other")
        source = DeviceUse.objects.create(device=other, user=self.users[0], start_at=AT-timedelta(minutes=10),
            end_at=AT+timedelta(minutes=20))
        self.at = AT+timedelta(minutes=4)
        status, result = claims.submit_claim(allocation.pk, account_id=self.users[0].pk)
        self.assertEqual(status, 409)
        self.assertEqual(result["outcome"], "CLAIM_CONFLICT")
        conflict = result["conflicts"][0]
        self.assertEqual(conflict["code"], "OWN_USE_OVERLAP")
        self.assertEqual(conflict["source"], {"type": "deviceuse", "id": source.pk, "device_id": other.pk})
        self.assertEqual(conflict["overlap"], {"start_at": self.at.isoformat(), "end_at": source.end_at.isoformat()})
        waiting = DeviceWait.objects.get(pk=allocation.wait_id)
        self.assertEqual(waiting.status, "WAITING")
        self.assertEqual((waiting.registered_at, waiting.sequence, waiting.duration_minutes), original)
        self.assertFalse(DeviceUse.objects.filter(allocation=allocation).exists())
        self.assertEqual(DeviceUse.objects.count(), 1)
        self.observations.append(result)

    def test_clock_rollback_before_intake_cannot_hide_already_started_own_other_gpu_use(self):
        allocation = self.fixture()
        other = Device.objects.create(server=self.server, gpu_identifier="rollback-own-use")
        source = DeviceUse.objects.create(device=other, user=self.users[0], start_at=AT+timedelta(minutes=5),
            end_at=AT+timedelta(minutes=25))
        # Use was already started at 15:05. The clock then rolls back to 15:04
        # BEFORE intake, so receive/visible guards alone cannot detect it.
        self.at = AT+timedelta(minutes=4)
        status, result = claims.submit_claim(allocation.pk, account_id=self.users[0].pk)
        self.assertEqual(status, 409)
        conflict = result["conflicts"][0]
        self.assertEqual(conflict["code"], "OWN_USE_OVERLAP")
        self.assertEqual(conflict["source"], {"type": "deviceuse", "id": source.pk, "device_id": other.pk})
        self.assertEqual(conflict["overlap"], {"start_at": source.start_at.isoformat(), "end_at": source.end_at.isoformat()})
        self.assertFalse(DeviceUse.objects.filter(allocation=allocation).exists())
        self.observations.append(result)

    def assert_final_eligibility_loss(self, *, deactivate=False):
        allocation = self.fixture()
        original = (allocation.wait.registered_at, allocation.wait.sequence, allocation.wait.duration_minutes)
        self.at += timedelta(minutes=4)
        claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
        if deactivate:
            get_user_model().objects.filter(pk=self.users[0].pk).update(is_active=False)
        else:
            self.users[0].groups.remove(self.member)
        status, result = claims.settle_claim(allocation.pk)
        self.assertEqual(status, 409)
        self.assertEqual(result["outcome"], "CLAIM_ELIGIBILITY_LOST")
        self.assertFalse(DeviceUse.objects.filter(allocation=allocation).exists())
        self.assertEqual(ClaimHold.objects.get(pk=allocation.hold_id).status, "CLOSED")
        waiting = DeviceWait.objects.get(pk=allocation.wait_id)
        self.assertEqual(waiting.status, "WAITING")
        self.assertEqual((waiting.registered_at, waiting.sequence, waiting.duration_minutes), original)
        self.observations.append({"deactivated": deactivate, "result": result})

    def test_member_revoked_after_intake_is_rechecked_before_confirmation(self):
        self.assert_final_eligibility_loss()

    def test_account_deactivated_after_intake_is_rechecked_before_confirmation(self):
        self.assert_final_eligibility_loss(deactivate=True)

    def assert_under_deadline_write_wait_rebases_confirmation(self, *, tail=False):
        allocation = self.fixture()
        self.at = AT+timedelta(minutes=9, seconds=58)
        received = self.at
        claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
        source = None
        if tail:
            source = Reservation.objects.create(device=self.card, user=self.users[1],
                start_at=AT+timedelta(minutes=40, seconds=10), end_at=AT+timedelta(hours=2))
        # Exercise INSERT lock waiting in the free case, and the later original
        # allocation state-write lock in the shifted-tail case.
        table = "devices_claimallocation" if tail else "devices_deviceuse"
        query_prefix = 'UPDATE "devices_claimallocation"' if tail else 'INSERT INTO "devices_deviceuse"'
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(f"LOCK TABLE {table} IN SHARE MODE")
                future = pool.submit(self.worker, claims.settle_claim, allocation.pk)
                blocked = None
                deadline = monotonic()+5
                while monotonic() < deadline:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_stat_clear_snapshot()")
                        cursor.execute("SELECT query FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query LIKE %s",
                            [query_prefix+"%"])
                        blocked = cursor.fetchone()
                    if blocked:
                        break
                    sleep(.005)
                self.assertIsNotNone(blocked)
                self.at += timedelta(seconds=20)
            _, result = future.result(timeout=8)
        if tail:
            self.assertEqual(result[0], 409)
            self.assertEqual(result[1]["outcome"], "CLAIM_CONFLICT")
            self.assertEqual(result[1]["conflicts"][0]["overlap"], {
                "start_at": source.start_at.isoformat(), "end_at": (self.at+timedelta(minutes=30)).isoformat()})
            self.assertFalse(DeviceUse.objects.filter(allocation=allocation).exists())
        else:
            self.assertEqual(result[0], 200)
            use = DeviceUse.objects.get(allocation=allocation)
            self.assertEqual(use.start_at, self.at)
            self.assertEqual(use.end_at, self.at+timedelta(minutes=30))
            self.assertEqual(result[1]["usage"]["start_at"], self.at.isoformat())
            self.assertEqual(result[1]["decided_at"], self.at.isoformat())
        self.observations.append({"received_at": received, "final_confirmation_clock": self.at,
            "blocking_query": blocked, "result": result})

    def test_under_deadline_insert_wait_keeps_full_duration_from_actual_confirmation(self):
        self.assert_under_deadline_write_wait_rebases_confirmation()

    def test_under_deadline_state_write_wait_rechecks_new_shifted_tail_overlap(self):
        self.assert_under_deadline_write_wait_rebases_confirmation(tail=True)

    def test_original_publication_notification_survives_settlement_separately_from_result_message(self):
        from .waiting import allocation_data
        allocation = self.fixture()
        before = allocation_data(allocation)
        self.at += timedelta(minutes=4)
        claims.submit_claim(allocation.pk, account_id=self.users[0].pk)
        allocation = ClaimAllocation.objects.select_related("wait__device__server", "hold", "notification").get(pk=allocation.pk)
        after = allocation_data(allocation)
        self.assertEqual(before["notification"], "已有领取机会，请核对领取信息")
        self.assertEqual(after["notification"], before["notification"])
        self.assertNotEqual(after["notification"], after["result"]["message"])
        self.assertEqual(after["notification_id"], before["notification_id"])

    def test_wait_list_prefetches_only_latest_allocation_but_original_details_remain_readable(self):
        from . import waiting
        original = allocation = self.fixture()
        for _ in range(3):
            self.at += timedelta(minutes=1)
            intake = claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
            self.at = intake.processing_deadline
            claims.close_allocation(allocation.pk, reason="CLAIM_PROCESSING_TIMEOUT")
            allocation = ClaimAllocation.objects.get(active=True)
        record = waiting.own_waits(self.users[0].pk).get(pk=original.wait_id)
        self.assertEqual(len(record.current_allocations), 1)
        self.assertEqual(record.current_allocations[0].pk, allocation.pk)
        self.assertEqual(record.current_allocations[0].hold.status, "READY")
        claims.close_allocation(allocation.pk, account_id=self.users[0].pk)
        record = waiting.own_waits(self.users[0].pk).get(pk=original.wait_id)
        self.assertEqual(len(record.current_allocations), 1)
        self.assertEqual(record.current_allocations[0].pk, allocation.pk)
        self.assertEqual(record.current_allocations[0].hold.status, "CLOSED")
        client, headers = self.client_for()
        old = client.get(f"/api/claim-allocations/{original.pk}/", headers=headers)
        self.assertEqual(old.status_code, 200)
        self.assertEqual(old.json()["allocation"]["id"], original.pk)
        self.assertEqual(old.json()["result"]["outcome"], "CLAIM_PROCESSING_TIMEOUT")

    def test_cancel_service_requires_current_own_member_and_issue_events_need_actual_effect(self):
        allocation = self.fixture()
        with self.assertRaises(PermissionError):
            claims.close_allocation(allocation.pk)
        with self.assertRaises(ClaimAllocation.DoesNotExist):
            claims.close_allocation(allocation.pk, account_id=self.users[1].pk)
        self.users[0].groups.clear()
        with self.assertRaises(PermissionError):
            claims.close_allocation(allocation.pk, account_id=self.users[0].pk)
        self.users[0].groups.add(self.member)
        future = DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE",
            start_at=AT+timedelta(minutes=5), end_at=AT+timedelta(hours=1))
        claims.close_allocation(allocation.pk, reason="MAINTENANCE")
        self.assertTrue(ClaimAllocation.objects.get(pk=allocation.pk).active)
        DeviceIssue.objects.filter(pk=future.pk).update(status="INACTIVE")
        self.at += timedelta(minutes=6)
        claims.close_allocation(allocation.pk, reason="MAINTENANCE")
        self.assertTrue(ClaimAllocation.objects.get(pk=allocation.pk).active)
        DeviceIssue.objects.filter(pk=future.pk).update(status="ACTIVE")
        self.assertEqual(claims.close_allocation(allocation.pk, reason="FAULT")[1]["outcome"], "MAINTENANCE")

    def test_causal_conflict_extension_still_suppresses_but_moving_out_restores_priority(self):
        allocation = self.fixture()
        other = Device.objects.create(server=self.server, gpu_identifier="causal-other")
        source = Reservation.objects.create(device=other, user=self.users[0], start_at=AT+timedelta(minutes=20),
            end_at=AT+timedelta(hours=1))
        self.at += timedelta(minutes=4)
        self.assertEqual(claims.submit_claim(allocation.pk, account_id=self.users[0].pk)[1]["outcome"], "CLAIM_CONFLICT")
        wait = DeviceWait.objects.get(pk=allocation.wait_id)
        Reservation.objects.filter(pk=source.pk).update(end_at=AT+timedelta(hours=2))
        self.assertTrue(claims.suppressed(wait, self.at))
        Reservation.objects.filter(pk=source.pk).update(start_at=AT+timedelta(minutes=25))
        self.assertTrue(claims.suppressed(wait, self.at))
        # Never-effective target arrangements crossing their nominal start do
        # not manufacture a new continuous opportunity.
        future = Reservation.objects.create(device=self.card, user=self.users[1],
            start_at=AT+timedelta(minutes=5), end_at=AT+timedelta(minutes=6))
        Reservation.objects.filter(pk=future.pk).update(status="CANCELLED", cancelled_at=self.at,
            cancellation_result={"code": "fixture"})
        DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", status="INACTIVE",
            start_at=AT+timedelta(minutes=5), end_at=AT+timedelta(minutes=6))
        key = claims.opportunity_key(self.card.pk, self.at)
        self.at += timedelta(minutes=2)
        self.assertEqual(claims.opportunity_key(self.card.pk, self.at), key)
        self.assertTrue(claims.suppressed(wait, self.at))
        matching.scan_matching()
        self.assertEqual(ClaimNotification.objects.filter(allocation__wait=wait).count(), 1)
        Reservation.objects.filter(pk=source.pk).update(start_at=AT+timedelta(hours=1))
        self.assertFalse(claims.suppressed(wait, self.at))
        matching.scan_matching()
        self.assertEqual(ClaimAllocation.objects.get(active=True).wait_id, wait.pk)
        self.assertEqual(ClaimNotification.objects.filter(allocation__wait=wait).count(), 2)

    def test_uncommitted_timely_ingress_protects_expiry_and_other_same_card_writers(self):
        from . import starts
        allocation = self.fixture()
        self.at = AT+timedelta(minutes=9, seconds=58)
        published, resume = Event(), Event()
        original_lock = claims._lock
        def paused_lock(*args, **kwargs):
            if kwargs.get("account_id") == self.users[0].pk:
                published.set()
                self.assertTrue(resume.wait(8))
            return original_lock(*args, **kwargs)
        client, headers = self.client_for(self.users[1])
        with patch("devices.claims._lock", side_effect=paused_lock), ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.worker, claims.receive_claim, allocation.pk, account_id=self.users[0].pk)
            try:
                self.assertTrue(published.wait(5))
                self.at = AT+timedelta(minutes=10)
                claims.close_allocation(allocation.pk, reason="CLAIM_EXPIRED")
                self.assertTrue(ClaimAllocation.objects.get(pk=allocation.pk).active)
                self.assertEqual(ClaimHold.objects.filter(pk=allocation.hold_id).filter(valid_hold_at(self.at)).count(), 1)
                payload = {"request_id": str(uuid4()), "device_id": self.card.pk, "start_mode": "scheduled",
                    "start_at": (self.at+timedelta(minutes=1)).isoformat(), "duration_minutes": "5", "min_memory_gb": "1"}
                result = client.post("/api/applications/", data=json.dumps(payload), content_type="application/json", headers=headers)
                self.assertEqual(result.status_code, 409, result.content)
                self.assertEqual(result.json()["reason_code"], "HOLD_OVERLAP")
                start_seed = Reservation(device=self.card, user=self.users[1], start_at=self.at,
                    end_at=self.at+timedelta(minutes=5))
                with patch("devices.starts.now", return_value=self.at):
                    self.assertEqual(starts.conflict_at(list(starts.conflict_periods(start_seed)), self.at)[0], "HOLD_OVERLAP")
                self.observations.append({"uncommitted_ingress_protected": True, "other_writer_result": result.json()})
            finally:
                resume.set()
            _, intake = future.result(timeout=8)
        self.assertIsInstance(intake, ClaimAllocation)
        self.assertEqual(intake.received_at, AT+timedelta(minutes=9, seconds=58))
        self.assertEqual(ClaimHold.objects.get(pk=allocation.hold_id).status, "PROCESSING")

    def test_uncommitted_ingress_protection_ends_at_original_processing_bound(self):
        allocation = self.fixture()
        self.at = AT+timedelta(minutes=9, seconds=58)
        published, resume = Event(), Event()
        original_lock = claims._lock
        def paused_lock(*args, **kwargs):
            if kwargs.get("account_id") == self.users[0].pk:
                published.set()
                self.assertTrue(resume.wait(8))
            return original_lock(*args, **kwargs)
        with patch("devices.claims._lock", side_effect=paused_lock), ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.worker, claims.receive_claim, allocation.pk, account_id=self.users[0].pk)
            try:
                self.assertTrue(published.wait(5))
                self.at = AT+timedelta(minutes=10, seconds=28)
                _, original = claims.close_allocation(allocation.pk, reason="CLAIM_EXPIRED")
                self.assertEqual(original["outcome"], "CLAIM_PROCESSING_TIMEOUT")
                new = ClaimAllocation.objects.get(active=True)
                self.assertNotEqual(new.pk, allocation.pk)
            finally:
                resume.set()
            _, late = future.result(timeout=8)
        self.assertEqual(late[1], original)
        self.assertTrue(ClaimAllocation.objects.get(pk=new.pk).active)

    def assert_blocked_final_write(self, *, maintenance=False):
        allocation = self.fixture()
        self.at += timedelta(minutes=4)
        claims.receive_claim(allocation.pk, account_id=self.users[0].pk)
        if maintenance:
            DeviceIssue.objects.create(device=self.card, kind="FAULT", start_at=self.at+timedelta(seconds=5))
        writing = Event()
        original_create = DeviceUse.objects.create
        def create(**fields):
            writing.set()
            return original_create(**fields)
        with patch.object(DeviceUse.objects, "create", side_effect=create), ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("LOCK TABLE devices_deviceuse IN SHARE MODE")
                future = pool.submit(self.worker, claims.settle_claim, allocation.pk)
                self.assertTrue(writing.wait(5))
                locked = False
                deadline = monotonic()+5
                while monotonic() < deadline:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_stat_clear_snapshot()")
                        cursor.execute("SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query LIKE 'INSERT INTO \"devices_deviceuse\"%%')")
                        locked = cursor.fetchone()[0]
                    if locked:
                        break
                    sleep(.005)
                self.assertTrue(locked)
                self.at += timedelta(seconds=6 if maintenance else 31)
            _, result = future.result(timeout=8)
        self.assertEqual(result[0], 409)
        self.assertEqual(result[1]["outcome"], "FAULT" if maintenance else "CLAIM_PROCESSING_TIMEOUT")
        self.assertFalse(DeviceUse.objects.filter(allocation=allocation).exists())
        self.observations.append({"real_insert_lock_wait": True, "maintenance": maintenance, "result": result})
        return allocation, result

    def test_final_write_waiting_past_processing_deadline_rolls_back_use(self):
        self.assert_blocked_final_write()

    def test_final_write_waiting_across_fault_start_rolls_back_use_and_keeps_original_reason(self):
        allocation, result = self.assert_blocked_final_write(maintenance=True)
        self.assertEqual(claims.close_allocation(allocation.pk, reason="CLAIM_PROCESSING_TIMEOUT"), result)

    def test_cons02_forty_five_independent_connection_confirm_orders(self):
        stop, daemon_sleeping = Event(), Event()
        daemon_output = StringIO()
        def scanner_sleep(seconds):
            self.assertEqual(seconds, 1)
            daemon_sleeping.set()
            if stop.wait(seconds):
                raise KeyboardInterrupt
        self.enterContext(patch("devices.management.commands.scan_matching.sleep", side_effect=scanner_sleep))
        def scanner():
            try:
                call_command("scan_matching", stdout=daemon_output)
            finally:
                connections.close_all()
        daemon = Thread(target=scanner, daemon=True)
        daemon.start()
        def stop_scanner():
            stop.set()
            daemon.join(5)
        self.addCleanup(stop_scanner)
        self.assertTrue(daemon_sleeping.wait(5))
        counts = {"claim_first": 0, "cancel_first": 0, "processing_cancel_first": 0}
        for mode in counts:
            for iteration in range(15):
                self.at = AT
                user = get_user_model().objects.create_user(f"race-{mode}-{iteration}")
                user.groups.add(self.member)
                card = Device.objects.create(server=self.server, gpu_identifier=f"race-{mode}-{iteration}")
                allocation = self.fixture(card=card, user=user)
                later_user = get_user_model().objects.create_user(f"next-{mode}-{iteration}")
                later_user.groups.add(self.member)
                following = DeviceWait.objects.create(device=card, user=later_user, registered_at=AT-timedelta(minutes=1),
                    sequence=2, duration_minutes=30)
                self.at += timedelta(minutes=4)
                start, processing, winner_locked = Barrier(2), Event(), Event()
                thread_state = local()
                pids = {}
                timeline = []
                original_lock = claims._lock
                original_rematch = claims._rematch
                original_handoff = MatchHandoff.objects.get(device=card, release_event=None,
                    cancellation_event=None, application_event=None).pk
                def observed_rematch(device_id):
                    result = original_rematch(device_id)
                    if device_id == card.pk:
                        timeline.append(["postcommit_match_attempt", monotonic(), result])
                    return result
                def controlled_lock(allocation_id, **kwargs):
                    role = getattr(thread_state, "role", None)
                    if role is None:
                        return original_lock(allocation_id, **kwargs)
                    is_winner = (mode == "claim_first" and role == "claim" and thread_state.phase == "settle"
                        or mode != "claim_first" and role == "cancel")
                    if (mode == "claim_first" and role == "cancel"
                            or mode == "cancel_first" and role == "claim"):
                        self.assertTrue(winner_locked.wait(8))
                    if mode == "processing_cancel_first" and role == "cancel":
                        self.assertTrue(processing.wait(8))
                    locked = original_lock(allocation_id, **kwargs)
                    if is_winner:
                        timeline.append(["winner_holds_gpu", monotonic(), role])
                        winner_locked.set()
                        loser = "cancel" if role == "claim" else "claim"
                        deadline = monotonic()+8
                        observed = None
                        while monotonic() < deadline:
                            with connection.cursor() as cursor:
                                cursor.execute("SELECT pg_stat_clear_snapshot()")
                                cursor.execute("SELECT wait_event_type, wait_event FROM pg_stat_activity WHERE pid=%s", [pids[loser]])
                                observed = cursor.fetchone()
                            if observed and observed[0] == "Lock":
                                break
                            sleep(.005)
                        self.assertTrue(observed and observed[0] == "Lock", (mode, observed, timeline))
                        timeline.append(["loser_waiting_for_gpu", monotonic(), loser, observed])
                    return locked
                def recheck(item):
                    thread_state.phase = "settle"
                    if mode == "processing_cancel_first":
                        timeline.append(["processing_committed", monotonic()])
                        processing.set()
                        self.assertTrue(winner_locked.wait(8))
                def claim():
                    thread_state.role, thread_state.phase = "claim", "intake"
                    pids["claim"] = connection.connection.info.backend_pid
                    timeline.append(["claim_service_enter", monotonic()])
                    start.wait(timeout=8)
                    result = claims.submit_claim(allocation.pk, account_id=user.pk)
                    timeline.append(["claim_return", monotonic(), result[1]])
                    return result
                def cancel():
                    thread_state.role, thread_state.phase = "cancel", "settle"
                    pids["cancel"] = connection.connection.info.backend_pid
                    timeline.append(["cancel_service_enter", monotonic()])
                    start.wait(timeout=8)
                    result = claims.close_allocation(allocation.pk, account_id=user.pk)
                    timeline.append(["cancel_return", monotonic(), result[1]])
                    return result
                with patch("devices.claims.perform_claim_recheck", side_effect=recheck), \
                        patch("devices.claims._lock", side_effect=controlled_lock), \
                        patch("devices.claims._rematch", side_effect=observed_rematch), ThreadPoolExecutor(max_workers=2) as pool:
                    claim_future = pool.submit(self.worker, claim)
                    cancel_future = pool.submit(self.worker, cancel)
                    claim_pid, claim_result = claim_future.result(timeout=20)
                    cancel_pid, cancel_result = cancel_future.result(timeout=20)
                self.assertNotEqual(claim_pid, cancel_pid)
                self.assertEqual(claim_result, cancel_result)
                allocation.refresh_from_db()
                expected = "CLAIMED" if mode == "claim_first" else "CANCELLED"
                self.assertEqual(allocation.outcome, expected)
                self.assertEqual(DeviceUse.objects.filter(allocation=allocation).count(), int(mode == "claim_first"))
                self.assertEqual(ClaimHold.objects.filter(pk=allocation.hold_id).filter(valid_hold_at(self.at)).count(), 0)
                waiting = DeviceWait.objects.get(pk=allocation.wait_id)
                self.assertEqual(waiting.registered_at, AT-timedelta(hours=1))
                self.assertEqual(waiting.sequence, 1)
                self.assertNotIn(waiting.status, ["WAITING", "READY", "PROCESSING", "AFFECTED"])
                if mode != "claim_first":
                    deadline = monotonic()+5
                    while not ClaimAllocation.objects.filter(wait__device=card, active=True).exists() and monotonic() < deadline:
                        stop.wait(.02)
                    self.assertEqual(ClaimAllocation.objects.get(wait__device=card, active=True).wait_id, following.pk)
                    handoff = MatchHandoff.objects.get(pk=original_handoff)
                    self.assertEqual(handoff.allocation.wait_id, following.pk)
                    timeline.append(["next_original_order_visible", monotonic(), handoff.pk, handoff.allocation_id])
                counts[mode] += 1
                self.observations.append({"mode": mode, "iteration": iteration+1, "allocation_id": allocation.pk,
                    "claim_pid": claim_pid, "cancel_pid": cancel_pid, "timeline": timeline,
                    "final": allocation.result, "original_handoff_id": original_handoff,
                    "duplicate_uses": 0, "inconsistent_results": 0})
        stop_scanner()
        self.assertEqual(sum(counts.values()), 45)
        self.observations.append({"rounds": counts, "duplicates": 0, "inconsistencies": 0,
            "normal_matching_daemon_default_interval_seconds": 1, "daemon_output": daemon_output.getvalue()})
