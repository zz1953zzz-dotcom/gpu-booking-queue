"""3.2: PostgreSQL facts, real HTTP and independent-connection lock races."""
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from queue import Queue
from threading import Barrier
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import IntegrityError, OperationalError, ProgrammingError, connection, connections, transaction
from django.test import Client, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext

from . import matching
from .management.commands.scan_matching import Command as ScanMatchingCommand
from .models import (
    ClaimAllocation, ClaimHold, ClaimNotification, Device, DeviceIssue, DeviceUse, DeviceUseReleaseMatch, DeviceWait,
    MatchHandoff, Notification, Reservation, ReservationCancellationMatch, ScheduledApplication, Server,
)


AT = datetime(2026, 12, 31, 7, 30, tzinfo=UTC)  # 15:30 Shanghai


@override_settings(APPLICATION_RECOVERY_AUTOSTART=False)
class GapMatchingTests(TransactionTestCase):
    def setUp(self):
        self.observations = {}
        self.assertEqual(connection.vendor, "postgresql")
        members = Group.objects.create(name="member")
        self.users = [get_user_model().objects.create_user(f"matching-{i}") for i in range(4)]
        for user in self.users:
            user.groups.add(members)
        self.server = Server.objects.create(name="匹配测试")
        self.card = self.device("A")
        self.clock = self.enterContext(patch("devices.matching.now", return_value=AT))
        for module in ("views", "reservations", "uses", "cancellations"):
            self.enterContext(patch(f"devices.{module}.now", return_value=AT))
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.users[0])
        csrf = self.client.get("/api/auth/csrf/").json()["csrf_token"]
        self.headers = {"X-CSRFToken": csrf, "X-Application-Account": str(self.users[0].pk)}

    def tearDown(self):
        destination = os.environ.get("STORY32_EVIDENCE_DIR")
        if destination:
            path = Path(destination)
            path.mkdir(parents=True, exist_ok=True)
            snapshot = {model.__name__: list(model.objects.order_by("pk").values()) for model in (
                DeviceWait, MatchHandoff, DeviceUseReleaseMatch, ReservationCancellationMatch,
                Reservation, DeviceUse, ClaimHold, Notification, ScheduledApplication,
            )}
            snapshot["observations"] = self.observations
            (path / f"{self._testMethodName}.json").write_text(
                json.dumps(snapshot, ensure_ascii=False, default=str, indent=2), encoding="utf-8",
            )
        super().tearDown()

    def device(self, identifier):
        return Device.objects.create(server=self.server, gpu_identifier=identifier, memory_gb=24)

    def wait(self, duration, sequence=1, **fields):
        return DeviceWait.objects.create(**({
            "device": self.card, "user": self.users[1], "registered_at": AT - timedelta(hours=1),
            "sequence": sequence, "duration_minutes": duration,
        } | fields))

    def reservation(self, minutes, **fields):
        return Reservation.objects.create(**({
            "device": self.card, "user": self.users[2], "start_at": AT + timedelta(minutes=minutes),
            "end_at": AT + timedelta(minutes=minutes + 60),
        } | fields))

    def release_event(self, **fields):
        usage = DeviceUse.objects.create(**({
            "device": self.card, "user": self.users[0], "start_at": AT - timedelta(hours=2),
            "end_at": AT - timedelta(hours=1), "released_at": AT,
        } | fields))
        return DeviceUseReleaseMatch.objects.create(usage=usage, created_at=AT, ready_at=AT)

    def select(self):
        return matching.select_candidate(self.card.pk, AT)

    def assert_unallocated(self):
        self.assertFalse(ClaimHold.objects.exists())
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(DeviceWait.objects.exclude(status=DeviceWait.Status.WAITING).exists())

    def assert_published(self):
        self.assertTrue(ClaimAllocation.objects.exists())
        self.assertTrue(ClaimAllocation.objects.exists())
        self.assertEqual(ClaimHold.objects.count(), ClaimAllocation.objects.count())
        self.assertEqual(ClaimNotification.objects.count(), ClaimAllocation.objects.count())
        self.assertFalse(Notification.objects.exists())
        for allocation in ClaimAllocation.objects.filter(active=True):
            self.assertEqual(allocation.wait.status, DeviceWait.Status.READY)
            self.assertEqual(allocation.visible_at, allocation.hold.visible_at)
            self.assertEqual(allocation.expires_at, allocation.hold.expires_at)

    def assert_registration_preserved(self, before):
        after = list(DeviceWait.objects.order_by("pk").values())
        for record in after:
            record["status"] = next(row["status"] for row in before if row["id"] == record["id"])
        self.assertEqual(after, before)

    def close_allocation_fixture(self, wait):
        # 保留3.3历史等效初态；缺失原因/时刻显式未知，不冒充实际结案。
        ClaimHold.objects.filter(allocation__wait=wait).update(status="CLOSED")
        for allocation in ClaimAllocation.objects.filter(wait=wait, active=True):
            ClaimAllocation.objects.filter(pk=allocation.pk).update(active=False, outcome="LEGACY_CLOSED", result={
                "code": "CLAIM_LEGACY_CLOSED", "allocation_id": allocation.pk, "outcome": "LEGACY_CLOSED",
                "wait_id": wait.pk, "wait_status": None, "decided_at": None,
                "message": "该历史分配已结束，原结案原因和时刻待确认，请核对原记录"})
        wait.status = DeviceWait.Status.CLOSED
        wait.save(update_fields=["status"])

    def test_ac01_actual_recheck_gap_1530_to_1600(self):
        self.release_event()
        self.reservation(30)
        result = self.select()
        self.assertEqual(result["gap_start_at"], AT.isoformat())
        self.assertEqual(result["gap_end_at"], (AT + timedelta(minutes=30)).isoformat())

    def test_ac02_ac13_full_duration_and_window_inclusive_boundary(self):
        reservation = self.reservation(30)
        entry = self.wait(20)
        before = list(DeviceWait.objects.values())
        self.assertEqual(self.select()["candidate_id"], entry.pk)
        entry.duration_minutes = 25
        entry.save(update_fields=["duration_minutes"])
        self.assertIsNone(self.select()["candidate_id"])
        entry.duration_minutes = 20
        entry.save(update_fields=["duration_minutes"])
        reservation.start_at -= timedelta(microseconds=1)
        reservation.save(update_fields=["start_at"])
        self.assertIsNone(self.select()["candidate_id"])
        self.assertEqual(list(DeviceWait.objects.values()), before)

    def test_ac03_ac04_ac05_ac14_skip_and_restore_original_priority(self):
        old = self.wait(90)
        later = self.wait(30, sequence=2)
        booking = self.reservation(60)
        before = list(DeviceWait.objects.order_by("pk").values())
        result = self.select()
        self.assertEqual(result["candidate_id"], later.pk)
        self.assertEqual(result["skipped"], [{"wait_id": old.pk, "reason": "DURATION_DOES_NOT_FIT"}])
        booking.start_at = AT + timedelta(minutes=100)
        booking.end_at = AT + timedelta(minutes=160)
        booking.save(update_fields=["start_at", "end_at"])
        self.assertEqual(self.select()["candidate_id"], old.pk)
        self.assertEqual(list(DeviceWait.objects.order_by("pk").values()), before)
        self.observations.update(before_waits=before, first_selection=result, restored_selection=self.select())

    def test_ac06_stable_registration_sequence_and_id_order(self):
        higher = self.wait(15, sequence=109)
        lower = self.wait(15, sequence=108)
        tied = self.wait(15, sequence=108)
        self.assertEqual(self.select()["candidate_id"], lower.pk)
        lower.status = DeviceWait.Status.CLOSED
        lower.save(update_fields=["status"])
        self.assertEqual(self.select()["candidate_id"], tied.pk)
        higher.registered_at -= timedelta(seconds=1)
        higher.save(update_fields=["registered_at"])
        self.assertEqual(self.select()["candidate_id"], higher.pk)

    def test_ac07_unreleased_estimate_verification_fault_and_current_maintenance_block(self):
        self.wait(20)
        usage = DeviceUse.objects.create(device=self.card, user=self.users[0], start_at=AT - timedelta(hours=2),
            end_at=AT - timedelta(hours=1), estimated_end_at=AT - timedelta(hours=1),
            estimate_updated_at=AT - timedelta(hours=2))
        self.assertEqual(self.select()["code"], "HANDOFF_BLOCKED")
        usage.released_at, usage.release_pending_verification = AT, True
        usage.save()
        self.assertEqual(self.select()["code"], "HANDOFF_BLOCKED")
        usage.release_pending_verification = False
        usage.save()
        for kind in DeviceIssue.Kind:
            issue = DeviceIssue.objects.create(device=self.card, kind=kind, start_at=AT,
                                               end_at=AT + timedelta(minutes=30))
            self.assertEqual(self.select()["code"], "HANDOFF_BLOCKED")
            self.assertIsNone(self.select()["candidate_id"])
            issue.delete()
        self.assertEqual(self.select()["code"], "CANDIDATE_SELECTED")
        self.assert_unallocated()

    def test_ac08_active_maintenance_truncates_proposed_and_recovered_do_not(self):
        entry = self.wait(20)
        self.reservation(60)
        issue = DeviceIssue.objects.create(device=self.card, start_at=AT + timedelta(minutes=30),
                                           end_at=AT + timedelta(minutes=40))
        proposed = DeviceIssue.objects.create(device=self.card, status=DeviceIssue.Status.INACTIVE,
            start_at=AT + timedelta(minutes=1), end_at=AT + timedelta(minutes=5))
        self.assertEqual(self.select()["candidate_id"], entry.pk)
        self.assertEqual(self.select()["gap_end_at"], issue.start_at.isoformat())
        issue.recovered_at = AT
        issue.save(update_fields=["recovered_at"])
        self.assertEqual(self.select()["gap_end_at"], (AT + timedelta(minutes=60)).isoformat())
        self.assertEqual(proposed.status, DeviceIssue.Status.INACTIVE)

    def test_ac09_real_immediate_api_qualified_prior_wait_rejects_without_new_use(self):
        self.wait(90)
        chosen = self.wait(50, sequence=2)
        self.reservation(60)
        before = list(DeviceWait.objects.order_by("pk").values())
        payload = {"request_id": str(uuid4()), "device_id": self.card.pk, "min_memory_gb": "16",
                   "duration_minutes": "30", "start_mode": "now"}
        response = self.client.post("/api/applications/", payload, content_type="application/json", headers=self.headers)
        self.assertEqual((response.status_code, response.json()["reason_code"]), (409, "WAITING_PRIORITY"))
        intake = ScheduledApplication.objects.get(request_id=payload["request_id"])
        handoff = MatchHandoff.objects.get(application_event=intake)
        self.assertEqual(handoff.candidate_id, chosen.pk)
        self.assertEqual(handoff.result["waiting_cutoff_at"], intake.received_at.isoformat())
        self.assertEqual(handoff.result["skipped"], [{"wait_id": before[0]["id"], "reason": "DURATION_DOES_NOT_FIT"}])
        self.assert_registration_preserved(before)
        self.assertFalse(DeviceUse.objects.exists())
        self.assert_published()
        self.observations.update(api_status=response.status_code, api_result=response.json(),
                                 before_waits=before, application_id=intake.pk,
                                 handoff_id=handoff.pk, selection=handoff.result)

    def test_real_join_release_and_immediate_share_persisted_candidates(self):
        self.reservation(60)
        replies = []
        for index, duration in ((1, 90), (2, 50)):
            client = Client(enforce_csrf_checks=True)
            client.force_login(self.users[index])
            headers = {"X-CSRFToken": client.get("/api/auth/csrf/").json()["csrf_token"],
                       "X-Application-Account": str(self.users[index].pk)}
            with patch("devices.waiting.now", return_value=AT - timedelta(minutes=3 - index)):
                reply = client.post("/api/waits/", {"request_id": str(uuid4()), "device_id": self.card.pk,
                                                   "duration_minutes": duration},
                                    content_type="application/json", headers=headers)
            self.assertEqual(reply.status_code, 201, reply.content)
            replies.append(reply.json())
        before = list(DeviceWait.objects.order_by("pk").values())
        usage = DeviceUse.objects.create(device=self.card, user=self.users[0],
            start_at=AT - timedelta(hours=2), end_at=AT - timedelta(hours=1))
        released = self.client.post(f"/api/uses/{usage.pk}/release/", {},
                                   content_type="application/json", headers=self.headers)
        self.assertEqual(released.status_code, 200)
        release_handoff = MatchHandoff.objects.get(release_event__usage=usage)
        chosen_id = replies[1]["wait"]["id"]
        self.assertEqual(release_handoff.candidate_id, chosen_id)
        request_id = str(uuid4())
        response = self.client.post("/api/applications/", {
            "request_id": request_id, "device_id": self.card.pk, "min_memory_gb": "16",
            "duration_minutes": "30", "start_mode": "now",
        }, content_type="application/json", headers=self.headers)
        self.assertEqual((response.status_code, response.json()["reason_code"]), (409, "HOLD_OVERLAP"))
        handoff = release_handoff
        self.assert_registration_preserved(before)
        self.assertEqual(DeviceUse.objects.count(), 1)
        self.assertEqual(DeviceUseReleaseMatch.objects.count(), 1)
        self.assert_published()
        self.observations.update(join_receipts=replies, release_receipt=released.json(),
            immediate_receipt=response.json(), before_waits=before,
            release_handoff_id=release_handoff.pk, immediate_handoff_id=handoff.pk,
            original_application_id=handoff.application_event_id)

    def test_immediate_handoff_refresh_preserves_received_boundary(self):
        original = self.wait(20)
        request_id = str(uuid4())
        response = self.client.post("/api/applications/", {
            "request_id": request_id, "device_id": self.card.pk, "min_memory_gb": "16",
            "duration_minutes": "30", "start_mode": "now",
        }, content_type="application/json", headers=self.headers)
        self.assertEqual(response.json()["reason_code"], "WAITING_PRIORITY")
        handoff = MatchHandoff.objects.get(application_event__request_id=request_id)
        self.close_allocation_fixture(original)
        self.wait(10, sequence=2, registered_at=AT + timedelta(seconds=1))
        self.clock.return_value = AT + timedelta(minutes=1)
        result = matching.refresh_handoff(handoff.pk)
        self.assertEqual(result["candidate_id"], original.pk)
        self.assertEqual(result["waiting_cutoff_at"], AT.isoformat())
        matching.scan_matching()
        handoff.refresh_from_db()
        self.assertEqual(handoff.candidate_id, original.pk)
        self.assertEqual(handoff.result["waiting_cutoff_at"], AT.isoformat())

    def test_ac10_ac11_ac12_ac15_configured_10_to_12_to_10(self):
        chosen = self.wait(30)
        booking = self.reservation(41)
        before = list(DeviceWait.objects.values())
        self.assertEqual(self.select()["candidate_id"], chosen.pk)
        with override_settings(CLAIM_WINDOW=timedelta(minutes=12)):
            self.assertIsNone(self.select()["candidate_id"])
            booking.start_at += timedelta(minutes=1)
            booking.save(update_fields=["start_at"])
            self.assertEqual(self.select()["candidate_id"], chosen.pk)
        booking.start_at -= timedelta(minutes=1)
        booking.save(update_fields=["start_at"])
        self.assertEqual(self.select()["candidate_id"], chosen.pk)
        self.assertEqual(list(DeviceWait.objects.values()), before)

    def test_registered_duration_survives_lower_new_join_limit_across_all_matching_paths(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.users[1])
        headers = {"X-CSRFToken": client.get("/api/auth/csrf/").json()["csrf_token"],
                   "X-Application-Account": str(self.users[1].pk)}
        payload = {"request_id": str(uuid4()), "device_id": self.card.pk, "duration_minutes": 240}
        with patch("devices.waiting.now", return_value=AT - timedelta(minutes=1)):
            joined = client.post("/api/waits/", payload, content_type="application/json", headers=headers)
        self.assertEqual(joined.status_code, 201)
        entry = DeviceWait.objects.get(pk=joined.json()["wait"]["id"])
        before = list(DeviceWait.objects.values())
        booking = self.reservation(249)
        with override_settings(APPLICATION_MAX_DURATION_MINUTES=120):
            self.assertIsNone(self.select()["candidate_id"])
            self.assertEqual(self.select()["skipped"], [{"wait_id": entry.pk, "reason": "DURATION_DOES_NOT_FIT"}])
            booking.start_at += timedelta(minutes=1)
            booking.save(update_fields=["start_at"])
            self.assertEqual(self.select()["candidate_id"], entry.pk)
            event = self.release_event()
            published = matching.process_event(release_event_id=event.pk)
            self.assertEqual(published["candidate_id"], entry.pk)
            self.assertTrue(published["allocated"])
            matching.scan_matching()
            self.assertEqual(self.generic_handoff().candidate_id, entry.pk)
            immediate = self.client.post("/api/applications/", {
                "request_id": str(uuid4()), "device_id": self.card.pk, "min_memory_gb": "16",
                "duration_minutes": "30", "start_mode": "now",
            }, content_type="application/json", headers=self.headers)
            self.assertEqual((immediate.status_code, immediate.json()["reason_code"]), (409, "HOLD_OVERLAP"))
            replay = client.post("/api/waits/", payload, content_type="application/json", headers=headers)
            self.assertEqual(replay.json(), joined.json())
            self.assert_registration_preserved(before)
            rejected = client.post("/api/waits/", dict(payload, request_id=str(uuid4()), duration_minutes=121),
                                   content_type="application/json", headers=headers)
            self.assertEqual(rejected.status_code, 400)
            self.assertEqual(matching.refresh_handoff(published["handoff_id"]), published)
        self.assert_published()
        self.observations.update(original_join=joined.json(), original_wait=before, original_replay=replay.json(),
                                 published=published, immediate_receipt=immediate.json(), rejected_new=rejected.json())

    def test_only_waiting_and_valid_metadata_no_personal_product_filter(self):
        for status in DeviceWait.Status:
            if status != DeviceWait.Status.WAITING:
                self.wait(1, sequence=1, status=status)
        legacy = self.wait(None, sequence=None, registered_at=None)
        valid = self.wait(20, sequence=108)
        # An owner conflict is checked by 3.4, not an extra 3.2 product filter.
        other = self.device("B")
        self.reservation(0, device=other, user=valid.user)
        before = list(DeviceWait.objects.order_by("pk").values())
        result = self.select()
        self.assertEqual(result["candidate_id"], valid.pk)
        self.assertEqual(list(DeviceWait.objects.order_by("pk").values()), before)
        valid.status = DeviceWait.Status.CLOSED
        valid.save(update_fields=["status"])
        result = self.select()
        self.assertEqual(result["skipped"], [{"wait_id": legacy.pk, "reason": "METADATA_NEEDS_CONFIRMATION"}])

    def test_valid_hold_processing_expiry_and_future_use_truncate_gap(self):
        entry = self.wait(20)
        hold = ClaimHold.objects.create(device=self.card, user=self.users[2], start_at=AT + timedelta(minutes=30),
            end_at=AT + timedelta(minutes=60), visible_at=AT - timedelta(minutes=2), expires_at=AT + timedelta(minutes=8))
        self.assertEqual(self.select()["candidate_id"], entry.pk)
        self.assertEqual(self.select()["gap_end_at"], hold.start_at.isoformat())
        hold.expires_at = AT
        hold.save(update_fields=["expires_at"])
        self.assertIsNone(self.select()["gap_end_at"])
        hold.status = ClaimHold.Status.PROCESSING
        hold.processing_started_at = AT - timedelta(seconds=1)
        hold.processing_deadline_at = AT + timedelta(seconds=30)
        hold.save()
        self.assertEqual(self.select()["gap_end_at"], hold.start_at.isoformat())
        hold.status = ClaimHold.Status.CLOSED
        hold.save(update_fields=["status"])
        future_use = DeviceUse.objects.create(device=self.card, user=self.users[3],
            start_at=AT + timedelta(minutes=29), end_at=AT + timedelta(hours=1))
        self.assertEqual(self.select()["gap_end_at"], future_use.start_at.isoformat())
        self.assertIsNone(self.select()["candidate_id"])

    def test_current_confirmed_reservation_or_hold_has_no_current_gap(self):
        self.wait(1)
        booking = self.reservation(-5)
        self.assertEqual(self.select()["code"], "GAP_OCCUPIED")
        booking.status = Reservation.Status.CLOSED
        booking.save(update_fields=["status"])
        ClaimHold.objects.create(device=self.card, user=self.users[2], start_at=AT,
            end_at=AT + timedelta(minutes=20), visible_at=AT, expires_at=AT + timedelta(minutes=10))
        self.assertEqual(self.select()["code"], "GAP_OCCUPIED")

    def test_event_is_one_retryable_publication_and_refresh_preserves_original(self):
        entry = self.wait(20)
        event = self.release_event()
        first = matching.process_event(release_event_id=event.pk)
        self.assertEqual(first["candidate_id"], entry.pk)
        self.assertTrue(first["allocated"])
        self.clock.return_value += timedelta(minutes=1)
        second = matching.refresh_handoff(first["handoff_id"])
        self.assertEqual(second, first)
        self.assertEqual(MatchHandoff.objects.get(release_event=event).attempts, 1)
        self.assert_published()

    def test_real_release_api_commits_before_matching_and_preserves_duplicate_receipt(self):
        chosen = self.wait(20)
        usage = DeviceUse.objects.create(device=self.card, user=self.users[0],
            start_at=AT - timedelta(hours=2), end_at=AT - timedelta(hours=1))
        post = lambda: self.client.post(f"/api/uses/{usage.pk}/release/", {},
                                       content_type="application/json", headers=self.headers)
        with transaction.atomic():
            first = post()
            self.assertEqual(first.status_code, 200, first.content)
            self.assertFalse(MatchHandoff.objects.exists())
        handoff = MatchHandoff.objects.get(release_event__usage=usage)
        self.assertEqual(handoff.candidate_id, chosen.pk)
        self.assertEqual(post().json(), first.json())
        self.assertEqual(DeviceUseReleaseMatch.objects.count(), 1)
        self.assertEqual(MatchHandoff.objects.count(), 2)
        self.assertEqual(MatchHandoff.objects.filter(release_event__usage=usage).count(), 1)
        self.assert_published()
        self.observations.update(first_receipt=first.json(), duplicate_receipt=post().json(),
                                 event_id=handoff.release_event_id, handoff_id=handoff.pk)

    def test_real_cancel_api_commits_before_matching_and_replays_original_result(self):
        chosen = self.wait(20)
        booking = self.reservation(0, user=self.users[0])
        post = lambda: self.client.post(f"/api/reservations/{booking.pk}/cancel/", {"version": 1},
                                       content_type="application/json", headers=self.headers)
        with transaction.atomic():
            first = post()
            self.assertEqual(first.status_code, 200, first.content)
            self.assertFalse(MatchHandoff.objects.exists())
        self.assertEqual(MatchHandoff.objects.get(cancellation_event__reservation=booking).candidate_id, chosen.pk)
        self.assertEqual(post().json(), first.json())
        matching.scan_matching()
        self.assertEqual(ReservationCancellationMatch.objects.count(), 1)
        self.assertEqual(MatchHandoff.objects.count(), 2)
        self.assertEqual(MatchHandoff.objects.filter(cancellation_event__reservation=booking).count(), 1)
        self.assert_published()
        self.observations.update(first_receipt=first.json(), duplicate_receipt=post().json(),
                                 event_id=ReservationCancellationMatch.objects.get().pk)

    def test_blocked_cancel_scan_reconstructs_original_event_and_retries_after_recovery(self):
        chosen = self.wait(20)
        booking = self.reservation(0, user=self.users[0])
        issue = DeviceIssue.objects.create(device=self.card, kind=DeviceIssue.Kind.FAULT, start_at=AT)
        first = self.client.post(f"/api/reservations/{booking.pk}/cancel/", {"version": 1},
                                 content_type="application/json", headers=self.headers)
        self.assertEqual(first.status_code, 200)
        self.assertFalse(ReservationCancellationMatch.objects.exists())
        matching.scan_matching()
        event = ReservationCancellationMatch.objects.get()
        handoff = MatchHandoff.objects.get(cancellation_event=event)
        self.assertEqual(event.created_at, AT)
        self.assertEqual(handoff.result["code"], "HANDOFF_BLOCKED")
        blocked_snapshot = handoff.result.copy()
        issue.recovered_at = AT
        issue.save(update_fields=["recovered_at"])
        self.clock.return_value = AT + timedelta(minutes=1)
        matching.scan_matching()
        handoff.refresh_from_db()
        self.assertEqual(handoff.candidate_id, chosen.pk)
        self.assertEqual(handoff.result["gap_start_at"], self.clock.return_value.isoformat())
        replay = self.client.post(f"/api/reservations/{booking.pk}/cancel/", {"version": 1},
                                  content_type="application/json", headers=self.headers)
        self.assertEqual(replay.json(), first.json())
        self.assertEqual((ReservationCancellationMatch.objects.count(), MatchHandoff.objects.count()), (1, 2))
        self.assertEqual(MatchHandoff.objects.filter(cancellation_event=event).count(), 1)
        self.assert_published()
        self.observations.update(first_receipt=first.json(), duplicate_receipt=replay.json(),
                                 event_id=event.pk, handoff_id=handoff.pk,
                                 blocked_snapshot=blocked_snapshot, recovered_snapshot=handoff.result)

    def test_failed_postcommit_matching_keeps_success_receipt_and_scan_recovers(self):
        self.wait(20)
        usage = DeviceUse.objects.create(device=self.card, user=self.users[0],
            start_at=AT - timedelta(hours=2), end_at=AT - timedelta(hours=1))
        with patch("devices.matching.process_event", side_effect=RuntimeError("matching unavailable")):
            with self.assertLogs("django.db.backends.base", level="ERROR"):
                response = self.client.post(f"/api/uses/{usage.pk}/release/", {},
                                           content_type="application/json", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(DeviceUseReleaseMatch.objects.count(), 1)
        self.assertFalse(MatchHandoff.objects.exists())
        output = StringIO()
        call_command("scan_matching", once=True, stdout=output)
        self.assertEqual(json.loads(output.getvalue())[0]["code"], "CLAIM_PUBLISHED")
        self.assertEqual(MatchHandoff.objects.count(), 2)
        self.assert_published()

    def worker(self, function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        finally:
            connections.close_all()

    def wait_for_gpu_block(self, pid):
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            owner = cursor.fetchone()[0]
            deadline = monotonic() + 5
            while monotonic() < deadline:
                cursor.execute("SELECT pg_blocking_pids(%s)", [pid])
                if owner in cursor.fetchone()[0]:
                    return
                sleep(0.01)
        self.fail("matching worker did not wait on the independent GPU lock")

    def test_waiting_for_gpu_rechecks_latest_schedule_and_candidate_state(self):
        old = self.wait(20)
        later = self.wait(10, sequence=2)
        event = self.release_event()
        admitted = Queue()

        def process():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                admitted.put(cursor.fetchone()[0])
            return matching.process_event(release_event_id=event.pk)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Device.objects.select_for_update(no_key=True).get(pk=self.card.pk)
                future = pool.submit(self.worker, process)
                self.wait_for_gpu_block(admitted.get(timeout=5))
                old.status = DeviceWait.Status.CANCELLED
                old.save(update_fields=["status"])
                self.reservation(20)
                self.clock.return_value = AT + timedelta(seconds=1)
            result = future.result(timeout=5)
        # Only 19:59 remains after the lock; even the 10 minute wait no longer fits.
        self.assertIsNone(result["candidate_id"])
        self.assertEqual(result["checked_at"], (AT + timedelta(seconds=1)).isoformat())
        self.assertEqual(result["skipped"], [{"wait_id": later.pk, "reason": "DURATION_DOES_NOT_FIT"}])
        old.refresh_from_db()
        self.assertEqual(old.status, DeviceWait.Status.CANCELLED)

    def test_parallel_same_event_keeps_one_handoff(self):
        chosen = self.wait(20)
        event = self.release_event()
        barrier = Barrier(3)

        def process():
            barrier.wait(timeout=5)
            return matching.process_event(release_event_id=event.pk)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.worker, process)
            second = pool.submit(self.worker, process)
            barrier.wait(timeout=5)
            first, second = first.result(timeout=5), second.result(timeout=5)
        self.assertEqual(first["handoff_id"], second["handoff_id"])
        self.assertEqual(first["candidate_id"], chosen.pk)
        self.assertEqual(MatchHandoff.objects.get(release_event=event).attempts, 1)
        self.assert_published()

    def generic_handoff(self, device=None):
        return MatchHandoff.objects.get(device=device or self.card, release_event__isnull=True,
            cancellation_event__isnull=True, application_event__isnull=True)

    def test_generic_handoff_keeps_id_and_refreshes_after_event_and_new_wait(self):
        old = self.wait(20)
        matching.scan_matching()
        original = self.generic_handoff()
        self.assertEqual(original.candidate_id, old.pk)
        self.close_allocation_fixture(old)
        event = self.release_event()
        new = self.wait(10, sequence=2, registered_at=AT + timedelta(seconds=1))
        self.clock.return_value = AT + timedelta(minutes=1)
        matching.scan_matching()
        refreshed = self.generic_handoff()
        self.assertEqual(refreshed.pk, original.pk)
        self.assertEqual(refreshed.candidate_id, new.pk)
        self.assertEqual(refreshed.checked_at, self.clock.return_value)
        self.assertEqual(MatchHandoff.objects.filter(release_event=event).count(), 1)
        self.assertTrue(refreshed.result["allocated"])

    def test_generic_snapshot_finds_new_wait_beyond_historical_application_cutoff(self):
        old = self.wait(20)
        request_id = str(uuid4())
        self.client.post("/api/applications/", {
            "request_id": request_id, "device_id": self.card.pk, "min_memory_gb": "16",
            "duration_minutes": "30", "start_mode": "now",
        }, content_type="application/json", headers=self.headers)
        application_handoff = MatchHandoff.objects.get(application_event__request_id=request_id)
        matching.scan_matching()
        generic = self.generic_handoff()
        self.close_allocation_fixture(old)
        later = self.wait(10, sequence=2, registered_at=AT + timedelta(seconds=1))
        self.clock.return_value = AT + timedelta(minutes=1)
        matching.scan_matching()
        application_handoff.refresh_from_db()
        generic.refresh_from_db()
        self.assertEqual(application_handoff.candidate_id, old.pk)
        self.assertEqual(application_handoff.result["waiting_cutoff_at"], AT.isoformat())
        self.assertEqual(generic.pk, self.generic_handoff().pk)
        self.assertEqual(generic.candidate_id, later.pk)
        self.assertEqual(generic.checked_at, self.clock.return_value)

    def test_many_history_events_share_one_gap_and_received_boundary_selection(self):
        self.wait(20)
        with transaction.atomic():
            for _ in range(3):
                self.client.post("/api/applications/", {
                    "request_id": str(uuid4()), "device_id": self.card.pk, "min_memory_gb": "16",
                    "duration_minutes": "30", "start_mode": "now",
                }, content_type="application/json", headers=self.headers)
        for _ in range(5):
            self.release_event()
        with patch("devices.matching.current_gap", wraps=matching.current_gap) as gap_read, \
                patch("devices.matching._choose_candidate", wraps=matching._choose_candidate) as choose, \
                CaptureQueriesContext(connection) as queries:
            results = matching.scan_matching()
        self.assertEqual(gap_read.call_count, 1)
        self.assertEqual(choose.call_count, 2)  # one generic + one shared received_at
        self.assertEqual(len(results), 9)  # generic + five events + three applications
        # 3.4先执行共享领取到点服务；按真实候选枚举SQL核对原EXISTS约束。
        enumerations = [item["sql"] for item in queries
                        if 'FROM "devices_device"' in item["sql"] and "EXISTS" in item["sql"]]
        self.assertEqual(len(enumerations), 1)
        self.assertNotIn("LEFT OUTER JOIN", enumerations[0])
        self.assertEqual(DeviceUseReleaseMatch.objects.count(), 5)
        self.assertEqual(MatchHandoff.objects.filter(release_event__isnull=False).count(), 5)
        self.assertEqual({row.checked_at for row in MatchHandoff.objects.all()}, {AT})

    def test_postcommit_callbacks_return_success_while_candidate_account_or_wait_is_locked(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            for operation in ("release", "cancel"):
                for lock_kind in ("account", "wait"):
                    with self.subTest(operation=operation, locked=lock_kind):
                        card = self.device(f"{operation}-{lock_kind}")
                        waiting = self.wait(20, device=card)
                        if operation == "release":
                            record = DeviceUse.objects.create(device=card, user=self.users[0],
                                start_at=AT - timedelta(hours=2), end_at=AT - timedelta(hours=1))
                            url, payload = f"/api/uses/{record.pk}/release/", {}
                        else:
                            record = self.reservation(0, device=card, user=self.users[0])
                            url, payload = f"/api/reservations/{record.pk}/cancel/", {"version": 1}
                        with transaction.atomic():
                            records = (get_user_model().objects.filter(pk=waiting.user_id)
                                       if lock_kind == "account" else DeviceWait.objects.filter(pk=waiting.pk))
                            list(records.select_for_update(no_key=True))
                            started = monotonic()
                            response = pool.submit(self.worker, self.client.post, url, payload,
                                content_type="application/json", headers=self.headers).result(timeout=2)
                            self.assertLess(monotonic() - started, 2)
                            self.assertEqual(response.status_code, 200, response.content)
                            self.assertFalse(MatchHandoff.objects.filter(device=card).exists())
                        matching.scan_matching()
                        self.assertEqual(self.generic_handoff(card).candidate_id, waiting.pk)
                        events = (DeviceUseReleaseMatch.objects.filter(usage=record) if operation == "release"
                                  else ReservationCancellationMatch.objects.filter(reservation=record))
                        self.assertEqual(events.count(), 1)

    def test_scan_account_or_business_lock_rolls_back_whole_card_and_continues_other_card(self):
        waiting = self.wait(20)
        other = self.device("B")
        next_wait = self.wait(10, device=other, user=self.users[2])
        with ThreadPoolExecutor(max_workers=1) as pool:
            for lock_kind in ("account", "wait", "handoff"):
                with self.subTest(locked=lock_kind):
                    matching.scan_matching()
                    original = self.generic_handoff()
                    before = MatchHandoff.objects.values().get(pk=original.pk)
                    self.clock.return_value += timedelta(seconds=1)
                    with transaction.atomic():
                        records = (get_user_model().objects.filter(pk=waiting.user_id) if lock_kind == "account"
                                   else DeviceWait.objects.filter(pk=waiting.pk) if lock_kind == "wait"
                                   else MatchHandoff.objects.filter(pk=original.pk))
                        list(records.select_for_update(no_key=True))
                        results = pool.submit(self.worker, matching.scan_matching).result(timeout=2)
                        self.assertEqual(results[0]["code"], "MATCH_BUSY")
                        self.assertEqual(results[1]["candidate_id"], next_wait.pk)
                        self.assertEqual(MatchHandoff.objects.values().get(pk=original.pk), before)
                    matching.scan_matching()
                    original.refresh_from_db()
                    self.assertEqual(original.checked_at, self.clock.return_value)
                    self.assertEqual(original.candidate_id, waiting.pk)

    def test_database_failure_rolls_back_one_card_and_keeps_scanning_then_recovers(self):
        self.wait(20)
        cancelled = self.reservation(0, status=Reservation.Status.CANCELLED,
                                     cancelled_at=AT, cancellation_result={})
        other = self.device("B")
        next_wait = self.wait(10, device=other, user=self.users[2])
        save = matching._save_handoff

        def fail_after_generic(device, checked_at, **kwargs):
            if device.pk == self.card.pk and kwargs.get("cancellation") is not None:
                raise OperationalError("retryable per-card database failure")
            return save(device, checked_at, **kwargs)

        with patch("devices.matching._save_handoff", side_effect=fail_after_generic), \
                self.assertLogs("devices.matching", level="ERROR"):
            results = matching.scan_matching()
        self.assertEqual(results[0]["code"], "DATABASE_ERROR")
        self.assertEqual(results[1]["candidate_id"], next_wait.pk)
        self.assertFalse(MatchHandoff.objects.filter(device=self.card).exists())
        self.assertFalse(ReservationCancellationMatch.objects.filter(reservation=cancelled).exists())
        matching.scan_matching()
        self.assertEqual(self.generic_handoff().candidate_id, DeviceWait.objects.get(device=self.card).pk)
        self.assertEqual(ReservationCancellationMatch.objects.filter(reservation=cancelled).count(), 1)
        with patch("devices.matching.current_gap", side_effect=ValueError("programming error")):
            with self.assertRaisesMessage(ValueError, "programming error"):
                matching.scan_matching()
        for error in (ProgrammingError("schema error"), IntegrityError("constraint error")):
            with self.subTest(error=type(error).__name__), \
                    patch("devices.matching.current_gap", side_effect=error):
                with self.assertRaises(type(error)):
                    matching.scan_matching()

    def test_snapshot_lock_is_acquired_before_recheck_time_for_event_and_refresh(self):
        self.wait(20)
        self.reservation(30)
        event = self.release_event()
        request_id = str(uuid4())
        with patch("devices.matching.refresh_handoff"):
            self.client.post("/api/applications/", {
            "request_id": request_id, "device_id": self.card.pk, "min_memory_gb": "16",
            "duration_minutes": "20", "start_mode": "now",
        }, content_type="application/json", headers=self.headers)
        event_result = matching.process_event(release_event_id=event.pk)
        application_handoff = MatchHandoff.objects.get(application_event__request_id=request_id)
        cases = (
            (event_result["handoff_id"], lambda: matching.process_event(release_event_id=event.pk)),
            (self.generic_handoff().pk, lambda: matching.refresh_handoff(self.generic_handoff().pk)),
            (application_handoff.pk, lambda: matching.refresh_handoff(application_handoff.pk)),
        )
        admitted = Queue()
        with ThreadPoolExecutor(max_workers=1) as pool:
            for handoff_id, action in cases:
                with self.subTest(handoff=handoff_id):
                    self.clock.return_value = AT

                    def process():
                        with connection.cursor() as cursor:
                            cursor.execute("SELECT pg_backend_pid()")
                            admitted.put(cursor.fetchone()[0])
                        return action()

                    with transaction.atomic():
                        MatchHandoff.objects.select_for_update().get(pk=handoff_id)
                        future = pool.submit(self.worker, process)
                        self.wait_for_gpu_block(admitted.get(timeout=5))
                        self.clock.return_value = AT + timedelta(minutes=1)
                    result = future.result(timeout=5)
                    if handoff_id == event_result["handoff_id"]:
                        self.assertEqual(result, event_result)
                    elif handoff_id == application_handoff.pk and result["allocated"]:
                        self.assertEqual(result["allocation_id"], event_result["allocation_id"])
                        self.assertEqual(result["checked_at"], AT.isoformat())
                    else:
                        self.assertEqual(result["checked_at"], self.clock.return_value.isoformat())

    def test_nonblocking_event_snapshot_lock_rolls_back_all_snapshot_writes(self):
        self.wait(20)
        event = self.release_event()
        handoff_id = matching.process_event(release_event_id=event.pk)["handoff_id"]
        before = list(MatchHandoff.objects.order_by("pk").values())
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                MatchHandoff.objects.select_for_update().get(pk=handoff_id)
                result = pool.submit(self.worker, matching.process_event,
                                     release_event_id=event.pk, nowait=True).result(timeout=2)
                self.assertEqual(result["code"], "MATCH_BUSY")
                self.assertEqual(list(MatchHandoff.objects.order_by("pk").values()), before)

    def test_closed_wait_business_lock_does_not_block_current_wait(self):
        historical = self.wait(20, status=DeviceWait.Status.CLOSED, user=self.users[2])
        current = self.wait(10, sequence=2)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                DeviceWait.objects.select_for_update().get(pk=historical.pk)
                results = pool.submit(self.worker, matching.scan_matching).result(timeout=2)
                self.assertEqual(results[0]["candidate_id"], current.pk)
        self.assertEqual(self.generic_handoff().candidate_id, current.pk)

    def test_once_command_exits_error_after_processing_other_cards_and_printing_results(self):
        self.wait(20)
        other = self.device("B")
        current = self.wait(10, device=other, user=self.users[2])
        save = matching._save_handoff

        def transient_failure(device, checked_at, **kwargs):
            if device.pk == self.card.pk:
                raise OperationalError("database temporarily unavailable")
            return save(device, checked_at, **kwargs)

        output, errors = StringIO(), StringIO()
        with patch("devices.matching._save_handoff", side_effect=transient_failure), \
                patch("sys.stdout", output), patch("sys.stderr", errors), \
                self.assertLogs("devices.matching", level="ERROR"):
            with self.assertRaises(SystemExit) as exited:
                ScanMatchingCommand().run_from_argv(["manage.py", "scan_matching", "--once"])
        self.assertEqual(exited.exception.code, 1)
        results = json.loads(output.getvalue())
        self.assertEqual(results[0]["code"], "DATABASE_ERROR")
        self.assertEqual(results[1]["candidate_id"], current.pk)
        self.assertEqual(self.generic_handoff(other).candidate_id, current.pk)
        self.assertFalse(MatchHandoff.objects.filter(device=self.card).exists())

    def test_once_command_busy_results_are_successful_deferrals(self):
        output = StringIO()
        with patch("devices.management.commands.scan_matching.scan_matching", return_value=[
            {"device_id": 1, "code": "MATCH_BUSY"}, {"device_id": 2, "code": "GPU_LOCKED"},
        ]):
            call_command("scan_matching", once=True, stdout=output)
        self.assertEqual(len(json.loads(output.getvalue())), 2)

    def test_daemon_command_runs_second_round_and_refreshes_same_generic_snapshot(self):
        old = self.wait(20)
        rounds = []

        def next_round(interval):
            current = self.generic_handoff()
            rounds.append((current.pk, current.candidate_id, current.checked_at))
            if len(rounds) == 1:
                old.status = DeviceWait.Status.CLOSED
                old.save(update_fields=["status"])
                self.wait(10, sequence=2)
                self.clock.return_value = AT + timedelta(minutes=1)
            else:
                raise KeyboardInterrupt

        with patch("devices.management.commands.scan_matching.sleep", side_effect=next_round):
            call_command("scan_matching", stdout=StringIO())
        self.assertEqual(len(rounds), 2)
        self.assertEqual(rounds[0][0], rounds[1][0])
        self.assertEqual(rounds[0][1], old.pk)
        self.assertNotEqual(rounds[0][1], rounds[1][1])
        self.assertEqual((rounds[0][2], rounds[1][2]), (AT, AT + timedelta(minutes=1)))

    def test_daemon_command_continues_after_transient_failed_round(self):
        current = self.wait(10)
        scan = matching.scan_matching
        calls = []

        def fail_then_scan():
            calls.append(True)
            if len(calls) == 1:
                raise OperationalError("temporary connection loss")
            return scan()

        with patch("devices.management.commands.scan_matching.scan_matching", side_effect=fail_then_scan), \
                patch("devices.management.commands.scan_matching.sleep", side_effect=[None, KeyboardInterrupt]), \
                self.assertLogs("devices.management.commands.scan_matching", level="ERROR"):
            call_command("scan_matching", stdout=StringIO())
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.generic_handoff().candidate_id, current.pk)

    def test_daemon_command_propagates_nonretryable_operational_error(self):
        class AuthenticationFailure(Exception):
            sqlstate = "28P01"

        error = OperationalError("database credentials rejected")
        error.__cause__ = AuthenticationFailure()
        with patch("devices.management.commands.scan_matching.scan_matching", side_effect=error) as scan, \
                patch("devices.management.commands.scan_matching.sleep") as scan_sleep:
            with self.assertRaises(OperationalError) as raised:
                call_command("scan_matching", stdout=StringIO())
        self.assertIs(raised.exception, error)
        scan.assert_called_once_with()
        scan_sleep.assert_not_called()

    def subprocess_environment(self):
        database = connection.settings_dict
        # A child must inherit the CURRENT TEST connection, never POSTGRES_DB
        # from the parent process environment (which points to the control DB).
        from django.conf import settings
        actual_name = database["NAME"]
        base_name = settings.DATABASES["default"]["TEST"]["NAME"]
        self.assertTrue(actual_name == base_name or re.fullmatch(re.escape(base_name) + r"_[1-9][0-9]*", actual_name),
                        "Child target must be this test database or a Django numbered parallel clone")
        self.assertNotEqual(actual_name, os.environ.get("POSTGRES_DB"), "Child target cannot be the parent control DB")
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            self.assertEqual(cursor.fetchone()[0], actual_name)
        child_env = os.environ.copy()
        child_env.update({
            "POSTGRES_DB": database["NAME"], "POSTGRES_USER": database["USER"],
            "POSTGRES_PASSWORD": database["PASSWORD"], "POSTGRES_HOST": database["HOST"],
            "POSTGRES_PORT": str(database["PORT"]), "APPLICATION_RECOVERY_AUTOSTART": "0",
            "DJANGO_SETTINGS_MODULE": "config.settings",
        })
        return child_env

    def test_real_process_exit_after_api_commit_before_callback_and_new_scan_process_recovers(self):
        crash_script = r'''
import json, os, sys
from datetime import datetime
from unittest.mock import patch
import django
django.setup()
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import Client, override_settings
params = json.loads(sys.argv[1])
with connection.cursor() as cursor:
    cursor.execute("SELECT current_database()")
    assert cursor.fetchone()[0] == os.environ["POSTGRES_DB"]
client = Client(enforce_csrf_checks=True)
client.force_login(get_user_model().objects.get(pk=params["user_id"]))
with override_settings(ALLOWED_HOSTS=["testserver"]):
    csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
    with patch("devices.uses.now", return_value=datetime.fromisoformat(params["at"])), \
         patch("devices.cancellations.now", return_value=datetime.fromisoformat(params["at"])):
        with transaction.atomic():
            transaction.on_commit(lambda: os._exit(23))
            response = client.post(params["url"], params["payload"], content_type="application/json",
                headers={"X-CSRFToken": csrf, "X-Application-Account": str(params["user_id"])})
            assert response.status_code == 200, response.content
            print(json.dumps({"http_status": response.status_code, "receipt": response.json()}), flush=True)
raise RuntimeError("expected immediate process exit after commit")
'''
        scan_script = r'''
import os, sys
from datetime import datetime
from unittest.mock import patch
import django
django.setup()
from django.core.management import call_command
from django.db import connection
with connection.cursor() as cursor:
    cursor.execute("SELECT current_database()")
    assert cursor.fetchone()[0] == os.environ["POSTGRES_DB"]
with patch("devices.matching.now", return_value=datetime.fromisoformat(sys.argv[1])):
    call_command("scan_matching", once=True)
'''
        child_env = self.subprocess_environment()
        observations = []
        for operation in ("release", "cancel"):
            with self.subTest(operation=operation):
                card = self.device(f"process-{operation}")
                current = self.wait(20, device=card)
                if operation == "release":
                    record = DeviceUse.objects.create(device=card, user=self.users[0],
                        start_at=AT - timedelta(hours=2), end_at=AT - timedelta(hours=1))
                    url, payload = f"/api/uses/{record.pk}/release/", {}
                else:
                    record = self.reservation(0, device=card, user=self.users[0])
                    url, payload = f"/api/reservations/{record.pk}/cancel/", {"version": 1}
                parameters = {"user_id": self.users[0].pk, "url": url, "payload": payload, "at": AT.isoformat()}
                crashed = subprocess.run([sys.executable, "-c", crash_script, json.dumps(parameters)],
                    cwd=Path(__file__).resolve().parents[1], env=child_env, capture_output=True, text=True, timeout=15)
                self.assertEqual(crashed.returncode, 23, crashed.stderr)
                self.assertFalse(MatchHandoff.objects.filter(device=card).exists())
                events = (DeviceUseReleaseMatch.objects.filter(usage=record) if operation == "release"
                          else ReservationCancellationMatch.objects.filter(reservation=record))
                self.assertEqual(events.count(), 1)
                event_id = events.get().pk
                scans = []
                source = {"release_event_id": event_id} if operation == "release" else {"cancellation_event_id": event_id}
                for attempt in range(2):
                    scanned = subprocess.run([sys.executable, "-c", scan_script,
                        (AT + timedelta(minutes=1, seconds=attempt)).isoformat()],
                        cwd=Path(__file__).resolve().parents[1], env=child_env,
                        capture_output=True, text=True, timeout=15)
                    self.assertEqual(scanned.returncode, 0, scanned.stderr)
                    handoff = MatchHandoff.objects.get(**source)
                    self.assertEqual(handoff.candidate_id, current.pk)
                    self.assertEqual(events.count(), 1)
                    self.assertEqual(MatchHandoff.objects.filter(**source).count(), 1)
                    scans.append({"handoff_id": handoff.pk, "stdout": scanned.stdout})
                self.assertEqual(scans[0]["handoff_id"], scans[1]["handoff_id"])
                observations.append({"operation": operation, "event_id": event_id,
                                     "crash_stdout": crashed.stdout, "scans": scans})
        self.observations["real_process_restart"] = observations
        self.assert_published()

    def test_scan_skips_locked_card_processes_next_and_recovers_next_pass(self):
        self.wait(20)
        other = self.device("B")
        chosen = self.wait(20, device=other)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Device.objects.select_for_update(no_key=True).get(pk=self.card.pk)
                results = pool.submit(self.worker, matching.scan_matching).result(timeout=5)
                self.assertEqual(results[0], {"device_id": self.card.pk, "code": "GPU_LOCKED"})
                self.assertEqual(results[1]["candidate_id"], chosen.pk)
                self.assertFalse(MatchHandoff.objects.filter(device=self.card).exists())
        matching.scan_matching()
        self.assertEqual(MatchHandoff.objects.count(), 2)
        matching.scan_matching()
        self.assertEqual(MatchHandoff.objects.count(), 2)
        self.assert_published()

    def test_prior_wait_received_boundary_allows_only_oversized_or_later_wait(self):
        self.reservation(60)
        self.wait(90)
        self.wait(20, sequence=2, registered_at=AT + timedelta(microseconds=1))
        response = self.client.post("/api/applications/", {
            "request_id": str(uuid4()), "device_id": self.card.pk, "min_memory_gb": "16",
            "duration_minutes": "30", "start_mode": "now",
        }, content_type="application/json", headers=self.headers)
        self.assertEqual((response.status_code, response.json()["reason_code"]), (409, "MATCH_CLOCK_UNCERTAIN"))
        self.assertFalse(DeviceUse.objects.exists())
        self.assert_unallocated()
