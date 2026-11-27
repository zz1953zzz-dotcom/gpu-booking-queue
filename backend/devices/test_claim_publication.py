"""3.3：真实事务、本人读取、发布失败、独立连接和时钟边界。"""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from time import monotonic
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import IntegrityError, OperationalError, ProgrammingError, connection, connections, transaction
from django.test import Client, TransactionTestCase, override_settings

from . import matching
from .management.commands.scan_matching import Command as ScanMatchingCommand
from .models import (ClaimAllocation, ClaimHold, ClaimNotification, Device, DeviceIssue,
    DeviceUse, DeviceUseReleaseMatch, DeviceWait, MatchHandoff, Reservation, ReservationCancellationMatch, Server)


AT = datetime(2026, 12, 31, 7, 0, tzinfo=UTC)


@override_settings(APPLICATION_RECOVERY_AUTOSTART=False)
class ClaimPublicationTests(TransactionTestCase):
    def setUp(self):
        members = Group.objects.create(name="member")
        self.users = [get_user_model().objects.create_user(f"publish-{index}") for index in range(5)]
        for user in self.users:
            user.groups.add(members)
        self.server = Server.objects.create(name="领取发布")
        self.card = Device.objects.create(server=self.server, gpu_identifier="GPU-0", memory_gb=24)
        self.clock = self.enterContext(patch("devices.matching.now", return_value=AT))
        for module in ("views", "reservations", "uses", "cancellations", "search"):
            self.enterContext(patch(f"devices.{module}.now", return_value=AT))
        self.observations = {}

    def tearDown(self):
        destination = os.environ.get("STORY33_EVIDENCE_DIR")
        if destination:
            path = Path(destination)
            path.mkdir(parents=True, exist_ok=True)
            data = {model.__name__: list(model.objects.order_by("pk").values()) for model in (
                DeviceWait, ClaimAllocation, ClaimHold, ClaimNotification, MatchHandoff,
                DeviceUseReleaseMatch, ReservationCancellationMatch, DeviceIssue, DeviceUse, Reservation)}
            data["observations"] = self.observations
            (path / f"{self._testMethodName}.json").write_text(json.dumps(data, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
        super().tearDown()

    def wait(self, duration=50, index=1, **fields):
        return DeviceWait.objects.create(**({"device": self.card, "user": self.users[index],
            "registered_at": AT - timedelta(minutes=10-index), "duration_minutes": duration, "sequence": index} | fields))

    def event(self, **fields):
        use = DeviceUse.objects.create(device=self.card, user=self.users[0], start_at=AT-timedelta(hours=2),
            end_at=AT-timedelta(hours=1), released_at=AT)
        return DeviceUseReleaseMatch.objects.create(**({"usage": use, "created_at": AT, "ready_at": AT} | fields))

    def api_client(self, index=1):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.users[index])
        headers = {"X-CSRFToken": client.get("/api/auth/csrf/").json()["csrf_token"],
                   "X-Application-Account": str(self.users[index].pk)}
        return client, headers

    def worker(self, function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        finally:
            connections.close_all()

    def test_atomic_publication_10_minute_hold_read_only_details_and_immutable_retries(self):
        waiting = self.wait()
        event = self.event()
        before = (waiting.registered_at, waiting.sequence, waiting.duration_minutes)
        first = matching.process_event(release_event_id=event.pk)
        allocation = ClaimAllocation.objects.get()
        self.assertTrue(first["allocated"])
        self.assertEqual(allocation.expires_at, AT+timedelta(minutes=10))
        self.assertEqual(allocation.hold.end_at, AT+timedelta(minutes=60))
        self.assertEqual(ClaimNotification.objects.get().visible_at, AT)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, "READY")
        self.assertEqual((waiting.registered_at, waiting.sequence, waiting.duration_minutes), before)
        client, headers = self.api_client()
        url = f"/api/claim-allocations/{allocation.pk}/"
        payload = client.get("/api/waits/", headers=headers).json()
        self.assertEqual(payload["waits"][0]["allocation"]["id"], allocation.pk)
        detail = client.get(url, headers=headers)
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.json()["within_window"])
        self.assertIn("尚未登记开始", detail.json()["message"])
        self.assertEqual(client.post(url, {}, content_type="application/json", headers=headers).status_code, 405)
        other, other_headers = self.api_client(2)
        self.assertEqual(other.get(url, headers=other_headers).status_code, 404)
        self.assertEqual(client.get(url, headers={"X-Application-Account": str(self.users[2].pk)}).status_code, 409)
        self.clock.return_value = AT+timedelta(minutes=2)
        self.assertEqual(matching.process_event(release_event_id=event.pk), first)
        matching.scan_matching()
        self.assertEqual((ClaimAllocation.objects.count(), ClaimHold.objects.count(), ClaimNotification.objects.count()), (1,1,1))
        self.assertEqual(DeviceUse.objects.count(), 1)
        self.observations.update(first=first, list=payload, detail=detail.json())

    def test_notification_failure_rolls_back_and_retry_scan_share_one_publication(self):
        waiting = self.wait()
        event = self.event()
        before = DeviceWait.objects.values().get(pk=waiting.pk)
        with patch("devices.matching.write_claim_notification", side_effect=matching.ClaimPublicationError("通知确定失败")):
            with self.assertRaises(matching.ClaimPublicationError):
                matching.process_event(release_event_id=event.pk)
        self.assertEqual(DeviceWait.objects.values().get(pk=waiting.pk), before)
        self.assertEqual((ClaimHold.objects.count(), ClaimAllocation.objects.count(), ClaimNotification.objects.count()), (0,0,0))
        self.assertFalse(MatchHandoff.objects.exists())
        self.assertEqual(DeviceUseReleaseMatch.objects.count(), 1)
        barrier = Barrier(3)
        def retry():
            barrier.wait(timeout=5)
            return matching.process_event(release_event_id=event.pk)
        def scan():
            barrier.wait(timeout=5)
            return matching.scan_matching()
        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.submit(self.worker, retry), pool.submit(self.worker, scan)
            barrier.wait(timeout=5)
            self.observations.update(retry=a.result(timeout=10), scan=b.result(timeout=10))
        matching.scan_matching()
        self.assertEqual((ClaimHold.objects.count(), ClaimAllocation.objects.count(), ClaimNotification.objects.count()), (1,1,1))
        self.assertEqual(MatchHandoff.objects.filter(release_event=event).count(), 1)

    def test_slow_notification_uses_final_publication_time_and_rechecks_full_gap(self):
        self.wait(30)
        event = self.event()
        writer = matching.write_claim_notification
        def slow(allocation):
            result = writer(allocation)
            self.clock.return_value = AT+timedelta(seconds=3)
            return result
        with patch("devices.matching.write_claim_notification", side_effect=slow):
            matching.process_event(release_event_id=event.pk)
        allocation = ClaimAllocation.objects.get()
        self.assertEqual(allocation.visible_at, AT+timedelta(seconds=3))
        self.assertEqual(allocation.expires_at, AT+timedelta(minutes=10, seconds=3))
        self.assertEqual(allocation.hold.end_at, AT+timedelta(minutes=40, seconds=3))
        self.assertEqual(allocation.notification.visible_at, allocation.visible_at)
        # 另一张卡只有恰好40分钟；慢通知使完整时段放不下，应整笔回滚。
        card = Device.objects.create(server=self.server, gpu_identifier="slow-boundary", memory_gb=24)
        self.wait(30, index=2, device=card)
        Reservation.objects.create(device=card, user=self.users[0], start_at=AT+timedelta(minutes=40), end_at=AT+timedelta(hours=2))
        self.clock.return_value = AT
        with patch("devices.matching.write_claim_notification", side_effect=slow):
            results = matching.scan_matching()
        self.assertEqual(results[-1]["code"], "PUBLICATION_RECHECK_CHANGED")
        self.assertFalse(ClaimAllocation.objects.filter(wait__device=card).exists())
        self.assertEqual(DeviceWait.objects.get(device=card).status, "WAITING")

    def test_actual_overlap_is_consistent_for_search_and_scheduled_application(self):
        self.wait()
        matching.process_event(release_event_id=self.event().pk)
        client, headers = self.api_client(2)
        payload = {"request_id": str(uuid4()), "device_id": self.card.pk, "min_memory_gb": "16",
            "duration_minutes": "30", "start_mode": "scheduled", "start_at": (AT+timedelta(minutes=40)).isoformat()}
        response = client.post("/api/applications/", payload, content_type="application/json", headers=headers)
        self.assertEqual(response.status_code, 409)
        conflict = next(row for row in response.json()["conflicts"] if row["code"] == "HOLD_OVERLAP")
        self.assertEqual(conflict["overlap"], {"start_at": (AT+timedelta(minutes=40)).isoformat(), "end_at": (AT+timedelta(minutes=60)).isoformat()})
        query = {key:value for key,value in payload.items() if key not in {"request_id", "device_id"}}
        searched = client.get("/api/devices/search/", query)
        self.assertEqual(searched.status_code, 200, searched.content)
        self.assertIn("HOLD_OVERLAP", searched.content.decode())
        self.observations.update(application=response.json(), search=searched.json())

    def test_expired_old_hold_does_not_prevent_new_round_and_old_source_replays_original(self):
        first_wait = self.wait()
        first_event = self.event()
        original = matching.process_event(release_event_id=first_event.pk)
        second_wait = self.wait(20, index=2)
        self.clock.return_value = AT+timedelta(minutes=10)
        matching.scan_matching()
        self.assertEqual(ClaimAllocation.objects.count(), 2)
        first_wait.refresh_from_db()
        second_wait.refresh_from_db()
        self.assertEqual((first_wait.status, second_wait.status), ("READY", "READY"))
        self.assertEqual(matching.process_event(release_event_id=first_event.pk), original)
        self.assertEqual(ClaimAllocation.objects.get(wait=second_wait).visible_at, self.clock.return_value)
        self.assertEqual(ClaimAllocation.objects.get(wait=second_wait).eligible_since, self.clock.return_value)

    def test_new_windows_10_to_12_to_10_preserve_existing_deadlines_and_41_42_boundary(self):
        self.wait(30)
        original = matching.process_event(release_event_id=self.event().pk)
        old = ClaimAllocation.objects.get()
        with override_settings(CLAIM_WINDOW=timedelta(minutes=12)):
            card = Device.objects.create(server=self.server, gpu_identifier="12", memory_gb=24)
            self.wait(30, index=2, device=card)
            booking = Reservation.objects.create(device=card, user=self.users[0], start_at=AT+timedelta(minutes=41), end_at=AT+timedelta(hours=2))
            matching.scan_matching()
            self.assertFalse(ClaimAllocation.objects.filter(wait__device=card).exists())
            booking.start_at += timedelta(minutes=1)
            booking.save(update_fields=["start_at"])
            matching.scan_matching()
            twelve = ClaimAllocation.objects.get(wait__device=card)
            self.assertEqual((twelve.window_seconds, twelve.expires_at), (720, AT+timedelta(minutes=12)))
        card = Device.objects.create(server=self.server, gpu_identifier="10-again", memory_gb=24)
        self.wait(30, index=3, device=card)
        matching.scan_matching()
        self.assertEqual(ClaimAllocation.objects.get(wait__device=card).window_seconds, 600)
        old.refresh_from_db()
        twelve.refresh_from_db()
        self.assertEqual((old.expires_at, twelve.expires_at), (AT+timedelta(minutes=10), AT+timedelta(minutes=12)))
        self.assertEqual(original["expires_at"], old.expires_at.isoformat())

    def test_clock_rollback_pauses_matching_and_new_immediate_but_scheduled_still_allowed(self):
        waiting = self.wait(registered_at=AT+timedelta(seconds=1))
        event = self.event()
        result = matching.process_event(release_event_id=event.pk)
        self.assertEqual(result["code"], "MATCH_CLOCK_UNCERTAIN")
        client, headers = self.api_client(2)
        payload = {"request_id": str(uuid4()), "device_id": self.card.pk, "min_memory_gb": "16", "duration_minutes": "20", "start_mode": "now"}
        immediate = client.post("/api/applications/", payload, content_type="application/json", headers=headers)
        self.assertEqual(immediate.json()["reason_code"], "MATCH_CLOCK_UNCERTAIN")
        payload.update(request_id=str(uuid4()), start_mode="scheduled", start_at=(AT+timedelta(hours=4)).isoformat())
        scheduled = client.post("/api/applications/", payload, content_type="application/json", headers=headers)
        self.assertEqual(scheduled.status_code, 200)
        self.assertFalse(ClaimAllocation.objects.exists())
        self.clock.return_value = AT+timedelta(seconds=1)
        self.assertTrue(matching.process_event(release_event_id=event.pk)["allocated"])
        self.assertEqual(ClaimAllocation.objects.get().wait_id, waiting.pk)

    def test_inactive_or_removed_member_is_preserved_then_recovers_original_priority(self):
        original = self.wait(index=1)
        later = self.wait(index=2)
        self.users[1].is_active = False
        self.users[1].save(update_fields=["is_active"])
        matching.scan_matching()
        self.assertEqual(ClaimAllocation.objects.get().wait_id, later.pk)
        original.refresh_from_db()
        self.assertEqual(original.status, "WAITING")
        self.users[1].is_active = True
        self.users[1].save(update_fields=["is_active"])
        self.users[1].groups.clear()
        self.clock.return_value = AT+timedelta(minutes=11)
        matching.scan_matching()
        self.assertEqual(ClaimAllocation.objects.count(), 1)
        self.users[1].groups.add(Group.objects.get(name="member"))
        matching.scan_matching()
        self.assertEqual(ClaimAllocation.objects.get(wait=original).wait_id, original.pk)
        self.assertEqual(DeviceWait.objects.get(pk=original.pk).registered_at, original.registered_at)

    def test_original_readiness_includes_failed_retry_and_ignores_future_cancellation(self):
        self.wait()
        event = self.event()
        with patch("devices.matching.write_claim_notification", side_effect=matching.ClaimPublicationError("fail")):
            with self.assertRaises(matching.ClaimPublicationError):
                matching.process_event(release_event_id=event.pk)
        self.clock.return_value = AT+timedelta(seconds=6)
        Reservation.objects.create(device=self.card, user=self.users[3], start_at=AT+timedelta(hours=2),
            end_at=AT+timedelta(hours=3), status="CANCELLED", cancelled_at=self.clock.return_value, cancellation_result={})
        matching.scan_matching()
        allocation = ClaimAllocation.objects.get()
        self.assertEqual(allocation.eligible_since, AT)
        self.assertEqual((allocation.visible_at-allocation.eligible_since).total_seconds(), 6)
        self.observations["nfr005"] = {"ready_at": AT, "visible_at": allocation.visible_at,
            "server_elapsed_seconds": 6, "passes_even_before_dom": False}

    def test_last_actual_issue_recovery_is_persisted_instead_of_first_scan_time(self):
        self.wait()
        event = self.event(ready_at=None)
        issue = DeviceIssue.objects.create(device=self.card, kind="FAULT", start_at=AT-timedelta(minutes=1))
        self.assertFalse(matching.process_event(release_event_id=event.pk)["allocated"])
        issue.recovered_at = AT+timedelta(minutes=2)
        issue.save(update_fields=["recovered_at"])
        self.clock.return_value = AT+timedelta(minutes=2, seconds=5)
        matching.scan_matching()
        allocation = ClaimAllocation.objects.get()
        event.refresh_from_db()
        self.assertIsNone(event.ready_at)
        self.assertEqual(allocation.eligible_since, issue.recovered_at)
        self.assertEqual((allocation.visible_at-allocation.eligible_since).total_seconds(), 5)
        self.clock.return_value += timedelta(seconds=1)
        matching.scan_matching()
        allocation.refresh_from_db()
        self.assertEqual(allocation.eligible_since, issue.recovered_at)

    def test_pending_immediate_candidate_links_other_source_publication_and_never_reallocates(self):
        waiting = self.wait()
        event = self.event()
        client, headers = self.api_client(2)
        payload = {"request_id": str(uuid4()), "device_id": self.card.pk, "min_memory_gb": "16", "duration_minutes": "20", "start_mode": "now"}
        with patch("devices.matching.refresh_handoff"):
            response = client.post("/api/applications/", payload, content_type="application/json", headers=headers)
        self.assertEqual(response.json()["reason_code"], "WAITING_PRIORITY")
        handoff = MatchHandoff.objects.get(application_event__request_id=payload["request_id"])
        self.assertEqual(handoff.candidate_id, waiting.pk)
        published = matching.process_event(release_event_id=event.pk)
        original = matching.refresh_handoff(handoff.pk)
        self.assertEqual(original["allocation_id"], published["allocation_id"])
        self.clock.return_value = AT+timedelta(minutes=11)
        self.wait(20, index=3)
        matching.scan_matching()
        self.assertEqual(matching.refresh_handoff(handoff.pk), original)
        self.assertEqual(ClaimAllocation.objects.filter(wait=waiting).count(), 1)
        self.assertEqual(ClaimAllocation.objects.count(), 2)
        self.observations.update(original_immediate=response.json(), release=published, linked=original)

    def test_invalid_member_wait_does_not_indefinitely_reject_new_immediate(self):
        waiting = self.wait()
        self.users[1].is_active = False
        self.users[1].save(update_fields=["is_active"])
        client, headers = self.api_client(2)
        response = client.post("/api/applications/", {"request_id": str(uuid4()), "device_id": self.card.pk,
            "min_memory_gb": "16", "duration_minutes": "20", "start_mode": "now"}, content_type="application/json", headers=headers)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["code"], "USE_CONFIRMED")
        self.assertEqual(DeviceWait.objects.get(pk=waiting.pk).status, "WAITING")
        self.assertFalse(ClaimAllocation.objects.exists())

    def test_wait_list_uses_one_snapshot_when_publication_commits_between_base_and_notification_reads(self):
        waiting = self.wait()
        event = self.event()
        client, headers = self.api_client()
        reached = Event()
        resume = Event()
        def read():
            def gate(execute, sql, params, many, context):
                if 'FROM "devices_claimallocation"' in sql:
                    reached.set()
                    self.assertTrue(resume.wait(timeout=5))
                return execute(sql, params, many, context)
            with connection.execute_wrapper(gate):
                return client.get("/api/waits/", headers=headers)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.worker, read)
            self.assertTrue(reached.wait(timeout=5))
            matching.process_event(release_event_id=event.pk)
            resume.set()
            old = future.result(timeout=5)
        self.assertEqual(old.status_code, 200)
        self.assertEqual(old.json()["waits"][0]["status"], "WAITING")
        self.assertIsNone(old.json()["waits"][0]["allocation"])
        new = client.get("/api/waits/", headers=headers).json()
        self.assertEqual(new["waits"][0]["status"], "READY")
        self.assertEqual(new["waits"][0]["allocation"]["wait_id"], waiting.pk)
        self.observations.update(old_response=old.json(), new_response=new)

    def test_actual_last_obstacle_fact_and_retry_elapsed_not_shifted_by_future_cancel(self):
        self.wait()
        event = self.event(ready_at=None)
        issue = DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", start_at=AT-timedelta(minutes=1), end_at=AT+timedelta(minutes=2))
        self.assertFalse(matching.process_event(release_event_id=event.pk)["allocated"])
        self.clock.return_value = AT+timedelta(minutes=2)
        with patch("devices.matching.write_claim_notification", side_effect=matching.ClaimPublicationError("通知失败")):
            with self.assertRaises(matching.ClaimPublicationError):
                matching.process_event(release_event_id=event.pk)
        self.clock.return_value += timedelta(seconds=6)
        Reservation.objects.create(device=self.card, user=self.users[0], start_at=AT+timedelta(hours=2), end_at=AT+timedelta(hours=3),
            status="CANCELLED", cancelled_at=self.clock.return_value, cancellation_result={})
        result = matching.process_event(release_event_id=event.pk)
        allocation = ClaimAllocation.objects.get()
        event.refresh_from_db()
        self.assertIsNone(event.ready_at)
        self.assertEqual(allocation.eligible_since, issue.end_at)
        self.assertEqual((allocation.visible_at-allocation.eligible_since).total_seconds(), 6)
        self.observations.update(result=result, elapsed_seconds=6, nfr005="不达标：超过5秒；起点保留真实障碍结束事实")

    def test_blocked_release_receipt_stays_identical_after_recovery_and_publication(self):
        self.wait()
        usage = DeviceUse.objects.create(device=self.card, user=self.users[0], start_at=AT-timedelta(hours=2),
            end_at=AT-timedelta(hours=1))
        issue = DeviceIssue.objects.create(device=self.card, kind="FAULT", start_at=AT-timedelta(minutes=1))
        client, headers = self.api_client(0)
        url = f"/api/uses/{usage.pk}/release/"
        original = client.post(url, {}, content_type="application/json", headers=headers)
        self.assertEqual(original.status_code, 200)
        self.assertIsNone(original.json()["usage"]["release_ready_at"])
        self.assertFalse(ClaimAllocation.objects.exists())
        issue.recovered_at = AT+timedelta(minutes=2)
        issue.save(update_fields=["recovered_at"])
        self.clock.return_value = issue.recovered_at
        matching.scan_matching()
        self.assertEqual(ClaimAllocation.objects.get().eligible_since, issue.recovered_at)
        retried = client.post(url, {}, content_type="application/json", headers=headers)
        self.assertEqual(retried.json(), original.json())
        self.assertIsNone(DeviceUseReleaseMatch.objects.get(usage=usage).ready_at)
        self.observations.update(original=original.json(), retry=retried.json())

    def test_clock_before_confirmed_current_cancellation_pauses_new_publication(self):
        self.wait()
        Reservation.objects.create(device=self.card, user=self.users[0], start_at=AT-timedelta(minutes=1),
            end_at=AT+timedelta(hours=1), status="CANCELLED", cancelled_at=AT+timedelta(seconds=1), cancellation_result={})
        result = matching.scan_matching()
        self.assertEqual(result[0]["code"], "MATCH_CLOCK_UNCERTAIN")
        self.assertFalse(ClaimAllocation.objects.exists())
        self.clock.return_value = AT+timedelta(seconds=1)
        matching.scan_matching()
        self.assertEqual(ClaimAllocation.objects.get().eligible_since, self.clock.return_value)

    def test_ac20_no_notification_at_six_seconds_is_failure_with_original_readiness_fact(self):
        waiting = self.wait()
        before = DeviceWait.objects.values().get(pk=waiting.pk)
        event = self.event(ready_at=None)
        issue = DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", start_at=AT-timedelta(minutes=1),
                                           end_at=AT+timedelta(minutes=2))
        self.assertEqual(matching.process_event(release_event_id=event.pk)["code"], "HANDOFF_BLOCKED")
        observations = []
        for seconds in (6, 7):
            self.clock.return_value = issue.end_at+timedelta(seconds=seconds)
            with patch("devices.matching.write_claim_notification", side_effect=matching.ClaimPublicationError("通知持续确定失败")), \
                    self.assertLogs("devices.matching", level="ERROR"):
                result = matching.scan_matching()
            ready_at = matching._eligible_since(self.card.pk, self.clock.return_value, event)
            counts = {"holds": ClaimHold.objects.count(), "notifications": ClaimNotification.objects.count(),
                      "allocations": ClaimAllocation.objects.count()}
            elapsed = (self.clock.return_value-ready_at).total_seconds()
            passes = counts["notifications"] == 1 and elapsed <= 5
            self.assertEqual(result[0]["code"], "NOTIFICATION_FAILED")
            self.assertEqual(ready_at, issue.end_at)
            self.assertEqual(counts, {"holds": 0, "notifications": 0, "allocations": 0})
            self.assertEqual(DeviceWait.objects.values().get(pk=waiting.pk), before)
            self.assertFalse(passes)
            observations.append({"observed_at": self.clock.return_value, "release_event_id": event.pk,
                "release_at": event.created_at, "ready_at": ready_at,
                "readiness_source": {"model": "DeviceIssue", "id": issue.pk, "field": "end_at"},
                "elapsed_seconds": elapsed, "counts": counts, "passes": passes, "scan": result})
        self.observations["ac20"] = observations

    def test_published_allocation_time_is_clock_floor_after_mild_rollback(self):
        self.wait()
        event = self.event()
        self.clock.return_value = AT+timedelta(minutes=1)
        original = matching.process_event(release_event_id=event.pk)
        self.wait(index=2, registered_at=AT-timedelta(minutes=1))
        self.clock.return_value = AT+timedelta(seconds=30)
        result = matching.scan_matching()
        self.assertEqual(result[0]["code"], "MATCH_CLOCK_UNCERTAIN")
        client, headers = self.api_client(3)
        with patch("devices.reservations.now", return_value=self.clock.return_value), \
                patch("devices.views.now", return_value=self.clock.return_value):
            response = client.post("/api/applications/", {"request_id": str(uuid4()), "device_id": self.card.pk,
                "min_memory_gb": "16", "duration_minutes": "20", "start_mode": "now"}, content_type="application/json", headers=headers)
        self.assertEqual(response.json()["reason_code"], "MATCH_CLOCK_UNCERTAIN")
        self.assertEqual(ClaimAllocation.objects.count(), 1)
        self.clock.return_value = AT+timedelta(minutes=1)
        matching.scan_matching()
        self.assertEqual(ClaimAllocation.objects.count(), 1)
        self.assertEqual(matching.process_event(release_event_id=event.pk), original)
        self.observations.update(original=original, rollback_scan=result, immediate=response.json())

    def test_other_gpu_business_row_locks_do_not_block_this_gpu_publication(self):
        waiting = self.wait()
        event = self.event()
        other = Device.objects.create(server=self.server, gpu_identifier="other-locked", memory_gb=24)
        # 跨卡时段核对属3.4；这些已提交事实不应扩大3.3的GPU锁范围。
        Reservation.objects.create(device=other, user=self.users[1], start_at=AT+timedelta(hours=2), end_at=AT+timedelta(hours=3))
        ClaimHold.objects.create(device=other, user=self.users[1], start_at=AT, end_at=AT+timedelta(minutes=40),
                                 visible_at=AT, expires_at=AT+timedelta(minutes=10))
        DeviceUse.objects.create(device=other, user=self.users[1], start_at=AT-timedelta(hours=2), end_at=AT-timedelta(hours=1), released_at=AT)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Device.objects.select_for_update(no_key=True).get(pk=other.pk)
                for model in (Reservation, ClaimHold, DeviceUse):
                    list(model.objects.filter(device=other).order_by("pk").select_for_update(no_key=True))
                result = pool.submit(self.worker, matching.process_event, release_event_id=event.pk, nowait=True).result(timeout=3)
                self.assertTrue(result["allocated"], result)
                self.assertEqual(result["candidate_id"], waiting.pk)
        self.assertEqual(ClaimAllocation.objects.count(), 1)
        self.assertEqual(ClaimAllocation.objects.get().hold.device_id, self.card.pk)
        self.observations.update(other_gpu=other.pk, publication=result)

    def test_two_gpu_publications_compete_on_independent_connections_without_cross_gpu_row_locks(self):
        first_wait = self.wait(index=1)
        first_event = self.event()
        other = Device.objects.create(server=self.server, gpu_identifier="parallel-gpu", memory_gb=24)
        second_wait = self.wait(index=2, device=other)
        usage = DeviceUse.objects.create(device=other, user=self.users[0], start_at=AT-timedelta(hours=2),
            end_at=AT-timedelta(hours=1), released_at=AT)
        second_event = DeviceUseReleaseMatch.objects.create(usage=usage, created_at=AT, ready_at=AT)
        # 各候选人在另一张卡有业务行；两个发布事务只拥有各自GPU锁。
        for device, user in ((self.card, self.users[2]), (other, self.users[1])):
            Reservation.objects.create(device=device, user=user, start_at=AT+timedelta(hours=2), end_at=AT+timedelta(hours=3))
        barrier = Barrier(3)
        def publish(event_id):
            barrier.wait(timeout=5)
            return matching.process_event(release_event_id=event_id, nowait=True)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.worker, publish, first_event.pk)
            second = pool.submit(self.worker, publish, second_event.pk)
            barrier.wait(timeout=5)
            results = [first.result(timeout=5), second.result(timeout=5)]
        self.assertTrue(all(result["allocated"] for result in results), results)
        self.assertEqual({result["candidate_id"] for result in results}, {first_wait.pk, second_wait.pk})
        self.assertEqual(ClaimAllocation.objects.count(), 2)
        self.assertEqual(ClaimNotification.objects.count(), 2)
        self.observations["independent_gpu_publications"] = results

    def test_detail_http_window_boundaries_inactive_and_nonready_are_false(self):
        self.wait()
        matching.process_event(release_event_id=self.event().pk)
        allocation = ClaimAllocation.objects.get()
        client, headers = self.api_client()
        url = f"/api/claim-allocations/{allocation.pk}/"
        cases = []
        for checked_at in (allocation.expires_at, allocation.visible_at-timedelta(microseconds=1)):
            with patch("devices.views.now", return_value=checked_at):
                reply = client.get(url, headers=headers)
            self.assertEqual(reply.status_code, 200)
            self.assertFalse(reply.json()["within_window"])
            cases.append(reply.json())
        ClaimAllocation.objects.filter(pk=allocation.pk).update(active=False, outcome="LEGACY_CLOSED", result={
            "code": "CLAIM_LEGACY_CLOSED", "allocation_id": allocation.pk, "outcome": "LEGACY_CLOSED",
            "wait_id": allocation.wait_id, "wait_status": None, "decided_at": None,
            "message": "该历史分配已结束，原结案原因和时刻待确认，请核对原记录"})
        self.assertFalse(client.get(url, headers=headers).json()["within_window"])
        ClaimAllocation.objects.filter(pk=allocation.pk).update(active=True, outcome="", result=None)
        ClaimHold.objects.filter(pk=allocation.hold_id).update(status="CLOSED")
        self.assertFalse(client.get(url, headers=headers).json()["within_window"])
        self.observations["http_boundaries"] = cases

    def test_advancing_clock_links_round_allocation_for_event_scan_and_refresh(self):
        for path in ("event", "scan", "refresh"):
            with self.subTest(path=path):
                card = Device.objects.create(server=self.server, gpu_identifier=f"advancing-{path}", memory_gb=24)
                entry = self.wait(device=card)
                use = DeviceUse.objects.create(device=card, user=self.users[0], start_at=AT-timedelta(hours=2),
                    end_at=AT-timedelta(hours=1), released_at=AT)
                event = DeviceUseReleaseMatch.objects.create(usage=use, created_at=AT, ready_at=AT)
                tick = [AT]
                def advancing():
                    tick[0] += timedelta(milliseconds=20)
                    return tick[0]
                with patch("devices.matching.now", side_effect=advancing):
                    if path == "event":
                        matching.process_event(release_event_id=event.pk)
                    elif path == "scan":
                        matching.scan_matching()
                    else:
                        client, headers = self.api_client(3)
                        with patch("devices.matching.refresh_handoff"):
                            response = client.post("/api/applications/", {"request_id": str(uuid4()), "device_id": card.pk,
                                "min_memory_gb": "16", "duration_minutes": "20", "start_mode": "now"}, content_type="application/json", headers=headers)
                        self.assertEqual(response.json()["reason_code"], "WAITING_PRIORITY")
                        source = MatchHandoff.objects.get(application_event__request_id=response.json()["request_id"])
                        matching.refresh_handoff(source.pk)
                        matching.process_event(release_event_id=event.pk)
                allocation = ClaimAllocation.objects.get(wait=entry)
                source = MatchHandoff.objects.get(release_event=event)
                original = dict(source.result)
                self.assertEqual(source.allocation_id, allocation.pk)
                for handoff in MatchHandoff.objects.filter(allocation=allocation):
                    self.assertEqual(handoff.result["visible_at"], allocation.visible_at.isoformat())
                    self.assertEqual(handoff.result["expires_at"], allocation.expires_at.isoformat())
                self.wait(index=2, device=card)
                with patch("devices.matching.now", return_value=allocation.expires_at+timedelta(seconds=1)):
                    replay = matching.process_event(release_event_id=event.pk)
                self.assertEqual(replay, {"handoff_id": source.pk, **original})
                self.assertEqual(ClaimAllocation.objects.filter(wait__device=card).count(), 1)

    def test_round_tail_sets_window_after_delayed_handoff_saves(self):
        self.wait()
        event = self.event()
        save = MatchHandoff.save
        delayed = []
        def delayed_save(instance, *args, **kwargs):
            result = save(instance, *args, **kwargs)
            if instance.allocation_id:
                self.clock.return_value += timedelta(seconds=3)
                delayed.append(self.clock.return_value)
            return result
        with patch.object(MatchHandoff, "save", delayed_save):
            result = matching.process_event(release_event_id=event.pk)
        allocation = ClaimAllocation.objects.get()
        self.assertEqual(len(delayed), 2)
        self.assertEqual(allocation.visible_at, delayed[-1])
        self.assertEqual(allocation.expires_at-allocation.visible_at, timedelta(minutes=10))
        self.assertEqual(result["visible_at"], delayed[-1].isoformat())
        self.clock.return_value += timedelta(seconds=2)
        self.assertEqual(matching.process_event(release_event_id=event.pk), result)
        self.observations.update(delayed_saves=delayed, publication=result)

    def test_immediate_postcommit_callback_does_not_wait_for_candidate_account_lock(self):
        waiting = self.wait()
        client, headers = self.api_client(3)
        reached, release = Event(), Event()
        callback = matching.refresh_handoff
        held = []
        def hold_account():
            with transaction.atomic():
                get_user_model().objects.select_for_update(no_key=True).get(pk=waiting.user_id)
                reached.set()
                release.wait(timeout=8)
        def after_commit(handoff_id, **kwargs):
            held.append(pool.submit(self.worker, hold_account))
            self.assertTrue(reached.wait(timeout=3))
            return callback(handoff_id, **kwargs)
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                with patch("devices.matching.refresh_handoff", side_effect=after_commit):
                    started = monotonic()
                    response = client.post("/api/applications/", {"request_id": str(uuid4()), "device_id": self.card.pk,
                        "min_memory_gb": "16", "duration_minutes": "20", "start_mode": "now"}, content_type="application/json", headers=headers)
                    elapsed = monotonic()-started
                self.assertLess(elapsed, 3)
                self.assertEqual(response.json()["reason_code"], "WAITING_PRIORITY")
                self.assertFalse(ClaimAllocation.objects.exists())
            finally:
                release.set()
                for future in held:
                    future.result(timeout=3)
        matching.scan_matching()
        self.assertEqual(ClaimAllocation.objects.get().wait_id, waiting.pk)
        self.observations.update(callback_elapsed_seconds=elapsed, original_receipt=response.json())

    def test_changed_member_and_later_wait_never_attach_to_earlier_immediate_cutoff(self):
        original_wait = self.wait(index=1)
        client, headers = self.api_client(3)
        with patch("devices.matching.refresh_handoff"):
            response = client.post("/api/applications/", {"request_id": str(uuid4()), "device_id": self.card.pk,
                "min_memory_gb": "16", "duration_minutes": "20", "start_mode": "now"}, content_type="application/json", headers=headers)
        source = MatchHandoff.objects.get(application_event__request_id=response.json()["request_id"])
        cutoff = source.application_event.received_at
        self.assertEqual(source.candidate_id, original_wait.pk)
        self.users[1].groups.clear()
        later = self.wait(index=2, registered_at=cutoff+timedelta(seconds=1))
        self.clock.return_value = cutoff+timedelta(seconds=2)
        result = matching.refresh_handoff(source.pk)
        allocation = ClaimAllocation.objects.get()
        source.refresh_from_db()
        self.assertEqual(allocation.wait_id, later.pk)
        self.assertIsNone(source.allocation_id)
        self.assertFalse(result["allocated"])
        self.assertEqual(result["waiting_cutoff_at"], cutoff.isoformat())
        self.assertEqual(DeviceWait.objects.get(pk=original_wait.pk).status, "WAITING")
        # 同样的边界还必须覆盖查回已存在active分配的分支。
        with transaction.atomic():
            device = Device.objects.select_for_update(no_key=True).get(pk=self.card.pk)
            matching._lock_waits(device.pk)
            reused, existing = matching._publish(device, self.clock.return_value, matching.select_candidate(device.pk, self.clock.return_value),
                allocation.eligible_since, cutoff=cutoff, round_state={})
        self.assertIsNone(reused)
        self.assertFalse(existing["allocated"])
        self.assertEqual(ClaimAllocation.objects.count(), 1)
        self.observations.update(original_cutoff=cutoff, late_registered_at=later.registered_at, source_result=result)

    def test_delayed_final_selection_uses_later_publication_time_or_rolls_back_full_boundary(self):
        select = matching._publication_selection
        for fits in (True, False):
            with self.subTest(fits=fits):
                self.clock.return_value = AT
                card = Device.objects.create(server=self.server, gpu_identifier=f"final-query-{fits}", memory_gb=24)
                entry = self.wait(30, device=card)
                use = DeviceUse.objects.create(device=card, user=self.users[0], start_at=AT-timedelta(hours=2),
                    end_at=AT-timedelta(hours=1), released_at=AT)
                event = DeviceUseReleaseMatch.objects.create(usage=use, created_at=AT, ready_at=AT)
                if not fits:
                    Reservation.objects.create(device=card, user=self.users[0], start_at=AT+timedelta(minutes=40), end_at=AT+timedelta(hours=2))
                def delayed(*args, **kwargs):
                    result = select(*args, **kwargs)
                    if kwargs.get("exclude_hold_id") is not None:
                        self.clock.return_value += timedelta(seconds=3)
                    return result
                with patch("devices.matching._publication_selection", side_effect=delayed):
                    if fits:
                        result = matching.process_event(release_event_id=event.pk)
                    else:
                        with self.assertRaises(matching.PublicationRecheckChanged):
                            matching.process_event(release_event_id=event.pk)
                if fits:
                    allocation = ClaimAllocation.objects.get(wait=entry)
                    self.assertEqual(allocation.visible_at, AT+timedelta(seconds=3))
                    self.assertEqual(result["visible_at"], allocation.visible_at.isoformat())
                    self.assertEqual(allocation.expires_at-allocation.visible_at, timedelta(minutes=10))
                else:
                    self.assertFalse(ClaimAllocation.objects.filter(wait=entry).exists())
                    self.assertEqual(DeviceWait.objects.get(pk=entry.pk).status, "WAITING")

    def test_notification_writer_programming_and_integrity_errors_propagate(self):
        self.wait()
        self.event()
        for failure in (ProgrammingError("schema"), IntegrityError("constraint"), TypeError("bad writer"), ValueError("bad value")):
            with self.subTest(error=type(failure).__name__), patch("devices.matching.write_claim_notification", side_effect=failure):
                with self.assertRaises(type(failure)) as raised:
                    matching.scan_matching()
                self.assertIs(raised.exception, failure)
            self.assertFalse(ClaimAllocation.objects.exists())
            self.assertFalse(ClaimHold.objects.exists())
            self.assertFalse(ClaimNotification.objects.exists())
            self.assertEqual(DeviceWait.objects.get().status, "WAITING")

    def test_notification_operational_error_reports_database_error_and_processes_next_gpu(self):
        self.wait()
        event = self.event()
        other = Device.objects.create(server=self.server, gpu_identifier="operational-next", memory_gb=24)
        self.wait(index=2, device=other)
        writer = matching.write_claim_notification
        def write(allocation):
            if allocation.wait.device_id == self.card.pk:
                raise OperationalError("temporary connection failure")
            return writer(allocation)
        with patch("devices.matching.write_claim_notification", side_effect=write), self.assertLogs("devices.matching", level="ERROR"):
            results = matching.scan_matching()
        self.assertEqual(results[0]["code"], "DATABASE_ERROR")
        self.assertEqual(results[1]["code"], "CLAIM_PUBLISHED")
        self.assertFalse(ClaimAllocation.objects.filter(wait__device=self.card).exists())
        self.assertEqual(ClaimAllocation.objects.get().wait.device_id, other.pk)
        self.assertTrue(DeviceUseReleaseMatch.objects.filter(pk=event.pk).exists())
        matching.scan_matching()
        self.assertEqual(ClaimAllocation.objects.count(), 2)
        self.observations["operational_error_scan"] = results

    def test_once_notification_failure_exits_one_after_other_gpu_publishes_and_original_event_retries(self):
        waiting = self.wait()
        before = DeviceWait.objects.values().get(pk=waiting.pk)
        event = self.event()
        other = Device.objects.create(server=self.server, gpu_identifier="once-next", memory_gb=24)
        self.wait(index=2, device=other)
        writer = matching.write_claim_notification
        def write(allocation):
            if allocation.wait.device_id == self.card.pk:
                raise matching.ClaimPublicationError("通知确定失败")
            return writer(allocation)
        output, errors = StringIO(), StringIO()
        with patch("devices.matching.write_claim_notification", side_effect=write), self.assertLogs("devices.matching", level="ERROR"):
            with self.assertRaises(SystemExit) as exited:
                ScanMatchingCommand(stdout=output, stderr=errors).run_from_argv(["manage.py", "scan_matching", "--once"])
        self.assertEqual(exited.exception.code, 1)
        results = json.loads(output.getvalue())
        self.assertEqual(results[0]["code"], "NOTIFICATION_FAILED")
        self.assertEqual(results[1]["code"], "CLAIM_PUBLISHED")
        self.assertEqual(DeviceWait.objects.values().get(pk=waiting.pk), before)
        self.assertFalse(ClaimHold.objects.filter(device=self.card).exists())
        self.assertFalse(ClaimNotification.objects.filter(allocation__wait__device=self.card).exists())
        self.assertEqual(ClaimAllocation.objects.get().wait.device_id, other.pk)
        matching.scan_matching()
        self.assertEqual(MatchHandoff.objects.get(release_event=event).allocation.wait_id, waiting.pk)
        self.assertEqual(ClaimHold.objects.filter(device=self.card).count(), 1)
        self.observations.update(command_output=results, command_error=errors.getvalue(), exit_code=exited.exception.code)

