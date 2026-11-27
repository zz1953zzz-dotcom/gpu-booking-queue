"""Story 3.1: committed PostgreSQL states, lock races, and real HTTP concurrency."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from queue import Queue
from threading import Barrier
from time import monotonic, sleep
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection, connections, transaction
from django.test import Client, LiveServerTestCase, TransactionTestCase, override_settings

from . import waiting
from .models import ClaimHold, Device, DeviceIssue, DeviceUse, DeviceWait, Notification, Reservation, Server, WaitRequest


CLOCK = datetime(2026, 12, 31, 7, tzinfo=UTC)


def evidence(case, **data):
    path = os.environ.get("STORY31_EVIDENCE_DIR")
    if path:
        destination = Path(path)
        destination.mkdir(parents=True, exist_ok=True)
        (destination / f"{case}.json").write_text(json.dumps(data, ensure_ascii=False, default=str, indent=2), encoding="utf-8")


class WaitingFixture:
    def setUp(self):
        super().setUp()
        members = Group.objects.create(name="member")
        admins = Group.objects.create(name="admin")
        self.member = get_user_model().objects.create_user("waiting-member")
        self.member.groups.add(members)
        self.dual = get_user_model().objects.create_user("waiting-dual")
        self.dual.groups.add(members, admins)
        self.admin = get_user_model().objects.create_user("waiting-admin")
        self.admin.groups.add(admins)
        self.server = Server.objects.create(name="等待验收服务器")
        self.card = Device.objects.create(server=self.server, gpu_identifier="GPU-A", memory_gb=24)
        self.other = Device.objects.create(server=self.server, gpu_identifier="GPU-B", memory_gb=24)
        self.client, self.headers = self.session(self.member)
        self.clock = CLOCK
        self.enterContext(patch("devices.waiting.now", side_effect=lambda: self.clock))
        self.enterContext(patch("devices.views.now", side_effect=lambda: self.clock))
        self.enterContext(patch("devices.search.now", side_effect=lambda: self.clock))

    def session(self, user):
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        return client, {"X-CSRFToken": csrf, "X-Application-Account": str(user.pk)}

    def payload(self, device=None, duration="90", request_id=None):
        return {"request_id": str(request_id or uuid4()), "device_id": (device or self.card).pk,
                "duration_minutes": duration}

    def next_clock(self):
        self.clock += timedelta(microseconds=1)
        return self.clock

    def submit(self, data=None, client=None, headers=None):
        return (client or self.client).post("/api/waits/", data or self.payload(), content_type="application/json",
                                            headers=self.headers if headers is None else headers)

    def snapshot(self):
        return {"waits": list(DeviceWait.objects.values()), "receipts": list(WaitRequest.objects.values()),
                "reservations": list(Reservation.objects.values()), "uses": list(DeviceUse.objects.values()),
                "holds": list(ClaimHold.objects.values()), "notifications": list(Notification.objects.values())}

    def worker(self, callback, pid_queue=None):
        def run():
            try:
                if pid_queue:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_backend_pid()")
                        pid_queue.put(cursor.fetchone()[0])
                return callback()
            finally:
                connections.close_all()
        return run

    def wait_blocked(self, pid):
        until = monotonic() + 5
        while monotonic() < until:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_blocking_pids(%s)", [pid])
                if cursor.fetchone()[0]:
                    return
            sleep(.01)
        self.fail("The second PostgreSQL connection did not reach its row lock")


class WaitingTests(WaitingFixture, TransactionTestCase):
    def test_confirm_preserves_gpu_duration_and_waiting_without_occupancy(self):
        """AC02/10/11; no reservation, use, hold, notification side effect."""
        data = self.payload()
        reply = self.submit(data)
        self.assertEqual(reply.status_code, 201, reply.content)
        result = reply.json()
        record = DeviceWait.objects.get()
        self.assertEqual((record.device_id, record.duration_minutes, record.status), (self.card.pk, 90, "WAITING"))
        self.assertEqual((record.registered_at, record.sequence), (CLOCK, 1))
        self.assertEqual(result["request_id"], data["request_id"])
        self.assertEqual(WaitRequest.objects.get().result, result)
        self.assertEqual([model.objects.count() for model in (Reservation, DeviceUse, ClaimHold, Notification)], [0] * 4)
        search = self.client.get("/api/devices/search/", {"min_memory_gb": "16", "duration_minutes": "90", "start_mode": "now"}).json()
        card = next(item for item in search["matches"] if item["id"] == self.card.pk)
        self.assertEqual(card["availability"]["waiting_count"], 1)
        self.assertEqual(card["availability"]["status"], "NO_KNOWN_CONFLICT")
        evidence(self._testMethodName, ac=[2, 10, 11], result=result, search=card, **self.snapshot())

    def test_duration_boundaries_and_strict_fields(self):
        """AC03/12/13/14, integers and decimal integer strings."""
        for duration in ("1", 480, "0001", "+480"):
            with self.subTest(duration=duration):
                reply = self.submit(self.payload(duration=duration))
                self.assertEqual(reply.status_code, 201, reply.content)
                # A committed cancelled initial state; cancellation implementation is story 3.5.
                DeviceWait.objects.filter(user=self.member).update(status="CANCELLED")
                self.clock += timedelta(microseconds=1)
        before = self.snapshot()
        for duration in ("0", "481", 0, 481, True, 1.0, "1.0", "-1", "1e2", " 90", "９０", "9" * 5000, None):
            with self.subTest(duration=str(duration)[:20]):
                reply = self.submit(self.payload(duration=duration))
                self.assertEqual(reply.status_code, 400, reply.content)
                self.assertIn("duration_minutes", reply.json()["field_errors"])
        for fields in ({"user_id": self.dual.pk}, {"registered_at": CLOCK.isoformat()}, {"sequence": 1}, {"status": "READY"},
                       {"device_id": True}, {"device_id": 0}, {"request_id": "invalid"}):
            reply = self.submit(self.payload() | fields)
            self.assertEqual(reply.status_code, 400, reply.content)
            self.assertIn("field_errors", reply.json())
        self.assertEqual(before, self.snapshot())
        evidence(self._testMethodName, ac=[3, 12, 13, 14], **before)

    def test_all_four_quota_states_include_null_legacy_metadata(self):
        """AC04, current slot spans all GPUs and all occupying states."""
        results = []
        for status in ("WAITING", "READY", "PROCESSING", "AFFECTED"):
            record = DeviceWait.objects.create(device=self.card, user=self.member, status=status)
            reply = self.submit(self.payload(self.other))
            self.assertEqual(reply.status_code, 409, reply.content)
            self.assertEqual(reply.json()["reason_code"], "WAIT_QUOTA_OCCUPIED")
            self.assertFalse(DeviceWait.objects.filter(device=self.other).exists())
            record.refresh_from_db()
            self.assertIsNone(record.registered_at)
            self.assertIsNone(record.sequence)
            results.append({"initial": status, "result": reply.json()})
            record.status = "CANCELLED"
            record.save(update_fields=["status"])
        evidence(self._testMethodName, ac=[4], cases=results, **self.snapshot())

    def test_current_issues_refuse_future_and_inactive_issues_allow(self):
        """AC06/07/15; active time boundaries, not future planned maintenance."""
        results = []
        for kind in ("MAINTENANCE", "FAULT"):
            issue = DeviceIssue.objects.create(device=self.card, kind=kind, start_at=CLOCK,
                end_at=CLOCK + timedelta(hours=1) if kind == "MAINTENANCE" else None, detail="验收：风扇故障/维护")
            data = self.payload()
            reply = self.submit(data)
            self.assertEqual((reply.status_code, reply.json()["reason_code"]), (409, kind))
            self.assertEqual(reply.json()["issue"]["detail"], issue.detail)
            self.assertEqual(WaitRequest.objects.get(request_id=data["request_id"]).original_payload["duration_minutes"], "90")
            self.assertFalse(DeviceWait.objects.exists())
            results.append(reply.json())
            issue.delete()
        for fields in ({"start_at": CLOCK + timedelta(seconds=1)}, {"status": "INACTIVE"},
                       {"end_at": CLOCK}, {"recovered_at": CLOCK}):
            issue = DeviceIssue.objects.create(**({"device": self.card, "kind": "MAINTENANCE",
                "start_at": CLOCK - timedelta(hours=1), "end_at": CLOCK + timedelta(hours=1)} | fields))
            reply = self.submit()
            self.assertEqual(reply.status_code, 201, reply.content)
            DeviceWait.objects.filter(user=self.member).update(status="CANCELLED")
            self.clock += timedelta(microseconds=1)
            issue.delete()
        evidence(self._testMethodName, ac=[6, 7, 15], rejections=results, **self.snapshot())

    def test_recovered_queue_and_cancelled_rejoin_keep_original_order(self):
        """AC08/09/16: committed recovery and cancellation fixtures, no new lifecycle writer."""
        first = DeviceWait.objects.create(device=self.card, user=self.dual, status="WAITING", registered_at=CLOCK - timedelta(hours=3),
                                         sequence=7, duration_minutes=20)
        second = DeviceWait.objects.create(device=self.card, user=self.admin, status="WAITING", registered_at=CLOCK - timedelta(hours=2),
                                          sequence=8, duration_minutes=30)
        old = DeviceWait.objects.create(device=self.card, user=self.member, status="CANCELLED", registered_at=CLOCK - timedelta(hours=1),
                                       sequence=9, duration_minutes=90)
        DeviceIssue.objects.create(device=self.card, kind="FAULT", start_at=CLOCK - timedelta(hours=2), recovered_at=CLOCK)
        before = list(DeviceWait.objects.values())
        reply = self.submit()
        self.assertEqual(reply.status_code, 201, reply.content)
        record = DeviceWait.objects.get(pk=reply.json()["wait"]["id"])
        self.assertGreater(record.registered_at, old.registered_at)
        self.assertGreater(record.sequence, old.sequence)
        self.assertEqual(list(DeviceWait.objects.filter(status="WAITING").order_by("registered_at", "sequence").values_list("pk", flat=True)),
                         [first.pk, second.pk, record.pk])
        self.assertEqual(before, list(DeviceWait.objects.exclude(pk=record.pk).values()))
        evidence(self._testMethodName, ac=[8, 9, 16], initial=before, result=reply.json(), **self.snapshot())

    def test_ordinary_use_unreleased_pending_and_short_gap_allow_waiting(self):
        usage = DeviceUse.objects.create(device=self.card, user=self.dual, start_at=CLOCK - timedelta(hours=2),
                                         end_at=CLOCK - timedelta(minutes=20))
        Reservation.objects.create(device=self.card, user=self.dual, start_at=CLOCK + timedelta(minutes=1), end_at=CLOCK + timedelta(hours=2))
        self.assertEqual(self.submit().status_code, 201)
        DeviceWait.objects.filter(user=self.member).update(status="CANCELLED")
        self.clock += timedelta(microseconds=1)
        usage.released_at = CLOCK - timedelta(minutes=10)
        usage.release_pending_verification = True
        usage.save()
        self.assertEqual(self.submit().status_code, 201)
        self.assertEqual([Reservation.objects.count(), DeviceUse.objects.count(), ClaimHold.objects.count(), Notification.objects.count()], [1, 1, 0, 0])

    def test_joined_wait_participates_in_existing_priority_and_extension_rules(self):
        from . import reservations, uses
        self.assertEqual(self.submit().status_code, 201)
        with patch("devices.reservations.now", return_value=CLOCK):
            status, result = reservations.submit_application({"request_id": str(uuid4()), "device_id": self.card.pk,
                "min_memory_gb": "16", "duration_minutes": "20", "start_mode": "now"},
                account_id=self.dual.pk, received_at=CLOCK)
        self.assertEqual((status, result["reason_code"]), (409, "WAITING_PRIORITY"))
        usage = DeviceUse.objects.create(device=self.card, user=self.dual, start_at=CLOCK - timedelta(hours=1),
                                         end_at=CLOCK + timedelta(minutes=30))
        with patch("devices.uses.now", return_value=CLOCK):
            status, result = uses.extend_use(usage.pk, account_id=self.dual.pk, received_at=CLOCK,
                payload={"request_id": str(uuid4()), "expected_end_at": usage.end_at.isoformat(), "duration_minutes": "15"})
        self.assertEqual((status, result["reason_code"]), (409, "WAITING_PRIORITY"))
        self.assertEqual([ClaimHold.objects.count(), Notification.objects.count(), Reservation.objects.count()], [0, 0, 0])

    def test_idempotent_success_rejection_and_private_original_snapshot(self):
        data = self.payload()
        result = self.submit(data).json()
        DeviceWait.objects.filter(pk=result["wait"]["id"]).update(status="CANCELLED")
        self.clock += timedelta(hours=2)
        DeviceIssue.objects.create(device=self.card, kind="FAULT", start_at=self.clock, detail="后来故障")
        self.assertEqual(self.submit(data).json(), result)
        record = self.client.get(f'/api/wait-requests/{data["request_id"]}/', headers=self.headers).json()
        self.assertEqual(record, {"request_id": data["request_id"], "original_payload": data, "result": result})
        listing = self.client.get("/api/waits/", headers=self.headers).json()
        self.assertEqual(listing["waits"][0]["status"], "CANCELLED")
        for changed in ({"duration_minutes": 90}, {"duration_minutes": True}, {"device_id": self.other.pk}):
            reply = self.submit(data | changed)
            self.assertEqual((reply.status_code, reply.json()["code"]), (409, "REQUEST_ID_ALREADY_USED"))
            self.assertEqual(set(reply.json()), {"code", "message"})
        rejected_data = self.payload()
        rejected = self.submit(rejected_data).json()
        DeviceIssue.objects.all().delete()
        self.assertEqual(self.submit(rejected_data).json(), rejected)
        self.assertEqual(self.submit().status_code, 201)
        evidence(self._testMethodName, original=record, current=listing, rejected=rejected, **self.snapshot())

    def test_permissions_csrf_binding_and_ownership_are_readonly(self):
        data = self.payload()
        self.assertEqual(self.submit(data).status_code, 201)
        before = self.snapshot()
        outsider, headers = self.session(self.dual)
        foreign = outsider.get(f'/api/wait-requests/{data["request_id"]}/', headers=headers)
        absent = outsider.get(f'/api/wait-requests/{uuid4()}/', headers=headers)
        self.assertEqual((foreign.status_code, foreign.json()), (absent.status_code, absent.json()))
        self.assertEqual(outsider.get("/api/waits/", headers=headers).json()["waits"], [])
        admin, admin_headers = self.session(self.admin)
        self.assertEqual(self.submit(client=admin, headers=admin_headers).status_code, 403)
        anonymous = Client(enforce_csrf_checks=True)
        csrf = anonymous.get("/api/auth/csrf/").json()["csrf_token"]
        self.assertEqual(self.submit(client=anonymous, headers={"X-CSRFToken": csrf}).status_code, 401)
        self.assertEqual(self.submit(headers={"X-Application-Account": str(self.member.pk)}).json()["code"], "CSRF_FAILED")
        self.assertEqual(self.submit(headers=self.headers | {"X-Application-Account": str(self.dual.pk)}).json()["code"], "SESSION_CHANGED")
        self.assertEqual(self.client.get("/api/waits/", {"account_id": self.dual.pk}, headers=self.headers).status_code, 400)
        self.member.groups.clear()
        self.assertEqual(self.submit().status_code, 401)
        self.assertEqual(before, self.snapshot())
        dual_data = self.payload(self.other)
        self.assertEqual(self.submit(dual_data, client=outsider, headers=headers).status_code, 201)

    def test_missing_device_rejection_is_persisted_and_atomic_write_rolls_back(self):
        data = self.payload() | {"device_id": 9_999_999}
        reply = self.submit(data)
        self.assertEqual((reply.status_code, reply.json()["reason_code"]), (409, "DEVICE_NOT_FOUND"))
        with patch("devices.waiting.WaitRequest.objects.create", side_effect=RuntimeError("receipt failure")):
            with self.assertRaises(RuntimeError):
                waiting.join_wait(self.payload(), account_id=self.member.pk)
        self.assertFalse(DeviceWait.objects.exists())
        self.assertEqual(WaitRequest.objects.count(), 1)

    def test_independent_connections_cross_gpu_and_same_uuid(self):
        """AC05 plus concurrent same-number replay; PostgreSQL connections are independent."""
        cases = []
        for same_id in (False, True):
            DeviceWait.objects.filter(user=self.member).update(status="CANCELLED")
            self.clock += timedelta(microseconds=1)
            barrier = Barrier(2)
            pids = Queue()
            data = self.payload()
            requests = [data, data if same_id else self.payload(self.other)]
            def work(item):
                barrier.wait(timeout=5)
                return waiting.join_wait(item, account_id=self.member.pk)
            with patch("devices.waiting.now", side_effect=self.next_clock), ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(self.worker(lambda item=item: work(item), pids)) for item in requests]
                replies = [future.result(timeout=10) for future in futures]
            backend_pids = [pids.get(timeout=1), pids.get(timeout=1)]
            self.assertNotEqual(*backend_pids)
            self.assertEqual(DeviceWait.objects.filter(user=self.member, status__in=waiting.QUOTA_STATUSES).count(), 1)
            if same_id:
                self.assertEqual(replies[0], replies[1])
            else:
                self.assertEqual(sorted(status for status, _ in replies), [201, 409])
            cases.append({"same_id": same_id, "pids": backend_pids, "replies": replies})
        evidence(self._testMethodName, ac=[5], cases=cases, **self.snapshot())

    def test_issue_commits_before_gpu_lock_is_rechecked(self):
        """AC06/07/15: maintenance/fault commits while the submitter waits for its GPU lock."""
        cases = []
        for kind in ("MAINTENANCE", "FAULT"):
            pids = Queue()
            with ThreadPoolExecutor(max_workers=1) as pool:
                with transaction.atomic():
                    Device.objects.select_for_update().get(pk=self.card.pk)
                    future = pool.submit(self.worker(lambda: waiting.join_wait(self.payload(), account_id=self.member.pk), pids))
                    pid = pids.get(timeout=2)
                    self.wait_blocked(pid)
                    DeviceIssue.objects.create(device=self.card, kind=kind, start_at=CLOCK,
                        end_at=CLOCK + timedelta(hours=1) if kind == "MAINTENANCE" else None, detail="锁内最终事实")
                status, result = future.result(timeout=5)
            self.assertEqual((status, result["reason_code"]), (409, kind))
            self.assertFalse(DeviceWait.objects.exists())
            cases.append({"blocked_pid": pid, "result": result})
            DeviceIssue.objects.all().delete()
        evidence(self._testMethodName, ac=[6, 7, 15], cases=cases, **self.snapshot())

    def test_revoked_member_role_is_rechecked_after_account_lock(self):
        pids = Queue()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                get_user_model().objects.select_for_update().get(pk=self.member.pk)
                future = pool.submit(self.worker(lambda: waiting.join_wait(self.payload(), account_id=self.member.pk), pids))
                self.wait_blocked(pids.get(timeout=2))
                self.member.groups.clear()
            with self.assertRaises(waiting.AccountNotMember):
                future.result(timeout=5)
        self.assertFalse(DeviceWait.objects.exists())
        self.assertFalse(WaitRequest.objects.exists())

    def test_clock_equal_or_backwards_retains_original_number_without_terminal_receipt(self):
        """E3: target-device and own-user history are both protected before sampling the clock."""
        initial = DeviceWait.objects.create(device=self.card, user=self.dual, status="CANCELLED",
                                           registered_at=CLOCK, sequence=7, duration_minutes=20)
        snapshots = []
        for clock in (CLOCK, CLOCK - timedelta(seconds=1)):
            self.clock = clock
            data = self.payload()
            before = self.snapshot()
            reply = self.submit(data)
            self.assertEqual((reply.status_code, reply.json()["code"], reply.json()["request_id"]),
                             (503, "WAIT_CLOCK_UNCERTAIN", data["request_id"]))
            self.assertIn("服务器时间", reply.json()["message"])
            self.assertEqual(before, self.snapshot())
            self.assertEqual(self.client.get(f'/api/wait-requests/{data["request_id"]}/', headers=self.headers).status_code, 404)
            snapshots.append({"clock": clock, "input": data, "result": reply.json(), "snapshot": before})
        # Own history on a different GPU must also prevent a backwards registration.
        initial.user = self.member
        initial.save(update_fields=["user"])
        data = self.payload(self.other)
        self.clock = CLOCK
        events = []
        def record_sql(execute, sql, params, many, context):
            if 'FROM "devices_device"' in sql and "FOR UPDATE" in sql:
                events.append("gpu_locked")
            if 'FROM "auth_user"' in sql and "FOR UPDATE" in sql:
                events.append("account_locked")
            if "MAX(" in sql and '"registered_at"' in sql:
                events.append("history_read")
            return execute(sql, params, many, context)
        def sample_clock():
            self.assertEqual(events, ["gpu_locked", "account_locked", "history_read"])
            events.append("clock_sampled")
            return self.clock
        with connection.execute_wrapper(record_sql), patch("devices.waiting.now", side_effect=sample_clock):
            reply = self.submit(data)
        self.assertEqual(reply.status_code, 503)
        self.assertEqual(WaitRequest.objects.count(), 0)
        self.clock = CLOCK + timedelta(microseconds=1)
        success = self.submit(data)
        self.assertEqual(success.status_code, 201, success.content)
        self.assertEqual(success.json()["wait"]["registered_at"], self.clock.isoformat())
        self.clock = CLOCK - timedelta(hours=1)
        self.assertEqual((self.submit(data).status_code, self.submit(data).json()), (201, success.json()))
        self.assertEqual(DeviceWait.objects.count(), 2)
        self.assertEqual(WaitRequest.objects.count(), 1)
        evidence(self._testMethodName, refused=snapshots, original=data, lock_clock_order=events,
                 restored_result=success.json(), **self.snapshot())

    def test_unsupported_wait_methods_report_both_allowed_methods_without_writes(self):
        before = self.snapshot()
        replies = []
        for method in ("put", "patch", "delete", "options", "head"):
            reply = getattr(self.client, method)("/api/waits/", data={}, content_type="application/json", headers=self.headers)
            self.assertEqual(reply.status_code, 405)
            self.assertEqual(reply["Allow"], "GET, POST")
            replies.append({"method": method, "status": reply.status_code, "allow": reply["Allow"]})
        self.assertEqual(before, self.snapshot())
        evidence(self._testMethodName, replies=replies, **self.snapshot())

    def test_cancelled_cross_card_history_and_target_history_both_bound_new_sequence(self):
        old = DeviceWait.objects.create(device=self.card, user=self.member, status="CANCELLED",
            registered_at=CLOCK - timedelta(hours=1), sequence=9, duration_minutes=90)
        first = self.submit(self.payload(self.other))
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(first.json()["wait"]["sequence"], 10)
        DeviceWait.objects.filter(pk=first.json()["wait"]["id"]).update(status="CANCELLED")
        target = DeviceWait.objects.create(device=self.card, user=self.dual, status="CLOSED",
            registered_at=CLOCK - timedelta(minutes=30), sequence=30, duration_minutes=30)
        self.clock += timedelta(microseconds=1)
        second = self.submit(self.payload(self.card))
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(second.json()["wait"]["sequence"], 31)
        old.refresh_from_db()
        target.refresh_from_db()
        self.assertEqual((old.sequence, target.sequence), (9, 30))
        evidence(self._testMethodName, ac=[16], first=first.json(), second=second.json(), **self.snapshot())

    def test_configured_limit_metadata_and_immutable_receipt_after_reduction(self):
        data = self.payload(duration="600")
        with override_settings(APPLICATION_MAX_DURATION_MINUTES=600):
            first = self.submit(data)
            self.assertEqual(first.status_code, 201, first.content)
            self.assertEqual(self.client.get("/api/waits/", headers=self.headers).json()["application_max_duration_minutes"], 600)
        with override_settings(APPLICATION_MAX_DURATION_MINUTES=120):
            listing = self.client.get("/api/waits/", headers=self.headers).json()
            self.assertEqual(listing["application_max_duration_minutes"], 120)
            self.assertEqual(listing["waits"][0]["duration_minutes"], 600)
            self.assertEqual(self.submit(data).json(), first.json())
            self.assertEqual(self.submit(self.payload(duration="121")).status_code, 400)
            DeviceWait.objects.filter(user=self.member).update(status="CANCELLED")
            self.clock += timedelta(microseconds=1)
            second = self.submit(self.payload(duration="120"))
            self.assertEqual(second.status_code, 201, second.content)
        evidence(self._testMethodName, raised=first.json(), reduced_listing=listing, reduced_success=second.json(), **self.snapshot())


@override_settings(STATIC_URL="/assets/")
class WaitingHTTPTests(WaitingFixture, LiveServerTestCase):
    host = "127.0.0.1"

    def http_post(self, payload):
        cookie = "; ".join(f"{key}={value.value}" for key, value in self.client.cookies.items())
        request = Request(self.live_server_url + "/api/waits/", data=json.dumps(payload).encode(),
            headers=self.headers | {"Content-Type": "application/json", "Cookie": cookie}, method="POST")
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.loads(response.read())

    def test_real_http_cross_gpu_and_same_number_concurrency(self):
        """Actual TCP HTTP, two database backends, session cookies and explicit CSRF."""
        cases = []
        for round_number, same_number in ((round_number, same_number) for round_number in range(1, 4) for same_number in (False, True)):
            DeviceWait.objects.filter(user=self.member).update(status="CANCELLED")
            self.clock += timedelta(microseconds=1)
            barrier = Barrier(2)
            pids = Queue()
            original = waiting.join_wait
            def synchronized(*args, **kwargs):
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pids.put(cursor.fetchone()[0])
                barrier.wait(timeout=5)
                return original(*args, **kwargs)
            data = self.payload()
            inputs = [data, data if same_number else self.payload(self.other)]
            with patch("devices.views.waiting.join_wait", side_effect=synchronized), \
                    patch("devices.waiting.now", side_effect=self.next_clock), ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(self.http_post, data) for data in inputs]
                replies = [future.result(timeout=15) for future in futures]
            backend_pids = [pids.get(timeout=1), pids.get(timeout=1)]
            self.assertNotEqual(*backend_pids)
            self.assertEqual(DeviceWait.objects.filter(user=self.member, status__in=waiting.QUOTA_STATUSES).count(), 1)
            self.assertEqual(sorted(status for status, _ in replies), [201, 201] if same_number else [201, 409])
            if same_number:
                self.assertEqual(replies[0], replies[1])
            cases.append({"round": round_number, "same_number": same_number, "backend_pids": backend_pids,
                          "inputs": inputs, "replies": replies,
                          "active_quota_count": DeviceWait.objects.filter(user=self.member, status__in=waiting.QUOTA_STATUSES).count()})
        evidence(self._testMethodName, ac=[5], cases=cases, **self.snapshot())

    def test_real_http_both_gpu_confirmation_orders_preserve_one_slot(self):
        """AC05: hold the losing GPU until the chosen winner has committed, in both directions."""
        cases = []
        for winner, loser in ((self.card, self.other), (self.other, self.card)):
            DeviceWait.objects.filter(user=self.member).update(status="CANCELLED")
            self.clock += timedelta(microseconds=1)
            initial = self.snapshot()
            barrier = Barrier(2)
            pids = Queue()
            original = waiting.join_wait
            def synchronized(payload, **kwargs):
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pids.put((payload["device_id"], cursor.fetchone()[0]))
                barrier.wait(timeout=5)
                return original(payload, **kwargs)
            inputs = {device.pk: self.payload(device) for device in (winner, loser)}
            with patch("devices.views.waiting.join_wait", side_effect=synchronized), \
                    patch("devices.waiting.now", side_effect=self.next_clock), ThreadPoolExecutor(max_workers=2) as pool:
                with transaction.atomic():
                    Device.objects.select_for_update().get(pk=loser.pk)
                    futures = {device_id: pool.submit(self.http_post, data) for device_id, data in inputs.items()}
                    backend_pids = dict([pids.get(timeout=3), pids.get(timeout=3)])
                    self.assertNotEqual(backend_pids[winner.pk], backend_pids[loser.pk])
                    self.wait_blocked(backend_pids[loser.pk])
                    winner_reply = futures[winner.pk].result(timeout=10)
                    self.assertEqual(winner_reply[0], 201, winner_reply)
                    self.assertFalse(futures[loser.pk].done())
                    self.assertEqual(DeviceWait.objects.filter(user=self.member, status__in=waiting.QUOTA_STATUSES).count(), 1)
                loser_reply = futures[loser.pk].result(timeout=10)
            self.assertEqual((loser_reply[0], loser_reply[1]["reason_code"]), (409, "WAIT_QUOTA_OCCUPIED"))
            active = list(DeviceWait.objects.filter(user=self.member, status__in=waiting.QUOTA_STATUSES).values())
            self.assertEqual([record["device_id"] for record in active], [winner.pk])
            cases.append({"winner_gpu": winner.pk, "blocked_loser_gpu": loser.pk, "backend_pids": backend_pids,
                          "inputs": inputs, "winner_reply": winner_reply, "loser_reply": loser_reply,
                          "initial": initial, "active": active, "active_quota_count": len(active)})
        evidence(self._testMethodName, ac=[5], cases=cases, **self.snapshot())

    def test_two_distinct_members_block_on_gpu_then_both_http_joins_receive_distinct_sequences(self):
        """B10: distinct account locks cannot provide the shared GPU's sequence serialization."""
        second_client, second_headers = self.session(self.dual)
        pids = Queue()
        barrier = Barrier(2)
        original = waiting.join_wait
        inputs = [self.payload(), self.payload()]
        def synchronized(payload, **kwargs):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pids.put(cursor.fetchone()[0])
            barrier.wait(timeout=5)
            return original(payload, **kwargs)
        def post_as_second():
            cookie = "; ".join(f"{key}={value.value}" for key, value in second_client.cookies.items())
            request = Request(self.live_server_url + "/api/waits/", data=json.dumps(inputs[1]).encode(),
                headers=second_headers | {"Content-Type": "application/json", "Cookie": cookie}, method="POST")
            with urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        with patch("devices.views.waiting.join_wait", side_effect=synchronized), \
                patch("devices.waiting.now", side_effect=lambda: datetime.now(UTC)), ThreadPoolExecutor(max_workers=2) as pool:
            with transaction.atomic():
                Device.objects.select_for_update().get(pk=self.card.pk)
                futures = [pool.submit(self.http_post, inputs[0]), pool.submit(post_as_second)]
                backend_pids = [pids.get(timeout=3), pids.get(timeout=3)]
                self.assertNotEqual(*backend_pids)
                for pid in backend_pids:
                    self.wait_blocked(pid)
                self.assertFalse(any(future.done() for future in futures))
            replies = [future.result(timeout=10) for future in futures]
        self.assertEqual([status for status, _ in replies], [201, 201])
        rows = list(DeviceWait.objects.order_by("sequence").values())
        self.assertEqual([row["sequence"] for row in rows], [1, 2])
        self.assertLess(rows[0]["registered_at"], rows[1]["registered_at"])
        self.assertEqual({row["user_id"] for row in rows}, {self.member.pk, self.dual.pk})
        self.assertEqual([model.objects.count() for model in (Reservation, DeviceUse, ClaimHold, Notification)], [0] * 4)
        evidence(self._testMethodName, backend_pids=backend_pids, inputs=inputs, replies=replies, **self.snapshot())

    def test_committed_receipt_replays_and_queries_without_waiting_for_gpu_lock(self):
        data = self.payload()
        result = self.submit(data)
        self.assertEqual(result.status_code, 201)
        before = self.snapshot()
        cookie = "; ".join(f"{key}={value.value}" for key, value in self.client.cookies.items())
        def query():
            request = Request(self.live_server_url + f'/api/wait-requests/{data["request_id"]}/',
                              headers={"Cookie": cookie, "X-Application-Account": str(self.member.pk)})
            with urlopen(request, timeout=4) as reply:
                return reply.status, json.loads(reply.read())
        with ThreadPoolExecutor(max_workers=3) as pool:
            with transaction.atomic():
                Device.objects.select_for_update().get(pk=self.card.pk)
                same = pool.submit(self.http_post, data)
                different = pool.submit(self.http_post, data | {"duration_minutes": "91"})
                original = pool.submit(query)
                same_reply = same.result(timeout=4)
                different_reply = different.result(timeout=4)
                original_reply = original.result(timeout=4)
                self.assertEqual(same_reply, (201, result.json()))
                self.assertEqual((different_reply[0], different_reply[1]["code"]), (409, "REQUEST_ID_ALREADY_USED"))
                self.assertEqual(original_reply[1]["result"], result.json())
        self.member.groups.clear()
        with patch("devices.waiting.Device.objects.select_for_update", side_effect=AssertionError("Must not take GPU lock")):
            with self.assertRaises(waiting.AccountNotMember):
                waiting.join_wait(data, account_id=self.member.pk)
        self.assertEqual(before, self.snapshot())
        evidence(self._testMethodName, replay=same_reply, mismatch=different_reply, original=original_reply, **self.snapshot())
