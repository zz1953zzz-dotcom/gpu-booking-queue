"""3.5 cancellation snapshots, durable results, deadlines and real HTTP races."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from threading import Barrier, Event, Thread, local
from time import monotonic, sleep
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections, transaction
from django.test import Client, LiveServerTestCase, TransactionTestCase, override_settings

from . import claims, matching, wait_cancellations as cancellations, waiting
from .availability import valid_hold_at
from .models import (ClaimAllocation, ClaimHold, ClaimNotification, Device, DeviceIssue,
                     DeviceUse, DeviceWait, MatchHandoff, Reservation, Server, WaitCancellation, WaitCancelRequest, WaitRequest)

AT = datetime(2026, 12, 31, 7, tzinfo=UTC)


class Fixtures:
    def setUp(self):
        super().setUp()
        self.member = Group.objects.create(name="member")
        self.users = [get_user_model().objects.create_user(f"cancel-{index}") for index in range(4)]
        for user in self.users:
            user.groups.add(self.member)
        self.server = Server.objects.create(name="取消等待")
        self.card = Device.objects.create(server=self.server, gpu_identifier="GPU-0", memory_gb=24)
        self.at = AT
        for module in ("claims", "matching", "wait_cancellations", "waiting", "views", "reservations", "uses", "search"):
            self.enterContext(patch(f"devices.{module}.now", side_effect=lambda: self.at))
        ingress = claims.lock_ingress
        self.enterContext(patch("devices.claims.lock_ingress", side_effect=lambda allocation_id, **kwargs:
            ingress(allocation_id, received_at=kwargs.get("received_at") or self.at)))
        self.observations = []

    def tearDown(self):
        if destination := os.environ.get("STORY35_EVIDENCE_DIR"):
            path = Path(destination)
            path.mkdir(parents=True, exist_ok=True)
            snapshot = {model.__name__: list(model.objects.order_by("pk").values()) for model in (
                DeviceWait, ClaimAllocation, ClaimHold, ClaimNotification, DeviceUse,
                WaitRequest, WaitCancellation, WaitCancelRequest, MatchHandoff, DeviceIssue)}
            snapshot["observations"] = self.observations
            (path/f"{self._testMethodName}.json").write_text(json.dumps(snapshot, ensure_ascii=False,
                default=str, indent=2), encoding="utf-8")
        super().tearDown()

    def fixture(self, *, card=None, user=None, status="READY", metadata=True):
        record = DeviceWait.objects.create(device=card or self.card, user=user or self.users[0],
            registered_at=AT-timedelta(hours=1) if metadata else None,
            sequence=1 if metadata else None, duration_minutes=30 if metadata else None,
            status="WAITING" if status in {"READY", "PROCESSING"} else status)
        if status in {"READY", "PROCESSING"}:
            claims._rematch(record.device_id)
            if status == "PROCESSING":
                claims.receive_claim(ClaimAllocation.objects.get(wait=record).pk, account_id=record.user_id)
            record.refresh_from_db()
        return record

    def payload(self, record):
        allocation = record.allocations.order_by("pk").last()
        return {"request_id": str(uuid4()), "expected_status": record.status,
                "expected_allocation_id": allocation.pk if allocation else None}

    def cancel(self, record, payload=None):
        return cancellations.cancel_wait(record.pk, account_id=record.user_id, payload=payload or self.payload(record))

    def client_for(self, user=None):
        user = user or self.users[0]
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        return client, {"X-CSRFToken": client.get("/api/auth/csrf/").json()["csrf_token"],
                        "X-Application-Account": str(user.pk)}

    def worker(self, function):
        try:
            return function()
        finally:
            connections.close_all()

    def fresh_scan(self):
        def scan():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pid = cursor.fetchone()[0]
            return pid, matching.scan_matching()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pid, results = pool.submit(self.worker, scan).result(timeout=10)
        self.assertNotEqual(pid, connection.connection.info.backend_pid)
        self.observations.append({"fresh_scanner_pid": pid, "results": results})
        return results


@override_settings(APPLICATION_RECOVERY_AUTOSTART=False)
class WaitCancellationTests(Fixtures, TransactionTestCase):
    def test_four_states_ac01_12_13_and_legacy_metadata_cancel(self):
        for index, state in enumerate(["WAITING", "AFFECTED", "READY", "PROCESSING"]):
            record = self.fixture(user=self.users[index], status=state)
            allocation = record.allocations.first()
            original = list(record.allocations.values())
            status, result = self.cancel(record)
            self.assertEqual((status, result["code"], result["wait_status"]), (200, "WAIT_CANCELLED", "CANCELLED"))
            self.assertEqual(DeviceWait.objects.get(pk=record.pk).status, "CANCELLED")
            self.assertFalse(DeviceWait.objects.filter(pk=record.pk, status__in=waiting.QUOTA_STATUSES).exists())
            self.assertEqual(ClaimHold.objects.filter(allocation__wait=record).filter(valid_hold_at(self.at)).count(), 0)
            self.assertEqual(WaitCancellation.objects.filter(wait=record).count(), 1)
            if allocation:
                self.assertEqual(result["allocation_result"]["outcome"], "CANCELLED")
                self.assertEqual(ClaimNotification.objects.get(allocation=allocation).visible_at, allocation.visible_at)
                self.assertEqual(ClaimAllocation.objects.get(pk=allocation.pk).visible_at, original[0]["visible_at"])
        for state in ["WAITING", "AFFECTED"]:
            record = self.fixture(status=state, metadata=False)
            self.assertEqual(self.cancel(record)[0], 200)
        for state in ["READY", "PROCESSING"]:
            record = self.fixture(status=state)
            DeviceWait.objects.filter(pk=record.pk).update(registered_at=None, sequence=None, duration_minutes=None)
            self.assertEqual(self.cancel(record)[0], 200)

    def test_http_ownership_csrf_role_payload_and_original_receipt(self):
        record = self.fixture(status="WAITING")
        payload = self.payload(record)
        client, headers = self.client_for()
        url = f"/api/waits/{record.pk}/cancel/"
        def post(data, **options):
            return client.post(url, data=json.dumps(data), content_type="application/json", **options)
        self.assertEqual(post(payload, headers={"X-Application-Account": str(record.user_id)}).status_code, 403)
        self.assertEqual(post(payload, headers=headers | {"X-Application-Account": "0"}).json()["code"], "SESSION_CHANGED")
        foreign, foreign_headers = self.client_for(self.users[1])
        self.assertEqual(foreign.post(url, data=json.dumps(payload), content_type="application/json", headers=foreign_headers).status_code, 404)
        admin = Group.objects.create(name="admin")
        self.users[2].groups.clear()
        self.users[2].groups.add(admin)
        admin_client, admin_headers = self.client_for(self.users[2])
        self.assertEqual(admin_client.post(url, data=json.dumps(payload), content_type="application/json", headers=admin_headers).status_code, 403)
        self.users[0].groups.add(admin)
        self.assertEqual(post(payload | {"user_id": record.user_id}, headers=headers).status_code, 400)
        first = post(payload, headers=headers)
        self.assertEqual(first.status_code, 200, first.content)
        self.at += timedelta(minutes=1)
        self.assertEqual(post(payload, headers=headers).json(), first.json())
        self.assertEqual(post(payload | {"expected_status": "AFFECTED"}, headers=headers).json()["code"], "WAIT_CANCEL_REQUEST_ID_REUSED")
        other = self.fixture(status="WAITING")
        rebound = client.post(f"/api/waits/{other.pk}/cancel/", data=json.dumps(payload), content_type="application/json", headers=headers)
        self.assertEqual(rebound.json()["code"], "WAIT_CANCEL_REQUEST_ID_REUSED")
        query = f'/api/wait-cancel-requests/{payload["request_id"]}/'
        before = list(WaitCancelRequest.objects.values())
        self.assertEqual(client.get(query, headers=headers).json()["result"], first.json())
        self.assertEqual(foreign.get(query, headers=foreign_headers).status_code, 404)
        self.assertEqual(client.get(f'/api/wait-cancel-requests/{uuid4()}/', headers=headers).status_code, 404)
        self.assertEqual(list(WaitCancelRequest.objects.values()), before)

    def test_same_number_parallel_and_unique_fact_across_new_request_ids(self):
        record = self.fixture()
        payload = self.payload(record)
        start = Barrier(2)
        def cancel():
            start.wait(timeout=5)
            return self.cancel(record, payload)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.worker, cancel) for _ in range(2)]
            results = [future.result(timeout=10) for future in futures]
        self.assertEqual(results[0], results[1])
        self.at += timedelta(minutes=1)
        again = self.cancel(record, payload | {"request_id": str(uuid4())})
        self.assertEqual(again[1]["decided_at"], results[0][1]["decided_at"])
        self.assertEqual(WaitCancellation.objects.filter(wait=record).count(), 1)
        self.assertEqual(WaitCancelRequest.objects.filter(wait=record).count(), 2)
        self.assertEqual(MatchHandoff.objects.filter(wait_cancellation_event__wait=record).count(), 1)

    def test_cancel_snapshots_never_cross_new_allocation_or_new_wait(self):
        record = self.fixture(status="WAITING")
        no_allocation = self.payload(record)
        claims._rematch(self.card.pk)
        first = ClaimAllocation.objects.get(wait=record)
        self.assertEqual(self.cancel(record, no_allocation)[1]["code"], "WAIT_CANCEL_STALE")
        record.refresh_from_db()
        old = self.payload(record)
        self.at = AT+timedelta(minutes=1)
        intake = claims.receive_claim(first.pk, account_id=record.user_id)
        self.at = intake.processing_deadline
        claims.close_allocation(first.pk, reason="CLAIM_PROCESSING_TIMEOUT")
        current = ClaimAllocation.objects.get(wait=record, active=True)
        before = list(ClaimAllocation.objects.filter(pk=current.pk).values())
        status, rejected = self.cancel(record, old)
        self.assertEqual((status, rejected["allocation_result"]["outcome"]), (409, "CLAIM_PROCESSING_TIMEOUT"))
        self.assertEqual(list(ClaimAllocation.objects.filter(pk=current.pk).values()), before)
        self.assertEqual(claims.settle_claim(first.pk)[1], rejected["allocation_result"])
        record.refresh_from_db()
        self.assertEqual(self.cancel(record)[0], 200)
        self.at += timedelta(seconds=1)
        joined = waiting.join_wait({"request_id": str(uuid4()), "device_id": self.card.pk, "duration_minutes": 20}, account_id=record.user_id)
        new_wait = DeviceWait.objects.get(pk=joined[1]["wait"]["id"])
        self.assertGreater(new_wait.registered_at, record.registered_at)
        self.assertGreater(new_wait.sequence, record.sequence)
        self.assertEqual(self.cancel(record, old)[1], rejected)
        self.assertEqual(DeviceWait.objects.get(pk=new_wait.pk).status, "WAITING")

    def test_expiry_exact_boundary_ac02_03_14_15_16_preserves_join_receipt(self):
        payload = {"request_id": str(uuid4()), "device_id": self.card.pk, "duration_minutes": 30}
        joined = waiting.join_wait(payload, account_id=self.users[0].pk)
        original = WaitRequest.objects.get().result
        claims._rematch(self.card.pk)
        allocation = ClaimAllocation.objects.get()
        self.at = allocation.expires_at
        result = claims.submit_claim(allocation.pk, account_id=self.users[0].pk)[1]
        self.assertEqual(result["outcome"], "CLAIM_EXPIRED")
        record = DeviceWait.objects.get(pk=allocation.wait_id)
        self.assertEqual(record.status, "CLOSED")
        self.assertEqual(ClaimHold.objects.filter(pk=allocation.hold_id).filter(valid_hold_at(self.at)).count(), 0)
        self.assertEqual(WaitRequest.objects.get().result, original)
        self.at += timedelta(seconds=1)
        new = waiting.join_wait(payload | {"request_id": str(uuid4())}, account_id=self.users[0].pk)[1]["wait"]
        self.assertGreater(datetime.fromisoformat(new["registered_at"]), record.registered_at)
        self.assertGreater(new["sequence"], record.sequence)
        self.assertEqual(joined[1], original)

    def test_processing_bound_ac04_to06_17_to21_and_late_result_isolation(self):
        record = self.fixture()
        original_order = record.registered_at, record.sequence
        allocation = ClaimAllocation.objects.get(wait=record)
        # At 15:10:28 only 29m32 remain: the old full 40m offer cannot be reissued.
        Reservation.objects.create(device=self.card, user=self.users[1], start_at=AT+timedelta(minutes=40), end_at=AT+timedelta(hours=2))
        self.at = AT+timedelta(minutes=9, seconds=58)
        intake = claims.receive_claim(allocation.pk, account_id=record.user_id)
        self.assertEqual(intake.processing_deadline, AT+timedelta(minutes=10, seconds=28))
        self.at = intake.processing_deadline
        matching.scan_matching()
        allocation.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual(allocation.outcome, "CLAIM_PROCESSING_TIMEOUT")
        self.assertEqual(record.status, "WAITING")
        self.assertEqual((record.registered_at, record.sequence), original_order)
        self.assertEqual(DeviceWait.objects.filter(pk=record.pk, status__in=waiting.QUOTA_STATUSES).count(), 1)
        self.assertEqual(ClaimHold.objects.filter(pk=allocation.hold_id).filter(valid_hold_at(self.at)).count(), 0)
        Reservation.objects.all().delete()
        matching.scan_matching()
        current = ClaimAllocation.objects.get(wait=record, active=True)
        snapshot = list(ClaimAllocation.objects.filter(pk=current.pk).values())
        self.assertEqual(claims.settle_claim(allocation.pk)[1], allocation.result)
        self.assertEqual(list(ClaimAllocation.objects.filter(pk=current.pk).values()), snapshot)
        self.assertFalse(DeviceUse.objects.filter(allocation=allocation).exists())

    def test_fault_wins_and_current_affected_cancel_keeps_history(self):
        record = self.fixture(status="PROCESSING")
        allocation = ClaimAllocation.objects.get(wait=record)
        DeviceIssue.objects.create(device=self.card, kind="FAULT", start_at=AT)
        matching.scan_matching()
        allocation.refresh_from_db()
        result = allocation.result
        self.at += timedelta(minutes=1)
        self.assertEqual(claims.close_allocation(allocation.pk, reason="CLAIM_PROCESSING_TIMEOUT")[1], result)
        record.refresh_from_db()
        self.assertEqual(record.status, "AFFECTED")
        status, cancelled = self.cancel(record)
        self.assertEqual(status, 200)
        self.assertNotIn("allocation_result", cancelled)
        self.assertEqual(ClaimAllocation.objects.get(pk=allocation.pk).result, result)

    def test_maintenance_wins_ac07_22_and_old_timeout_keeps_original_reason_and_affected(self):
        record = self.fixture(status="PROCESSING")
        allocation = ClaimAllocation.objects.get(wait=record)
        DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", start_at=AT,
            end_at=AT+timedelta(hours=1))
        matching.scan_matching()
        allocation.refresh_from_db()
        original = allocation.result
        self.assertEqual(original["outcome"], "MAINTENANCE")
        self.at += timedelta(seconds=30)
        self.assertEqual(claims.close_allocation(allocation.pk, reason="CLAIM_PROCESSING_TIMEOUT")[1], original)
        record.refresh_from_db()
        self.assertEqual(record.status, "AFFECTED")
        self.assertEqual((record.registered_at, record.sequence), (AT-timedelta(hours=1), 1))
        self.assertEqual(ClaimHold.objects.get(pk=allocation.hold_id).status, "CLOSED")
        self.assertFalse(DeviceUse.objects.filter(allocation=allocation).exists())

    def test_cancel_decision_after_fact_queries_respects_exact_and_late_processing_deadline(self):
        for index, offset in enumerate([timedelta(0), timedelta(microseconds=1)]):
            with self.subTest(offset=offset):
                self.at = AT
                card = Device.objects.create(server=self.server, gpu_identifier=f"deadline-{index}")
                record = self.fixture(card=card, user=self.users[index], status="PROCESSING")
                allocation = ClaimAllocation.objects.get(wait=record)
                payload = self.payload(record)
                Reservation.objects.create(device=card, user=self.users[3], start_at=AT+timedelta(minutes=39),
                    end_at=AT+timedelta(hours=2))
                self.at = allocation.processing_deadline-timedelta(microseconds=1)
                read_clocks = claims.ingress_clocks
                def crossed(item):
                    result = read_clocks(item)
                    self.at = allocation.processing_deadline+offset
                    return result
                with patch("devices.claims.ingress_clocks", side_effect=crossed):
                    status, result = self.cancel(record, payload)
                self.assertEqual(status, 409)
                self.assertEqual(result["allocation_result"]["outcome"], "CLAIM_PROCESSING_TIMEOUT")
                self.assertEqual(result["decided_at"], self.at.isoformat())
                record.refresh_from_db()
                self.assertEqual((record.status, record.registered_at, record.sequence),
                    ("WAITING", AT-timedelta(hours=1), 1))
                self.assertEqual(ClaimHold.objects.get(pk=allocation.hold_id).status, "CLOSED")
                self.assertFalse(WaitCancellation.objects.filter(wait=record).exists())
                self.assertFalse(DeviceUse.objects.filter(allocation=allocation).exists())

    def test_cancel_decision_rechecks_maintenance_and_fault_start_and_end_after_fact_queries(self):
        for kind in ["MAINTENANCE", "FAULT"]:
            for boundary in ["start", "end"]:
                with self.subTest(kind=kind, boundary=boundary):
                    self.at = AT
                    card = Device.objects.create(server=self.server, gpu_identifier=f"{kind}-{boundary}")
                    record = self.fixture(card=card, status="PROCESSING")
                    allocation = ClaimAllocation.objects.get(wait=record)
                    issue = DeviceIssue.objects.create(device=card, kind=kind, start_at=AT+timedelta(seconds=10),
                        end_at=AT+timedelta(seconds=20))
                    target_time = issue.start_at if boundary == "start" else issue.end_at
                    self.at = target_time-timedelta(microseconds=1)
                    read_clocks = claims.ingress_clocks
                    def cross(item):
                        result = read_clocks(item)
                        self.at = target_time
                        return result
                    with patch("devices.claims.ingress_clocks", side_effect=cross):
                        status, result = self.cancel(record)
                    record.refresh_from_db()
                    expected = kind if boundary == "start" else "CANCELLED"
                    self.assertEqual(status, 409 if boundary == "start" else 200)
                    self.assertEqual(result["allocation_result"]["outcome"], expected)
                    self.assertEqual(record.status, "AFFECTED" if boundary == "start" else "CANCELLED")
                    self.assertEqual(DeviceWait.objects.filter(pk=record.pk, status__in=waiting.QUOTA_STATUSES).count(),
                        int(boundary == "start"))
                    self.assertEqual(ClaimHold.objects.get(pk=allocation.hold_id).status, "CLOSED")
                    self.assertEqual(WaitCancellation.objects.filter(wait=record).count(), int(boundary == "end"))
                    self.assertFalse(DeviceUse.objects.filter(allocation=allocation).exists())
                    self.assertEqual((record.registered_at, record.sequence), (AT-timedelta(hours=1), 1))
                    if boundary == "start":
                        self.assertEqual(claims.close_allocation(allocation.pk, reason="CLAIM_PROCESSING_TIMEOUT")[1],
                            result["allocation_result"])
                        self.assertEqual(DeviceWait.objects.get(pk=record.pk).status, "AFFECTED")

    def test_cancellation_remains_legal_before_original_visible_clock(self):
        record = self.fixture()
        allocation = ClaimAllocation.objects.get(wait=record)
        self.at = allocation.visible_at-timedelta(seconds=1)
        status, result = self.cancel(record)
        self.assertEqual(status, 200)
        self.assertEqual(result["decided_at"], self.at.isoformat())
        self.assertEqual(DeviceWait.objects.get(pk=record.pk).status, "CANCELLED")

    def test_cancel_fact_without_handoff_recovers_after_callback_failure_or_process_exit(self):
        for index, mode in enumerate(["callback_failure", "process_exit"]):
            self.at = AT+timedelta(minutes=index)
            card = Device.objects.create(server=self.server, gpu_identifier=mode)
            record = self.fixture(card=card, user=self.users[index], status="WAITING")
            payload = self.payload(record)
            context = patch("devices.wait_cancellations._rematch", side_effect=RuntimeError("callback failed")) if index == 0 else \
                patch("devices.wait_cancellations.transaction.on_commit", return_value=None)
            with context:
                status, original = self.cancel(record, payload)
            self.assertEqual(status, 200)
            fact = WaitCancellation.objects.get(wait=record)
            cancelled_at = fact.cancelled_at
            self.assertFalse(MatchHandoff.objects.filter(device=card).exists())
            self.at += timedelta(seconds=5)
            # No WAITING row or other source exists: discovery must use the fact.
            self.fresh_scan()
            handoff = MatchHandoff.objects.get(wait_cancellation_event=fact)
            self.assertIsNone(handoff.allocation_id)
            following = self.fixture(card=card, user=self.users[3], status="WAITING")
            self.fresh_scan()
            allocation = ClaimAllocation.objects.get(wait=following)
            original_publication = MatchHandoff.objects.get(pk=handoff.pk).result
            self.fresh_scan()
            self.assertEqual(WaitCancellation.objects.get(wait=record).cancelled_at, cancelled_at)
            self.assertEqual(WaitCancelRequest.objects.get(wait=record).result, original)
            self.assertEqual(MatchHandoff.objects.get(pk=handoff.pk).result, original_publication)
            self.assertEqual(ClaimAllocation.objects.filter(wait=following).count(), 1)
            self.assertEqual(ClaimNotification.objects.filter(allocation=allocation).count(), 1)
            self.assertEqual(self.cancel(record, payload)[1], original)

    def test_cancel_notification_failure_fresh_scanner_preserves_unique_successor(self):
        record = self.fixture()
        original_allocation = ClaimAllocation.objects.get(wait=record)
        following = self.fixture(user=self.users[1], status="WAITING")
        with patch("devices.matching.write_claim_notification", side_effect=matching.ClaimPublicationError("notification failed")):
            status, original = self.cancel(record)
        self.assertEqual(status, 200)
        fact = WaitCancellation.objects.get(wait=record)
        cancelled_at = fact.cancelled_at
        self.assertFalse(ClaimAllocation.objects.filter(wait=following).exists())
        self.at += timedelta(seconds=3)
        self.fresh_scan()
        allocation = ClaimAllocation.objects.get(wait=following)
        notification = ClaimNotification.objects.get(allocation=allocation)
        self.fresh_scan()
        self.assertEqual(WaitCancellation.objects.get(wait=record).cancelled_at, cancelled_at)
        self.assertEqual(WaitCancelRequest.objects.get(wait=record).result, original)
        self.assertEqual(ClaimAllocation.objects.filter(wait=following).count(), 1)
        self.assertEqual(ClaimNotification.objects.filter(allocation=allocation).count(), 1)
        self.assertEqual(ClaimNotification.objects.get(pk=notification.pk).visible_at, notification.visible_at)
        self.assertEqual(MatchHandoff.objects.get(wait_cancellation_event=fact).allocation_id, allocation.pk)
        self.assertEqual(ClaimAllocation.objects.get(pk=original_allocation.pk).result, original["allocation_result"])

    def test_affected_account_and_business_contention_skips_whole_card_and_progresses_other_card(self):
        for index, lock_kind in enumerate(["account", "wait"]):
            with self.subTest(lock_kind=lock_kind):
                busy_card = Device.objects.create(server=self.server, gpu_identifier=f"busy-{index}")
                healthy_card = Device.objects.create(server=self.server, gpu_identifier=f"healthy-{index}")
                affected = self.fixture(card=busy_card, user=self.users[0], status="AFFECTED")
                other_affected = self.fixture(card=busy_card, user=self.users[1], status="AFFECTED")
                healthy = self.fixture(card=healthy_card, user=self.users[2], status="WAITING")
                with transaction.atomic():
                    if lock_kind == "account":
                        get_user_model().objects.select_for_update().get(pk=other_affected.user_id)
                    else:
                        DeviceWait.objects.select_for_update().get(pk=other_affected.pk)
                    results = self.fresh_scan()
                    self.assertTrue(any(item.get("device_id") == busy_card.pk and item["code"] == "MATCH_BUSY" for item in results))
                    self.assertEqual(DeviceWait.objects.get(pk=affected.pk).status, "AFFECTED")
                    self.assertEqual(DeviceWait.objects.get(pk=other_affected.pk).status, "AFFECTED")
                    self.assertTrue(ClaimAllocation.objects.filter(wait=healthy, active=True).exists())
                self.fresh_scan()
                self.assertNotEqual(DeviceWait.objects.get(pk=affected.pk).status, "AFFECTED")
                self.assertNotEqual(DeviceWait.objects.get(pk=other_affected.pk).status, "AFFECTED")

    def test_same_account_uuid_different_gpus_concurrently_binds_one_target(self):
        first = self.fixture(status="WAITING")
        other_card = Device.objects.create(server=self.server, gpu_identifier="same-uuid-other")
        second = self.fixture(card=other_card, status="WAITING")
        payload = self.payload(first)
        start = Barrier(2)
        pids = []
        def cancel(record):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pids.append(cursor.fetchone()[0])
            start.wait(timeout=5)
            try:
                return record.pk, self.cancel(record, payload)
            except cancellations.RequestIdAlreadyUsed:
                return record.pk, "WAIT_CANCEL_REQUEST_ID_REUSED"
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.worker, lambda record=record: cancel(record)) for record in [first, second]]
            results = [future.result(timeout=10) for future in futures]
        self.assertEqual(len(set(pids)), 2)
        winner = next(wait_id for wait_id, result in results if isinstance(result, tuple))
        self.assertEqual(sum(result == "WAIT_CANCEL_REQUEST_ID_REUSED" for _, result in results), 1)
        self.assertEqual(WaitCancelRequest.objects.get(request_id=payload["request_id"]).wait_id, winner)
        self.assertEqual(WaitCancellation.objects.count(), 1)
        loser = second if winner == first.pk else first
        self.assertEqual(DeviceWait.objects.get(pk=loser.pk).status, "WAITING")

    def test_claim_first_feedback_ac08_09_and_ready_snapshot_can_cancel_processing(self):
        record = self.fixture()
        payload = self.payload(record)
        allocation = ClaimAllocation.objects.get(wait=record)
        claims.submit_claim(allocation.pk, account_id=record.user_id)
        status, result = self.cancel(record, payload)
        self.assertEqual(status, 409)
        self.assertIn("通过『结束使用』登记释放", result["message"])
        self.assertEqual(DeviceUse.objects.filter(allocation=allocation).count(), 1)
        other = self.fixture(card=Device.objects.create(server=self.server, gpu_identifier="second"), user=self.users[1])
        ready = self.payload(other)
        allocation = ClaimAllocation.objects.get(wait=other)
        claims.receive_claim(allocation.pk, account_id=other.user_id)
        self.assertEqual(self.cancel(other, ready)[0], 200)
        self.assertEqual(claims.settle_claim(allocation.pk)[1]["outcome"], "CANCELLED")

    def test_unknown_legacy_cancel_timestamp_and_no_allocation_handoff_origin(self):
        record = self.fixture(status="WAITING")
        source = DeviceUse.objects.create(device=self.card, user=self.users[1], start_at=AT-timedelta(hours=2),
            end_at=AT-timedelta(hours=1), released_at=AT-timedelta(minutes=20))
        original_since = matching._eligible_since(self.card.pk, self.at)
        self.assertEqual(self.cancel(record)[0], 200)
        self.assertEqual(matching._eligible_since(self.card.pk, self.at), original_since)
        old = self.fixture(status="WAITING")
        DeviceWait.objects.filter(pk=old.pk).update(status="CANCELLED")
        result = self.cancel(old)[1]
        self.assertIsNone(result["decided_at"])
        self.assertIn("未知", result["message"])
        self.assertFalse(WaitCancellation.objects.filter(wait=old).exists())

    def test_scanner_failed_card_rolls_back_and_other_card_continues_and_once_fails(self):
        first = self.fixture()
        second_card = Device.objects.create(server=self.server, gpu_identifier="healthy")
        second = self.fixture(card=second_card, user=self.users[1])
        self.at = AT+timedelta(minutes=10)
        advance = claims._advance
        def fail(allocation, checked_at):
            result = advance(allocation, checked_at)
            if allocation.wait.device_id == self.card.pk:
                raise RuntimeError("isolated injected settlement failure")
            return result
        with patch("devices.claims._advance", side_effect=fail):
            results = matching.scan_matching()
            self.assertIn({"device_id": self.card.pk, "code": "CLAIM_SETTLEMENT_FAILED", "allocated": False}, results)
            self.assertTrue(ClaimAllocation.objects.get(wait=first).active)
            self.assertEqual(DeviceWait.objects.get(pk=second.pk).status, "CLOSED")
            with self.assertRaises(CommandError):
                call_command("scan_matching", once=True, stdout=StringIO())
        call_command("scan_matching", once=True, stdout=StringIO())
        self.assertEqual(DeviceWait.objects.get(pk=first.pk).status, "CLOSED")

    def test_claim_scan_skips_non_due_active_history_but_settles_due_card(self):
        first = self.fixture()
        self.at += timedelta(minutes=1)
        second_card = Device.objects.create(server=self.server, gpu_identifier="non-due")
        second = self.fixture(card=second_card, user=self.users[1])
        lock_waits = matching._lock_waits
        with patch("devices.matching._lock_waits", wraps=lock_waits) as observed:
            self.assertEqual(claims.scan_claims(), [])
            observed.assert_not_called()
        self.at = AT+timedelta(minutes=10)
        with patch("devices.matching._lock_waits", wraps=lock_waits) as observed:
            claims.scan_claims()
        self.assertTrue(observed.call_args_list)
        self.assertTrue(all(call.args[0] == first.device_id for call in observed.call_args_list))
        self.assertEqual(DeviceWait.objects.get(pk=first.pk).status, "CLOSED")
        self.assertEqual(DeviceWait.objects.get(pk=second.pk).status, "READY")

    def test_waiting_cards_execute_before_stable_history_but_report_gpu_id_order(self):
        original = self.fixture()
        next_card = Device.objects.create(server=self.server, gpu_identifier="fresh-candidate")
        next_wait = self.fixture(card=next_card, user=self.users[1], status="WAITING")
        scan_device = matching._scan_device
        executed = []
        def observed(device_id):
            executed.append(device_id)
            return scan_device(device_id)
        with patch("devices.matching._scan_device", side_effect=observed):
            results = matching.scan_matching()
        self.assertEqual(executed, [next_card.pk, original.device_id])
        self.assertEqual([item["handoff_id"] for item in results], [
            MatchHandoff.objects.get(device_id=original.device_id).pk,
            MatchHandoff.objects.get(device_id=next_card.pk).pk])
        self.assertTrue(ClaimAllocation.objects.filter(wait=next_wait, active=True).exists())

    def test_claim_scan_adopts_uncommitted_ingress_before_window_expiry_at_processing_bound(self):
        record = self.fixture()
        allocation = ClaimAllocation.objects.get(wait=record)
        self.at = AT+timedelta(minutes=1)
        published, resume = Event(), Event()
        lock = claims._lock
        def paused(*args, **kwargs):
            published.set()
            self.assertTrue(resume.wait(8))
            return lock(*args, **kwargs)
        with patch("devices.claims._lock", side_effect=paused), ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.worker, lambda: claims.receive_claim(allocation.pk,
                account_id=record.user_id, received_at=AT+timedelta(minutes=1)))
            try:
                self.assertTrue(published.wait(5))
                self.at = AT+timedelta(minutes=1, seconds=30)
                claims.scan_claims()
                allocation.refresh_from_db()
                self.assertEqual(allocation.outcome, "CLAIM_PROCESSING_TIMEOUT")
                self.assertEqual(allocation.processing_deadline, self.at)
                self.assertEqual(ClaimHold.objects.get(pk=allocation.hold_id).status, "CLOSED")
                self.assertEqual(DeviceWait.objects.get(pk=record.pk).sequence, 1)
                self.assertIn(DeviceWait.objects.get(pk=record.pk).status, waiting.QUOTA_STATUSES)
                self.assertFalse(DeviceUse.objects.filter(allocation=allocation).exists())
            finally:
                resume.set()
            self.assertEqual(future.result(timeout=8)[1], allocation.result)

    def test_generic_and_cancel_sources_remain_distinct_after_successor_timeouts(self):
        first = self.fixture()
        following = self.fixture(status="WAITING", user=self.users[1])
        self.assertEqual(self.cancel(first)[0], 200)
        allocation = ClaimAllocation.objects.get(wait=following, active=True)
        event = MatchHandoff.objects.get(wait_cancellation_event__wait=first)
        original = event.result
        self.assertEqual(event.allocation_id, allocation.pk)
        intake = claims.receive_claim(allocation.pk, account_id=following.user_id)
        self.at = intake.processing_deadline
        matching.scan_matching()
        current = ClaimAllocation.objects.get(wait=following, active=True)
        self.assertNotEqual(current.pk, allocation.pk)
        self.assertEqual(MatchHandoff.objects.get(pk=event.pk).result, original)
        self.assertEqual(claims.submit_claim(current.pk, account_id=following.user_id)[0], 200)
        claims._rematch(self.card.pk)


@override_settings(APPLICATION_RECOVERY_AUTOSTART=False, STATIC_URL="/static/")
class WaitCancellationHTTPRaces(Fixtures, LiveServerTestCase):
    def test_cons02_real_http_forty_five_rounds_observe_independent_pg_lock_wait(self):
        stop, scanner_ready = Event(), Event()
        daemon_output = StringIO()
        def scanner_sleep(seconds):
            self.assertEqual(seconds, 1)
            scanner_ready.set()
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
        self.assertTrue(scanner_ready.wait(5))
        counts = {"claim_first": 0, "cancel_first": 0, "processing_cancel_first": 0}
        for mode in counts:
            for iteration in range(15):
                self.at = AT
                card = Device.objects.create(server=self.server, gpu_identifier=f"{mode}-{iteration}")
                user = get_user_model().objects.create_user(f"{mode}-{iteration}")
                user.groups.add(self.member)
                record = self.fixture(card=card, user=user)
                allocation = ClaimAllocation.objects.get(wait=record)
                later_user = get_user_model().objects.create_user(f"next-{mode}-{iteration}")
                later_user.groups.add(self.member)
                following = self.fixture(card=card, user=later_user, status="WAITING")
                DeviceWait.objects.filter(pk=following.pk).update(registered_at=AT-timedelta(minutes=1), sequence=2)
                payload = self.payload(record)
                clients = [self.client_for(user) for _ in range(2)]
                start, processing, winner_locked = Barrier(2), Event(), Event()
                state = local()
                pids, timeline = {}, []
                original_claim_lock, original_cancel_lock = claims._lock, cancellations._lock
                def observed_lock(role, function, *args, **kwargs):
                    connection.ensure_connection()
                    pids[role] = connection.connection.info.backend_pid
                    winner = role == ("claim" if mode == "claim_first" else "cancel")
                    if role == "cancel" and mode == "processing_cancel_first":
                        self.assertTrue(processing.wait(8))
                    if not winner and (mode != "processing_cancel_first" or role != "claim" or getattr(state, "settling", False)):
                        self.assertTrue(winner_locked.wait(8))
                    locked = function(*args, **kwargs)
                    if winner and (role == "cancel" or getattr(state, "settling", False)):
                        timeline.append(["winner_holds_gpu", role, monotonic()])
                        winner_locked.set()
                        loser = "cancel" if role == "claim" else "claim"
                        deadline, observed = monotonic()+8, None
                        while monotonic() < deadline:
                            with connection.cursor() as cursor:
                                cursor.execute("SELECT pg_stat_clear_snapshot()")
                                cursor.execute("SELECT wait_event_type,wait_event FROM pg_stat_activity WHERE pid=%s", [pids.get(loser, -1)])
                                observed = cursor.fetchone()
                            if observed and observed[0] == "Lock":
                                break
                            sleep(.005)
                        self.assertTrue(observed and observed[0] == "Lock", (mode, observed, timeline))
                        timeline.append(["loser_real_lock_wait", loser, observed, monotonic()])
                    return locked
                def recheck(item):
                    state.settling = True
                    if mode == "processing_cancel_first":
                        processing.set()
                        self.assertTrue(winner_locked.wait(8))
                def http(role, client_headers):
                    client, headers = client_headers
                    headers = headers | {"Cookie": "; ".join(f"{key}={value.value}" for key, value in client.cookies.items()),
                                         "Content-Type": "application/json"}
                    path = f"/api/claim-allocations/{allocation.pk}/claim/" if role == "claim" else f"/api/waits/{record.pk}/cancel/"
                    data = {} if role == "claim" else payload
                    start.wait(timeout=8)
                    try:
                        response = urlopen(Request(self.live_server_url+path, data=json.dumps(data).encode(), headers=headers), timeout=18)
                    except HTTPError as failure:
                        response = failure
                    with response:
                        result = json.loads(response.read())
                        timeline.append(["http_return", role, response.status, result, monotonic()])
                        return response.status, result
                with patch("devices.claims._lock", side_effect=lambda *a, **k: observed_lock("claim", original_claim_lock, *a, **k)), \
                     patch("devices.wait_cancellations._lock", side_effect=lambda *a, **k: observed_lock("cancel", original_cancel_lock, *a, **k)), \
                     patch("devices.claims.perform_claim_recheck", side_effect=recheck), ThreadPoolExecutor(max_workers=2) as pool:
                    futures = [pool.submit(http, role, clients[index]) for index, role in enumerate(["claim", "cancel"])]
                    claim_result, cancel_result = [future.result(timeout=25) for future in futures]
                self.assertNotEqual(pids["claim"], pids["cancel"])
                expected = "CLAIMED" if mode == "claim_first" else "CANCELLED"
                allocation.refresh_from_db()
                self.assertEqual(allocation.outcome, expected)
                self.assertEqual(cancel_result[1]["allocation_result"], claim_result[1])
                self.assertEqual(DeviceUse.objects.filter(allocation=allocation).count(), int(mode == "claim_first"))
                self.assertEqual(ClaimHold.objects.filter(pk=allocation.hold_id).filter(valid_hold_at(self.at)).count(), 0)
                record.refresh_from_db()
                self.assertNotIn(record.status, waiting.QUOTA_STATUSES)
                self.assertEqual((record.registered_at, record.sequence), (AT-timedelta(hours=1), 1))
                if mode != "claim_first":
                    deadline = monotonic()+5
                    while not ClaimAllocation.objects.filter(wait__device=card, active=True).exists() and monotonic() < deadline:
                        stop.wait(.02)
                    self.assertEqual(ClaimAllocation.objects.get(wait__device=card, active=True).wait_id, following.pk)
                self.assertEqual(WaitCancelRequest.objects.get(account=user, request_id=payload["request_id"]).result, cancel_result[1])
                counts[mode] += 1
                self.observations.append({"mode": mode, "round": iteration+1, "pids": pids, "timeline": timeline,
                    "allocation_id": allocation.pk, "outcome": expected, "use_count": int(mode == "claim_first"),
                    "original_hold": 0, "original_quota": 0, "original_order": [str(record.registered_at), record.sequence],
                    "successor_wait_id": following.pk, "successor_account_id": later_user.pk,
                    "duplicate_use": 0, "inconsistency": 0})
        self.assertEqual(sum(counts.values()), 45)
        stop_scanner()
        self.observations.append({"rounds": counts, "transport": "real urllib HTTP / LiveServerTestCase", "duplicates": 0, "inconsistencies": 0,
            "normal_scanner_interval_seconds": 1, "scanner_output": daemon_output.getvalue()})
