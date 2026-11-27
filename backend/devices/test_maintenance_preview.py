"""Story 4.1: real PostgreSQL snapshots and the unchanged original arrangements."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, connection, connections, transaction
from django.test import Client, TransactionTestCase
from django.test.utils import CaptureQueriesContext

from . import claims, maintenance_preview, search, starts
from .models import ClaimAllocation, ClaimHold, ClaimNotification, Device, DeviceUse, DeviceWait, GroupContact, Reservation, Server
from .views import device_data


AT = datetime(2026, 12, 31, 8, tzinfo=UTC)
URL = "/api/maintenance/preview/"


class MaintenancePreviewTests(TransactionTestCase):
    def setUp(self):
        member = Group.objects.create(name="member")
        admin = Group.objects.create(name="admin")
        self.member = get_user_model().objects.create_user("小周", first_name="小周", email="private@example.test")
        self.member.groups.add(member)
        self.admin = get_user_model().objects.create_user("preview-admin")
        self.admin.groups.add(admin)
        self.dual = get_user_model().objects.create_user("preview-dual")
        self.dual.groups.add(admin, member)
        GroupContact.objects.create(user=self.member, value="private-phone", visible_to_group=False)
        server = Server.objects.create(name="维护预览服务器")
        self.card = Device.objects.create(server=server, gpu_identifier="GPU-A", memory_gb=24)
        self.other = Device.objects.create(server=server, gpu_identifier="GPU-B", memory_gb=24)
        self.client, self.headers = self.session(self.admin)
        self.clock = self.enterContext(patch("devices.search.now", return_value=AT))
        self.observations = []
        self.addCleanup(self.save_evidence)

    def save_evidence(self):
        root = os.environ.get("STORY41_EVIDENCE_DIR")
        if root:
            destination = Path(root)
            destination.mkdir(parents=True, exist_ok=True)
            (destination / f"{self._testMethodName}.json").write_text(json.dumps(self.observations,
                ensure_ascii=False, default=str, indent=2), encoding="utf-8")

    def session(self, user):
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        current = client.get("/api/auth/me/")
        return client, {"X-CSRFToken": csrf, "X-Device-Session": current.headers.get("X-Device-Session", ""),
                        "X-Application-Account": str(user.pk)}

    def payload(self, **fields):
        return {"device_id": self.card.pk, "start_at": AT.isoformat(), "end_at": (AT+timedelta(hours=2)).isoformat(),
                "reason": "  更换风扇  ", **fields}

    def post(self, payload=None, client=None, headers=None):
        response = (client or self.client).post(URL, self.payload() if payload is None else payload,
            content_type="application/json", headers=self.headers if headers is None else headers)
        self.observations.append({"status": response.status_code, "body": response.json()})
        return response

    def reservation(self, start=1, end=3, **fields):
        return Reservation.objects.create(device=fields.pop("device", self.card), user=self.member,
            start_at=AT+timedelta(hours=start), end_at=AT+timedelta(hours=end), **fields)

    def use(self, start=-1, end=1, **fields):
        return DeviceUse.objects.create(device=fields.pop("device", self.card), user=self.member,
            start_at=AT+timedelta(hours=start), end_at=AT+timedelta(hours=end), **fields)

    def hold(self, **fields):
        return ClaimHold.objects.create(device=fields.pop("device", self.card), user=self.member,
            **{"start_at": AT-timedelta(minutes=10), "end_at": AT+timedelta(minutes=30),
               "visible_at": AT-timedelta(minutes=10), "expires_at": AT+timedelta(minutes=1), **fields})

    def snapshot(self):
        return {model.__name__: list(model.objects.order_by("pk").values())
                for model in apps.get_app_config("devices").get_models()}

    def test_ten_acceptance_criteria_and_all_overlaps_are_read_only(self):
        before = self.reservation(-2, 0)
        self.reservation(2, 3)
        reservation = self.reservation(version=7)
        self.reservation(1.5, 4)
        use = self.use()
        self.use(-2, .5)
        hold = self.hold()
        self.hold(start_at=AT-timedelta(minutes=5))
        waits = [DeviceWait.objects.create(device=self.card, user=self.member, sequence=n,
            registered_at=AT-timedelta(minutes=3-n), duration_minutes=90) for n in (1, 2)]
        DeviceWait.objects.create(device=self.other, user=self.member)
        DeviceWait.objects.create(device=self.card, user=self.member, status="READY")
        state = self.snapshot()
        payload = self.payload(adjustments=[{"reservation_id": reservation.pk,
            "start_at": (AT+timedelta(hours=2)).isoformat(), "end_at": (AT+timedelta(hours=4)).isoformat()}])
        result = self.post(payload)
        self.assertEqual(result.status_code, 200)
        data = result.json()
        self.assertEqual(data["device"]["gpu_identifier"], "GPU-A")  # AC01
        self.assertEqual(data["reservations"][0]["overlap"], {"start_at": (AT+timedelta(hours=1)).isoformat(),
                         "end_at": (AT+timedelta(hours=2)).isoformat()})  # AC02
        current = next(row for row in data["uses"] if row["id"] == use.pk)
        self.assertEqual(current["overlap"], {"start_at": AT.isoformat(), "end_at": (AT+timedelta(hours=1)).isoformat()})  # AC03
        current = next(row for row in data["holds"] if row["id"] == hold.pk)
        self.assertEqual(current["overlap"], {"start_at": AT.isoformat(), "end_at": (AT+timedelta(minutes=30)).isoformat()})  # AC04
        self.assertNotIn(before.pk, [row["id"] for row in data["reservations"]])  # AC05
        change = data["adjustments"][0]
        self.assertEqual(change["person"], {"id": self.member.pk, "name": "小周"})
        self.assertEqual(change["before"]["version"], 7)
        self.assertEqual(change["before"]["start_at"], reservation.start_at.isoformat())
        self.assertEqual(change["after"]["start_at"], payload["adjustments"][0]["start_at"])  # AC06
        self.assertEqual([row["id"] for row in data["waiting"]], [row.pk for row in waits])  # AC07
        self.assertEqual(state, self.snapshot())  # AC08 all devices business models
        self.assertEqual(data["maintenance"]["start_at"], AT.isoformat())
        self.assertEqual(data["maintenance"]["end_at"], (AT+timedelta(hours=2)).isoformat())  # AC09
        self.assertEqual(data["maintenance"]["reason"], "更换风扇")  # AC10
        self.assertEqual([len(data[key]) for key in ("reservations", "uses", "holds")], [2, 2, 2])
        self.assertNotIn("private", result.content.decode())
        self.assertEqual(data["reservations"][0]["id"], reservation.pk)

    def test_independent_single_category_intersections(self):
        for kind in ("reservations", "uses", "holds"):
            with self.subTest(kind=kind):
                record = {"reservations": self.reservation, "uses": self.use, "holds": self.hold}[kind]()
                data = self.post().json()
                self.assertEqual([len(data[key]) for key in ("reservations", "uses", "holds")],
                                 [int(key == kind) for key in ("reservations", "uses", "holds")])
                record.delete()

    def test_confirmed_use_overlap_survives_earlier_estimated_end(self):
        usage = self.use(estimated_end_at=AT-timedelta(minutes=5), estimate_updated_at=AT-timedelta(hours=1))
        result = self.post().json()
        self.assertEqual([row["id"] for row in result["uses"]], [usage.pk])
        self.assertEqual(result["uses"][0]["overlap"], {"start_at": AT.isoformat(),
            "end_at": (AT+timedelta(hours=1)).isoformat()})
        self.assertEqual(result["uses"][0]["estimated_end_at"], usage.estimated_end_at.isoformat())

    def test_malformed_offsets_in_maintenance_and_adjustments_rejected_without_writes(self):
        reservation = self.reservation()
        state = self.snapshot()
        adjustment = {"reservation_id": reservation.pk, "start_at": "2026-12-31T18:00+08:00",
                      "end_at": "2026-12-31T20:00+08:00"}
        for offset in ("+08:99", "+24:00", "-00:60", "-99:01"):
            for field in ("start_at", "end_at"):
                malformed = "2026-12-31T18:00"+offset
                for payload, path in ((self.payload(**{field: malformed}), field),
                    (self.payload(adjustments=[{**adjustment, field: malformed}]), f"adjustments.0.{field}")):
                    response = self.post(payload)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn(path, response.json()["field_errors"])
        self.assertEqual(state, self.snapshot())

    def test_adjustments_queries_are_bounded_and_404_priority_keeps_request_order(self):
        records = [self.reservation(index+1, index+2) for index in range(16)]
        destinations = [Device.objects.create(server=self.card.server, gpu_identifier=f"batch-{index}")
                        for index in range(16)]
        changes = [{"reservation_id": record.pk, "device_id": destination.pk,
                    "start_at": (AT+timedelta(hours=20)).isoformat(), "end_at": (AT+timedelta(hours=21)).isoformat()}
                   for record, destination in zip(reversed(records), destinations)]
        with CaptureQueriesContext(connection) as single:
            maintenance_preview.compute(self.payload(adjustments=changes[:1]), device_data)
        with CaptureQueriesContext(connection) as batch:
            result = maintenance_preview.compute(self.payload(adjustments=changes), device_data)
        self.assertEqual(len(single), len(batch))
        self.assertLessEqual(len(batch), 12)
        self.assertEqual([row["reservation_id"] for row in result["adjustments"]], [row.pk for row in reversed(records)])
        self.assertEqual([row["after"]["device"]["id"] for row in result["adjustments"]], [row.pk for row in destinations])
        bad_destination = {**changes[0], "device_id": 9999999}
        bad_original = {**changes[1], "reservation_id": 9999999, "device_id": 9999999}
        for ordered, code, row in (([bad_destination, bad_original], "DEVICE_NOT_FOUND", None),
                              ([bad_original, bad_destination], "RESERVATION_NOT_FOUND", 1),
                              ([changes[0], bad_original], "RESERVATION_NOT_FOUND", 2)):
            response = self.post(self.payload(adjustments=ordered))
            self.assertEqual((response.status_code, response.json()["code"]), (404, code))
            if row is not None:
                self.assertIn(f"拟调整 {row}（预约 9999999）", response.json()["message"])

    def test_microsecond_cross_year_and_unrestricted_long_past_periods(self):
        reservation = self.reservation()
        for start, end, count in ((reservation.end_at, reservation.end_at+timedelta(seconds=1), 0),
            (reservation.end_at-timedelta(microseconds=1), reservation.end_at, 1),
            (datetime(2020, 1, 1, tzinfo=UTC), datetime(2030, 1, 1, tzinfo=UTC), 1)):
            response = self.post(self.payload(start_at=start.isoformat(), end_at=end.isoformat()))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.json()["reservations"]), count)

    def test_holds_processing_boundaries_visibility_other_card_and_handoff(self):
        good = self.hold(status="PROCESSING", expires_at=AT-timedelta(seconds=1),
            processing_started_at=AT-timedelta(seconds=2), processing_deadline_at=AT+timedelta(seconds=1))
        self.hold(status="PROCESSING", expires_at=AT-timedelta(seconds=1),
            processing_started_at=AT-timedelta(seconds=2), processing_deadline_at=AT)
        self.hold(expires_at=AT)
        self.hold(visible_at=AT+timedelta(seconds=1))
        self.hold(status="CLOSED")
        self.hold(device=self.other)
        self.use(released_at=AT, release_pending_verification=False)
        released_pending = self.use(released_at=AT, release_pending_verification=True)
        overdue = self.use(-3, -2, estimated_end_at=AT-timedelta(hours=2), estimate_updated_at=AT-timedelta(hours=3))
        self.reservation(status="STARTED")
        self.reservation(device=self.other)
        response = self.post().json()
        self.assertEqual([row["id"] for row in response["holds"]], [good.pk])
        self.assertEqual(response["uses"], [])
        self.assertEqual(response["reservations"], [])
        self.assertEqual({row["id"] for row in response["handoff_blockers"]}, {released_pending.pk, overdue.pk})
        self.assertTrue(all("overlap" not in row for row in response["handoff_blockers"]))

    def test_multiple_adjustments_truthful_originals_and_null_wait_history(self):
        first, second = self.reservation(), self.reservation(4, 5)
        wait = DeviceWait.objects.create(device=self.card, user=self.member)
        changes = [{"reservation_id": row.pk, "device_id": self.other.pk,
                    "start_at": (AT+timedelta(hours=8)).isoformat(), "end_at": (AT+timedelta(hours=10)).isoformat()}
                   for row in (first, second)]
        data = self.post(self.payload(adjustments=changes)).json()
        self.assertEqual(len(data["adjustments"]), 2)
        self.assertEqual([row["id"] for row in data["reservations"]], [first.pk])
        self.assertEqual(data["adjustments"][1]["before"]["start_at"], second.start_at.isoformat())
        self.assertEqual(data["adjustments"][1]["after"]["device"]["id"], self.other.pk)
        self.assertEqual(data["waiting"][0], {"id": wait.pk, "device_id": self.card.pk,
            "person": {"id": self.member.pk, "name": "小周"}, "status": "WAITING",
            "registered_at": None, "sequence": None, "duration_minutes": None})

    def test_strict_input_and_not_found_errors_never_write(self):
        reservation = self.reservation()
        adjustment = {"reservation_id": reservation.pk, "start_at": AT.isoformat(), "end_at": (AT+timedelta(hours=1)).isoformat()}
        invalid = [self.payload(**{key: value}) for key, value in (
            ("device_id", True), ("device_id", 0), ("device_id", "1"), ("reason", ""), ("reason", "\x00"),
            ("reason", "\ud800"), ("reason", "中"*1001), ("start_at", "2026-12-31T16:00"),
            ("end_at", AT.isoformat()), ("adjustments", {}), ("owner", self.member.pk),
            ("adjustments", [adjustment, adjustment]), ("adjustments", [{**adjustment, "before": {}}]),
            ("adjustments", [{**adjustment, "device_id": False}]))]
        invalid += [{}, [], self.payload(adjustments=[{"reservation_id": 1}])]
        state = self.snapshot()
        for payload in invalid:
            with self.subTest(payload=repr(payload)):
                response = self.post(payload)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["code"], "INVALID_INPUT")
                self.assertTrue(response.json()["field_errors"])
        for changes, code in (({"device_id": 9999999}, "DEVICE_NOT_FOUND"),
            ({"adjustments": [{**adjustment, "reservation_id": 9999999}]}, "RESERVATION_NOT_FOUND"),
            ({"adjustments": [{**adjustment, "device_id": 9999999}]}, "DEVICE_NOT_FOUND")):
            response = self.post(self.payload(**changes))
            self.assertEqual((response.status_code, response.json()["code"]), (404, code))
        reservation.status = "STARTED"
        reservation.save(update_fields=["status"])
        self.assertEqual(self.post(self.payload(adjustments=[adjustment])).json()["code"], "RESERVATION_NOT_FOUND")
        reservation.status = "CONFIRMED"
        reservation.save(update_fields=["status"])
        self.assertEqual(state, self.snapshot())

    def test_permissions_csrf_expired_and_binding_three_rounds(self):
        state = self.snapshot()
        for _ in range(3):
            client, headers = self.session(self.member)
            self.assertEqual(self.post(client=client, headers=headers).status_code, 403)
            self.assertEqual(self.post(headers={**self.headers, "X-Device-Session": "old-binding"}).status_code, 409)
            self.assertEqual(self.post(headers={"X-CSRFToken": self.headers["X-CSRFToken"]}).status_code, 409)
            self.assertEqual(self.post(headers={"X-Device-Session": self.headers["X-Device-Session"]}).json()["code"], "CSRF_FAILED")
            expired, expired_headers = self.session(self.admin)
            expired.cookies["sessionid"] = "expired-session"
            self.assertEqual(self.post(client=expired, headers=expired_headers).status_code, 401)
            dual, dual_headers = self.session(self.dual)
            self.assertEqual(self.post(client=dual, headers=dual_headers).status_code, 200)
        self.assertEqual(self.client.get(URL).status_code, 405)
        self.assertEqual(state, self.snapshot())

    def test_database_failure_and_nested_transaction_refuse_cleanly(self):
        with patch("devices.maintenance_preview.Device.objects.select_related", side_effect=DatabaseError("unavailable")):
            self.assertEqual(self.post().status_code, 503)
        with transaction.atomic():
            self.assertEqual(self.post().status_code, 503)
        self.assertEqual(self.post().status_code, 200)

    def worker(self, callback):
        def run():
            try:
                return callback()
            finally:
                connections.close_all()
        return run

    def test_real_read_only_repeatable_snapshot_and_next_query_observes_commits(self):
        record = self.reservation(version=3)
        use = self.use()
        reached, resume = Event(), Event()
        original = maintenance_preview.record_data
        paused = False
        def serialize(item):
            nonlocal paused
            result = original(item)
            if isinstance(item, Reservation) and not paused:
                paused = True
                with connection.cursor() as cursor:
                    cursor.execute("SHOW transaction_isolation")
                    self.assertEqual(cursor.fetchone()[0], "repeatable read")
                    cursor.execute("SHOW transaction_read_only")
                    self.assertEqual(cursor.fetchone()[0], "on")
                reached.set()
                if not resume.wait(5):
                    raise RuntimeError("concurrent writer did not finish")
            return result
        with ThreadPoolExecutor(max_workers=1) as pool, patch("devices.maintenance_preview.record_data", side_effect=serialize):
            pending = pool.submit(self.worker(lambda: maintenance_preview.compute(self.payload(), device_data)))
            self.assertTrue(reached.wait(5))
            try:
                with transaction.atomic():
                    Reservation.objects.filter(pk=record.pk).update(version=4)
                    DeviceUse.objects.filter(pk=use.pk).update(end_at=AT+timedelta(minutes=15))
                    get_user_model().objects.filter(pk=self.member.pk).update(first_name="新名字")
            finally:
                resume.set()
            first = pending.result(timeout=5)
        self.assertEqual(first["reservations"][0]["version"], 3)
        self.assertEqual(first["uses"][0]["end_at"], use.end_at.isoformat())
        self.assertEqual(first["uses"][0]["person"]["name"], "小周")
        second = self.post().json()
        self.assertEqual(second["reservations"][0]["version"], 4)
        self.assertEqual(second["uses"][0]["person"]["name"], "新名字")
        self.assertEqual(second["uses"][0]["end_at"], (AT+timedelta(minutes=15)).isoformat())
        self.observations.append({"old_snapshot": first, "next_snapshot": second})

    def test_read_only_transaction_enforced_by_postgresql(self):
        actual = search.now
        # Restore the real database clock for this test; SHOW alone cannot prove enforcement.
        def writing_clock():
            DeviceWait.objects.create(device=self.card, user=self.member)
            return actual()
        with patch("devices.search.now", side_effect=writing_clock):
            self.assertEqual(self.post().status_code, 503)
        self.assertFalse(DeviceWait.objects.exists())

    def test_unpersisted_timely_claim_ingress_is_included_until_its_deadline(self):
        hold = self.hold(expires_at=AT)
        wait = DeviceWait.objects.create(device=self.card, user=self.member, status="READY", duration_minutes=30)
        allocation = ClaimAllocation.objects.create(wait=wait, hold=hold, visible_at=hold.visible_at,
            expires_at=hold.expires_at, window_seconds=600)
        ready, release = Event(), Event()
        def ingress():
            with transaction.atomic():
                claims.lock_ingress(allocation.pk, received_at=AT-timedelta(microseconds=1))
                ready.set()
                self.assertTrue(release.wait(5))
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.worker(ingress))
            self.assertTrue(ready.wait(5))
            try:
                self.assertEqual([row["id"] for row in self.post().json()["holds"]], [hold.pk])
                self.clock.return_value = AT+timedelta(minutes=3)
                self.assertEqual(self.post().json()["holds"], [])
            finally:
                release.set()
            pending.result(timeout=5)

    def test_preview_does_not_block_member_booking_start_or_claim(self):
        client, headers = self.session(self.member)
        start_ingress, claim_ingress = starts.lock_ingress, claims.lock_ingress
        self.enterContext(patch("devices.starts.lock_ingress", side_effect=lambda identifier:
            start_ingress(identifier, received_at=AT)))
        self.enterContext(patch("devices.claims.lock_ingress", side_effect=lambda identifier, **kwargs:
            claim_ingress(identifier, received_at=AT)))
        record = self.reservation(-.01, 1)
        ready, release = Event(), Event()
        real_clock = self.clock
        def paused_clock():
            # Establish a real snapshot before the member commits, while using deterministic eligibility time.
            with connection.cursor() as cursor:
                cursor.execute("SELECT clock_timestamp()")
            ready.set()
            self.assertTrue(release.wait(8))
            return AT
        with ThreadPoolExecutor(max_workers=1) as pool, patch("devices.search.now", side_effect=paused_clock):
            pending = pool.submit(self.worker(lambda: maintenance_preview.compute(self.payload(), device_data)))
            self.assertTrue(ready.wait(5))
            try:
                with patch("devices.views.now", return_value=AT), patch("devices.reservations.now", return_value=AT), patch("devices.starts.now", return_value=AT):
                    booking = client.post("/api/applications/", {"request_id": str(uuid4()), "device_id": self.card.pk,
                        "start_mode": "scheduled", "start_at": (AT+timedelta(hours=5)).isoformat(),
                        "duration_minutes": "60", "min_memory_gb": "1"}, content_type="application/json", headers=headers)
                    self.assertEqual(booking.status_code, 200, booking.content)
                    started = client.post(f"/api/reservations/{record.pk}/start/", {"request_id": str(uuid4()),
                        "version": record.version}, content_type="application/json", headers=headers)
                    self.assertEqual(started.status_code, 200, started.content)
            finally:
                release.set()
            snapshot = pending.result(timeout=5)
        self.assertEqual([row["id"] for row in snapshot["reservations"]], [record.pk])
        self.assertEqual(snapshot["uses"], [])
        self.assertEqual(Reservation.objects.get(pk=record.pk).status, "STARTED")
        # A separate target retains its original READY claim while a preview is open.
        hold = self.hold(device=self.other, start_at=AT-timedelta(minutes=1), end_at=AT+timedelta(minutes=39))
        wait = DeviceWait.objects.create(device=self.other, user=self.dual, status="READY", duration_minutes=30)
        hold.user = self.dual
        hold.save(update_fields=["user"])
        allocation = ClaimAllocation.objects.create(wait=wait, hold=hold, visible_at=hold.visible_at,
            expires_at=hold.expires_at, window_seconds=int((hold.expires_at-hold.visible_at).total_seconds()))
        ClaimNotification.objects.create(allocation=allocation, recipient=self.dual, visible_at=hold.visible_at)
        dual, dual_headers = self.session(self.dual)
        ready.clear(); release.clear()
        with ThreadPoolExecutor(max_workers=1) as pool, patch("devices.search.now", side_effect=paused_clock):
            pending = pool.submit(self.worker(lambda: maintenance_preview.compute(self.payload(device_id=self.other.pk), device_data)))
            self.assertTrue(ready.wait(5))
            try:
                with patch("devices.claims.now", return_value=AT):
                    claimed = dual.post(f"/api/claim-allocations/{allocation.pk}/claim/", {}, content_type="application/json", headers=dual_headers)
                    self.assertEqual(claimed.status_code, 200, claimed.content)
            finally:
                release.set()
            snapshot = pending.result(timeout=5)
        self.assertEqual([row["id"] for row in snapshot["holds"]], [hold.pk])
        self.assertEqual(DeviceUse.objects.filter(allocation=allocation).count(), 1)
        self.clock = real_clock
