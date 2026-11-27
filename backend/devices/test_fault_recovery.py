"""Story 4.3. Real application endpoints, PostgreSQL locks and controlled Beijing boundaries."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, connection, connections
from django.test import Client, TransactionTestCase, override_settings

from . import claims, maintenance, matching, reservations, starts
from .management.commands.scan_maintenance import Command as ScanMaintenance
from .availability import valid_hold_at
from .models import (ClaimAllocation, ClaimHold, ClaimNotification, Device, DeviceIssue, DeviceUse, DeviceWait,
                     FaultRequest, MatchHandoff, Notification, Reservation, Server, WaitIssueImpact)
from .waiting import QUOTA_STATUSES


AT = datetime(2026, 12, 31, 6, tzinfo=UTC)  # 14:00 in Beijing
MIN = timedelta(minutes=1)
SEC = timedelta(seconds=1)
FAULTS = "/api/maintenance/faults/"


@override_settings(APPLICATION_RECOVERY_AUTOSTART=False)
class FaultRecoveryTests(TransactionTestCase):
    def setUp(self):
        admin, member = [Group.objects.create(name=role) for role in ("admin", "member")]
        self.users = [get_user_model().objects.create_user(f"fault-{i}") for i in range(5)]
        self.admin = self.users[0]
        self.admin.groups.add(admin)
        for user in self.users[1:]:
            user.groups.add(member)
        self.card = Device.objects.create(server=Server.objects.create(name="实验室"), gpu_identifier="GPU-A", memory_gb=24)
        self.at = AT
        for name in ("faults", "claims", "maintenance", "maintenance_views", "matching", "starts", "views", "uses",
                     "waiting", "intake", "reservations"):
            self.enterContext(patch(f"devices.{name}.now", side_effect=lambda: self.at))
        original = claims.lock_ingress
        self.enterContext(patch("devices.claims.lock_ingress", side_effect=lambda pk, **kwargs:
                                original(pk, received_at=kwargs.get("received_at") or self.at)))
        self.sessions = {user.pk: self.login(user) for user in self.users}
        self.journal = []
        self.addCleanup(self.archive)

    def login(self, user):
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        session = client.get("/api/auth/me/").headers.get("X-Device-Session", "")
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        return client, {"X-Device-Session": session, "X-Application-Account": str(user.pk), "X-CSRFToken": csrf}

    def archive(self):
        if destination := os.environ.get("STORY43_EVIDENCE_DIR"):
            root = Path(destination)
            root.mkdir(parents=True, exist_ok=True)
            rows = {model.__name__: list(model.objects.order_by("pk").values()) for model in (
                DeviceIssue, DeviceWait, WaitIssueImpact, ClaimAllocation, ClaimHold, ClaimNotification,
                DeviceUse, Reservation, Notification, FaultRequest)}
            (root / (self._testMethodName + ".json")).write_text(json.dumps(
                {"observations": self.journal, "committed": rows}, ensure_ascii=False, default=str, indent=2), encoding="utf-8")

    def http(self, user, path, body=None, status=200, headers=None):
        client, bound = self.sessions[user.pk]
        bound = bound if headers is None else headers
        response = (client.get(path, headers=bound) if body is None else
                    client.post(path, body, content_type="application/json", headers=bound))
        self.assertEqual(response.status_code, status, response.content)
        data = response.json()
        self.journal.append({"at": self.at, "user": user.pk, "path": path, "status": status, "response": data})
        return data

    def report(self, reason="风扇停转"):
        return self.http(self.admin, FAULTS, {"request_id": str(uuid4()), "device_id": self.card.pk, "reason": reason})

    def repair(self, issue_id, **fields):
        return self.http(self.admin, f"{FAULTS}{issue_id}/repair/",
                         {"request_id": str(uuid4()), "repair_result": "风扇更换并试机", **fields})

    def join(self, user, minutes=30, status=201):
        return self.http(user, "/api/waits/", {"request_id": str(uuid4()), "device_id": self.card.pk,
                                               "duration_minutes": minutes}, status)

    def original(self, wait_id):
        wait = DeviceWait.objects.get(pk=wait_id)
        return (wait.pk, wait.registered_at, wait.sequence, wait.duration_minutes,
                DeviceWait.objects.filter(pk=wait_id, status__in=QUOTA_STATUSES).count())

    def publish(self, minutes=30):
        wait_id = self.join(self.users[1], minutes)["wait"]["id"]
        matching.scan_matching()
        return ClaimAllocation.objects.get(wait_id=wait_id, active=True)

    def test_ac01_02_13_14_15_real_report_original_use_future_booking_and_private_notification(self):
        current, booked, queued, outsider = self.users[1:]
        use = DeviceUse.objects.create(device=self.card, user=current, start_at=AT-MIN*20, end_at=AT+MIN*40)
        booking = Reservation.objects.create(device=self.card, user=booked, start_at=AT+MIN*40, end_at=AT+MIN*100)
        self.join(queued)
        # The current user also has a future booking, but receives a single event.
        Reservation.objects.create(device=self.card, user=current, start_at=AT+MIN*100, end_at=AT+MIN*160)
        before = DeviceUse.objects.values().get(pk=use.pk)
        self.at += MIN*10
        body = {"request_id": str(uuid4()), "device_id": self.card.pk, "reason": "风扇停转"}
        result = self.http(self.admin, FAULTS, body)
        fault = result["fault"]["id"]
        self.assertEqual(result["fault"]["reported_by_id"], self.admin.pk)
        self.assertEqual(self.http(self.admin, FAULTS, body), result)
        self.assertEqual(self.http(self.admin, f"/api/maintenance/fault-requests/{body['request_id']}/")["result"], result)
        item = self.http(current, "/api/uses/")["uses"][0]
        self.assertEqual((item["display_status"], item["start_at"], item["end_at"]),
                         ("使用中 · 受故障影响", before["start_at"].isoformat(), before["end_at"].isoformat()))
        self.assertEqual(DeviceUse.objects.values().get(pk=use.pk), before)
        client, headers = self.sessions[current.pk]
        estimate = client.patch(f"/api/uses/{use.pk}/estimate/", {"estimated_end_at": use.end_at.isoformat()},
                                content_type="application/json", headers=headers)
        self.assertEqual(estimate.status_code, 200, estimate.content)
        updated = estimate.json()["usage"]
        self.assertEqual((updated["display_status"], updated["fault"]), (item["display_status"], item["fault"]))
        self.journal.append({"estimate_response": updated})
        item = self.http(booked, "/api/reservations/")["reservations"][0]
        self.assertEqual((item["id"], item["start_at"], item["end_at"], item["fault"]["id"]),
                         (booking.pk, booking.start_at.isoformat(), booking.end_at.isoformat(), fault))
        self.assertEqual(self.http(queued, "/api/waits/")["waits"][0]["status"], "AFFECTED")
        for user in (current, booked, queued):
            notices = self.http(user, "/api/notifications/")["notifications"]
            self.assertEqual(len(notices), 1)
            self.assertEqual((notices[0]["record"], notices[0]["issue_id"]), ({"type": "fault", "id": fault}, fault))
            url = f"/api/notifications/{notices[0]['id']}/"
            self.assertEqual(self.http(user, url)["current_record"]["fault"]["id"], fault)
            self.assertEqual(self.http(outsider, url, status=404)["code"], "NOTIFICATION_NOT_FOUND")
        self.assertEqual(self.http(outsider, "/api/notifications/")["notifications"], [])
        self.assertEqual(Notification.objects.filter(issue_id=fault).count(), 3)
        self.assertEqual(self.http(current, f"/api/uses/{use.pk}/release/", {})["code"], "USE_RELEASED")
        self.assertFalse(ClaimAllocation.objects.exists())

    def test_ac03_07_09_10_16_to_19_21_repair_uses_old_order_new_window_and_original_request(self):
        first = self.publish()
        self.at += SEC
        second = self.join(self.users[2])["wait"]["id"]
        original = [self.original(pk) for pk in (first.wait_id, second)]
        self.at += SEC
        result = self.report()
        fault = result["fault"]["id"]
        first.refresh_from_db()
        immutable = first.result
        self.assertEqual((first.active, first.outcome, first.result["issue_id"]), (False, "FAULT", fault))
        self.assertEqual(ClaimHold.objects.filter(valid_hold_at(self.at), pk=first.hold_id).count(), 0)
        self.assertEqual(list(DeviceWait.objects.order_by("sequence").values_list("status", flat=True)), ["AFFECTED"]*2)
        self.assertEqual(original, [self.original(pk) for pk in (first.wait_id, second)])
        matching.scan_matching()
        self.assertEqual(ClaimNotification.objects.count(), 1)
        self.assertEqual(self.join(self.users[3], status=409)["reason_code"], "FAULT")
        self.assertEqual(DeviceWait.objects.count(), 2)
        self.at += MIN*20
        repair_id = str(uuid4())
        recovered = self.repair(fault, request_id=repair_id)
        self.assertTrue(recovered["can_handoff"])
        new = ClaimAllocation.objects.get(active=True)
        self.assertNotEqual(first.pk, new.pk)
        self.assertEqual((new.wait_id, new.visible_at, new.expires_at, new.notification.visible_at),
                         (first.wait_id, self.at, self.at+settings.CLAIM_WINDOW, self.at))
        self.assertEqual(claims.close_allocation(first.pk, reason="CLAIM_PROCESSING_TIMEOUT")[1], immutable)
        self.assertEqual(self.http(self.users[1], f"/api/claim-allocations/{first.pk}/claim/", {}, 409), immutable)
        self.assertTrue(ClaimAllocation.objects.get(pk=new.pk).active)
        self.at += MIN
        successor = self.report("新故障")["fault"]["id"]
        self.assertEqual(self.repair(fault, request_id=repair_id), recovered)
        self.assertTrue(DeviceIssue.objects.get(pk=successor).status == "ACTIVE")
        self.assertEqual(self.http(self.admin, f"{FAULTS}{successor}/repair/", {
            "request_id": repair_id, "repair_result": "风扇更换并试机"}, 409)["code"], "REQUEST_ID_ALREADY_USED")
        self.assertEqual(self.http(self.admin, f"{FAULTS}{fault}/repair/", {
            "request_id": str(uuid4()), "repair_result": "过时修复"}, 409)["code"], "FAULT_ALREADY_CLOSED")

    def audit_hold_closes(self):
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE story43_hold_close (hold_id bigint)")
            cursor.execute("""CREATE FUNCTION story43_record_close() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN INSERT INTO story43_hold_close VALUES (NEW.id); RETURN NEW; END $$""")
            cursor.execute("""CREATE TRIGGER story43_close AFTER UPDATE OF status ON devices_claimhold
                FOR EACH ROW WHEN (NEW.status='CLOSED' AND OLD.status IS DISTINCT FROM NEW.status)
                EXECUTE FUNCTION story43_record_close()""")
        def remove():
            with connection.cursor() as cursor:
                cursor.execute("DROP TRIGGER story43_close ON devices_claimhold")
                cursor.execute("DROP FUNCTION story43_record_close()")
                cursor.execute("DROP TABLE story43_hold_close")
        self.addCleanup(remove)

    def maintenance_case(self, *, submitted, delayed, missed_end=False):
        self.audit_hold_closes()
        self.at = AT+115*MIN
        allocation = self.publish()
        self.at += SEC
        ordinary = self.join(self.users[2])["wait"]["id"]
        original = self.original(allocation.wait_id)
        due = AT+120*MIN
        issue = DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", start_at=due,
            end_at=due+(3*SEC if missed_end else 30*MIN), detail="检修冷却系统")
        self.at = due-2*SEC
        ready, release = Event(), Event()
        confirmed = []
        def slow(_):
            ready.set()
            if not release.wait(10):
                raise RuntimeError("未收到测试线程的确认信号")
        def claimant():
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    self.journal.append({"claim_connection": cursor.fetchone()[0]})
                return self.http(self.users[1], f"/api/claim-allocations/{allocation.pk}/claim/", {}, 409)
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=1) as pool, patch("devices.claims.perform_claim_recheck", side_effect=slow):
            future = pool.submit(claimant) if submitted else None
            try:
                if submitted:
                    self.assertTrue(ready.wait(5))
                    allocation.refresh_from_db()
                    self.assertEqual(allocation.received_at, due-2*SEC)
                self.at = due
                if not delayed:
                    maintenance.scan_due()
                    allocation.refresh_from_db()
                    self.assertEqual((allocation.active, allocation.outcome, allocation.hold.status),
                                     (False, "MAINTENANCE", "CLOSED"))
                    self.assertEqual(ClaimHold.objects.filter(valid_hold_at(due), pk=allocation.hold_id).count(), 0)
                    states = list(DeviceWait.objects.filter(pk__in=[allocation.wait_id, ordinary])
                                  .order_by("sequence").values_list("status", flat=True))
                    self.assertEqual(states, ["AFFECTED", "AFFECTED"])
                    self.journal.append({"at_first_scan_return": due, "original_result": allocation.result,
                                         "hold": allocation.hold.status, "wait_states": states})
                if missed_end:
                    self.at = issue.end_at+SEC
                elif delayed:
                    self.at += SEC
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    self.journal.append({"scanner_connection": cursor.fetchone()[0]})
            finally:
                release.set()
            if future:
                confirmed.append(future.result(timeout=5))
        # In the missed-interval case a continuing prior use still blocks recovery.
        if missed_end:
            DeviceUse.objects.create(device=self.card, user=self.users[4], start_at=due-SEC, end_at=due+MIN*30)
        for _ in range(2):
            maintenance.scan_due()
            matching.scan_matching()
        allocation.refresh_from_db()
        self.assertEqual((allocation.active, allocation.outcome, allocation.result["interrupted_at"]),
                         (False, "MAINTENANCE", due.isoformat()))
        if confirmed:
            self.assertEqual(confirmed[0], allocation.result)
        self.assertEqual(claims.close_allocation(allocation.pk, reason="CLAIM_PROCESSING_TIMEOUT")[1], allocation.result)
        self.assertEqual(ClaimHold.objects.filter(valid_hold_at(self.at), pk=allocation.hold_id).count(), 0)
        self.assertEqual(DeviceUse.objects.filter(allocation=allocation).count(), 0)
        self.assertEqual(self.original(allocation.wait_id), original)
        self.assertEqual(list(DeviceWait.objects.filter(pk__in=[allocation.wait_id, ordinary]).order_by("sequence")
            .values_list("status", flat=True)), ["AFFECTED", "AFFECTED"])
        if not missed_end:
            self.assertEqual(self.join(self.users[3], status=409)["reason_code"], "MAINTENANCE")
            self.assertEqual(DeviceWait.objects.count(), 2)
        self.assertEqual(ClaimNotification.objects.count(), 1)
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM story43_hold_close WHERE hold_id=%s", [allocation.hold_id])
            closes = cursor.fetchone()[0]
        self.assertEqual(closes, 1)
        self.journal.append({"original": original, "original_allocation": allocation.pk, "result": allocation.result,
            "issue": issue.pk, "start": issue.start_at, "end": issue.end_at, "hold_close_transitions": closes,
            "active_original_holds": 0, "uses_from_original": 0})

    def test_ac04_07_20_21_maintenance_with_ready_allocation_at_1600(self):
        self.maintenance_case(submitted=False, delayed=False)

    def test_ac04_05_06_20_processing_at_1600_then_late_http_and_old_timeout(self):
        self.maintenance_case(submitted=True, delayed=False)

    def test_ac12_23_to_27_delayed_scan_original_http_alone_settles_interrupted_claim(self):
        self.maintenance_case(submitted=True, delayed=True)

    def test_interruption_survives_entire_missed_maintenance_and_late_original_confirmation(self):
        self.maintenance_case(submitted=True, delayed=True, missed_end=True)

    def test_ac08_release_and_verification_and_second_obstacle_then_latest_fit(self):
        use = DeviceUse.objects.create(device=self.card, user=self.users[4], start_at=AT-30*MIN, end_at=AT+60*MIN)
        long_id = self.join(self.users[1], 60)["wait"]["id"]
        self.at += SEC
        short_id = self.join(self.users[2], 20)["wait"]["id"]
        self.at += SEC
        fault = self.report()["fault"]["id"]
        self.at += MIN
        self.assertFalse(self.repair(fault)["can_handoff"])
        matching.scan_matching()
        self.assertFalse(ClaimHold.objects.exists())
        DeviceUse.objects.filter(pk=use.pk).update(release_pending_verification=True)
        self.http(self.users[4], f"/api/uses/{use.pk}/release/", {})
        matching.scan_matching()
        self.assertFalse(ClaimHold.objects.exists())
        obstruction = DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE",
            start_at=self.at, end_at=self.at+10*MIN)
        self.at += MIN
        DeviceUse.objects.filter(pk=use.pk).update(release_pending_verification=False, release_verified_at=self.at)
        matching.scan_matching()
        self.assertFalse(ClaimHold.objects.exists())
        Reservation.objects.create(device=self.card, user=self.users[4], start_at=obstruction.end_at+31*MIN,
                                   end_at=obstruction.end_at+2*60*MIN)
        self.at = obstruction.end_at
        matching.scan_matching()
        allocation = ClaimAllocation.objects.get(active=True)
        self.assertEqual((allocation.wait_id, allocation.eligible_since, allocation.visible_at),
                         (short_id, obstruction.end_at, self.at))
        self.assertEqual(DeviceWait.objects.get(pk=long_id).status, "WAITING")

    def test_q02_ac11_22_recovery_grace_real_start_and_exact_deadline(self):
        for offset, extra in enumerate((None, 25, 115)):
            self.at = AT
            if offset:
                self.card = Device.objects.create(server=self.card.server, gpu_identifier=f"grace-{offset}")
            reservation = Reservation.objects.create(device=self.card, user=self.users[1], start_at=AT, end_at=AT+120*MIN)
            use = None
            if extra:
                use = DeviceUse.objects.create(device=self.card, user=self.users[4], start_at=AT-30*MIN, end_at=AT,
                    released_at=AT, release_pending_verification=True)
            self.at = AT+10*MIN
            issue = self.report()["fault"]["id"]
            self.at = AT+15*MIN
            starts.scan_start(reservation.pk)
            self.assertEqual(Reservation.objects.get(pk=reservation.pk).status, "CONFIRMED")
            self.at = AT+20*MIN
            self.repair(issue)
            if extra:
                self.at = AT+extra*MIN
                DeviceUse.objects.filter(pk=use.pk).update(release_pending_verification=False, release_verified_at=self.at)
            starts.scan_start(reservation.pk)
            reservation.refresh_from_db()
            expected = AT+min((extra or 20)+15, 120)*MIN
            self.assertEqual((reservation.registration_deadline, reservation.end_at), (expected, AT+120*MIN))
            self.journal.append({"reservation_id": reservation.pk, "final_barrier_end": self.at,
                                 "deadline": expected, "unchanged_end": reservation.end_at})
            self.at = expected if offset else expected-SEC
            path = f"/api/reservations/{reservation.pk}/start/"
            if not offset:
                original = starts.lock_ingress
                with patch("devices.starts.lock_ingress", side_effect=lambda *args, **kwargs: original(
                        *args, **{**kwargs, "received_at": self.at})):
                    self.http(self.users[1], path, {"request_id": str(uuid4()), "version": 1})
                self.assertEqual(DeviceUse.objects.get(reservation=reservation).end_at, reservation.end_at)
            else:
                starts.scan_start(reservation.pk)
                self.assertEqual(Reservation.objects.get(pk=reservation.pk).status, "EXPIRED")

    def test_q02_fault_after_grace_never_revives_expired_booking(self):
        reservation = Reservation.objects.create(device=self.card, user=self.users[1], start_at=AT, end_at=AT+120*MIN)
        self.at = AT+15*MIN
        starts.scan_start(reservation.pk)
        before = Reservation.objects.values().get(pk=reservation.pk)
        self.assertEqual(before["status"], "EXPIRED")
        self.at += MIN
        issue = self.report()["fault"]["id"]
        self.at = AT+20*MIN
        self.repair(issue)
        starts.scan_start(reservation.pk)
        self.assertEqual(Reservation.objects.values().get(pk=reservation.pk), before)
        self.assertFalse(Notification.objects.filter(issue_id=issue).exists())

    def test_permissions_three_rounds_and_atomic_notification_failure(self):
        outsider = self.users[1]
        other = self.users[2]
        other.groups.add(Group.objects.get(name="admin"))
        self.sessions[other.pk] = self.login(other)
        body = {"request_id": str(uuid4()), "device_id": self.card.pk, "reason": "掉卡"}
        _, headers = self.sessions[self.admin.pk]
        for _ in range(3):
            self.http(outsider, FAULTS, body, 403)
            self.http(self.admin, FAULTS, body, 409, {**headers, "X-Device-Session": "old"})
            self.http(self.admin, FAULTS, body, 403, {"X-Device-Session": headers["X-Device-Session"]})
        first = self.publish()
        self.at += SEC
        with patch.object(Notification.objects, "bulk_create", side_effect=DatabaseError("notification transaction failure")):
            self.http(self.admin, FAULTS, body, 503)
        self.assertTrue(ClaimAllocation.objects.get(pk=first.pk).active)
        self.assertFalse(DeviceIssue.objects.exists())
        self.assertFalse(FaultRequest.objects.exists())
        result = self.http(self.admin, FAULTS, body)
        url = f"{FAULTS}{result['fault']['id']}/repair/"
        repair = {"request_id": str(uuid4()), "repair_result": "已检修"}
        for _ in range(3):
            self.http(outsider, url, repair, 403)
            self.http(self.admin, url, repair, 409, {**headers, "X-Device-Session": "old"})
            self.http(self.admin, url, repair, 403, {"X-Device-Session": headers["X-Device-Session"]})
            self.http(other, f"/api/maintenance/fault-requests/{body['request_id']}/", status=404)
        self.assertEqual(Notification.objects.count(), 1)
        self.assertEqual(FaultRequest.objects.count(), 1)

    def test_join_insert_crossing_effective_maintenance_start_rolls_back_wait(self):
        due = self.at+SEC
        DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", start_at=due, end_at=due+MIN)
        insert = DeviceWait.objects.create
        def cross(**fields):
            row = insert(**fields)
            self.at = due
            return row
        with patch.object(DeviceWait.objects, "create", side_effect=cross):
            self.assertEqual(self.join(self.users[1], status=409)["reason_code"], "MAINTENANCE")
        self.assertFalse(DeviceWait.objects.exists())
        self.at = due+MIN
        self.assertEqual(self.join(self.users[1])["wait"]["registered_at"], self.at.isoformat())

    def test_release_callback_handles_whole_missed_interval_before_reusing_original_candidate(self):
        old = self.publish()
        DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", start_at=AT+SEC, end_at=AT+2*SEC)
        use = DeviceUse.objects.create(device=self.card, user=self.users[2], start_at=AT-MIN, end_at=AT+MIN)
        self.at = AT+3*SEC
        self.http(self.users[2], f"/api/uses/{use.pk}/release/", {})
        old.refresh_from_db()
        self.assertEqual(old.outcome, "MAINTENANCE")
        new = ClaimAllocation.objects.get(active=True)
        self.assertEqual((new.wait_id, new.visible_at, new.eligible_since), (old.wait_id, self.at, self.at))
        self.assertNotEqual(new.pk, old.pk)
        self.assertEqual(claims.close_allocation(old.pk, reason="CLAIM_EXPIRED")[1], old.result)

    def test_actual_42_pending_and_activated_writes_drive_ordinary_queue_only_when_effective(self):
        url = "/api/maintenance/plans/"
        due = AT+5*MIN
        body = {"request_id": str(uuid4()), "device_id": self.card.pk, "reason": "例行检修",
                "start_at": due.isoformat(), "end_at": (due+30*MIN).isoformat(), "adjustments": []}
        plan = self.http(self.admin, url, body)
        wait = self.join(self.users[1])["wait"]["id"]
        self.assertIsNone(plan["issue_id"])
        self.assertIsNone(matching.current_gap(self.card.pk, self.at)["end_at"])
        receipt = self.http(self.admin, f"{url}{plan['id']}/activate/",
                            {"request_id": str(uuid4()), "expected_version": 1})
        self.assertEqual(receipt["code"], "MAINTENANCE_ACTIVE")
        self.assertEqual(matching.current_gap(self.card.pk, self.at)["end_at"], due)
        matching.scan_matching()
        self.assertEqual(DeviceWait.objects.get(pk=wait).status, "WAITING")
        self.at = due
        maintenance.scan_due()
        self.assertEqual(DeviceWait.objects.get(pk=wait).status, "AFFECTED")
        self.assertEqual(WaitIssueImpact.objects.get(wait_id=wait).issue_id, receipt["issue_id"])
        self.assertFalse(ClaimNotification.objects.exists())
        self.at = due+30*MIN
        maintenance.scan_due()
        self.assertEqual(ClaimAllocation.objects.get(active=True).wait_id, wait)

    def immediate(self, device):
        return {"request_id": str(uuid4()), "device_id": device.pk, "duration_minutes": "30",
                "start_mode": "now", "min_memory_gb": "8"}

    def test_full_missed_issue_preserves_priority_at_real_immediate_http_for_ready_and_processing(self):
        for index, user in enumerate(self.users[1:3]):
            self.card = Device.objects.create(server=self.card.server, gpu_identifier=f"missed-{index}", memory_gb=24)
            self.at = AT+index*60*MIN
            wait_id = self.join(user)["wait"]["id"]
            matching.scan_matching()
            old = ClaimAllocation.objects.get(wait_id=wait_id, active=True)
            if index:
                self.at += SEC
                self.assertIsInstance(claims.receive_claim(old.pk, account_id=user.pk), ClaimAllocation)
            self.at += SEC
            DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", start_at=self.at, end_at=self.at+SEC)
            self.at = old.expires_at+MIN
            body = self.immediate(self.card)
            reply = self.http(self.users[4], "/api/applications/", body, 409)
            self.assertEqual(reply["reason_code"], "WAITING_PRIORITY")
            handoff = MatchHandoff.objects.get(application_event__request_id=body["request_id"])
            self.assertEqual(handoff.result["waiting_cutoff_at"], self.at.isoformat())
            self.assertEqual(handoff.allocation.wait_id, wait_id)
            self.assertNotEqual(handoff.allocation_id, old.pk)
            old.refresh_from_db()
            self.assertEqual(old.outcome, "MAINTENANCE")
            self.assertFalse(DeviceUse.objects.filter(device=self.card).exists())
            self.journal.append({"old_allocation": old.pk, "old_result": old.result, "handoff": handoff.result})

    def test_legacy_affected_without_impact_link_has_priority_on_first_real_immediate(self):
        wait = DeviceWait.objects.create(device=self.card, user=self.users[1], status="AFFECTED",
            registered_at=AT-5*MIN, sequence=12, duration_minutes=30)
        DeviceIssue.objects.create(device=self.card, kind="FAULT", status="INACTIVE", start_at=AT-MIN, recovered_at=AT)
        self.assertFalse(WaitIssueImpact.objects.filter(wait=wait).exists())
        body = self.immediate(self.card)
        self.assertEqual(self.http(self.users[4], "/api/applications/", body, 409)["reason_code"], "WAITING_PRIORITY")
        self.assertEqual(ClaimAllocation.objects.get(active=True).wait_id, wait.pk)
        self.assertFalse(DeviceUse.objects.exists())

    def test_real_immediate_received_inside_fault_cannot_backdate_use_after_repair(self):
        issue = self.report()["fault"]["id"]
        self.at += MIN
        received = self.at
        body = self.immediate(self.card)
        accepted, resume = Event(), Event()
        settle = reservations.settle
        def after_receipt(*args):
            accepted.set()
            if not resume.wait(12):
                raise RuntimeError("测试未解除立即申请复检")
            return settle(*args)
        def immediate_request():
            try:
                return self.http(self.users[4], "/api/applications/", body, 409)
            finally:
                connections.close_all()
        with patch("devices.reservations.settle", side_effect=after_receipt), ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(immediate_request)
            try:
                self.assertTrue(accepted.wait(6))
                self.at += MIN
                self.repair(issue)
            finally:
                resume.set()
            result = future.result(timeout=8)
        self.assertEqual(result["reason_code"], "FAULT")
        self.assertEqual(result["conflicts"][0]["overlap"], {"start_at": received.isoformat(), "end_at": self.at.isoformat()})
        self.assertFalse(DeviceUse.objects.exists())
        self.assertEqual(self.http(self.users[4], "/api/applications/", self.immediate(self.card))["code"], "USE_CONFIRMED")

    def test_fault_clock_protects_empty_card_then_release_and_recovery_boundaries(self):
        first = self.report()
        issue = first["fault"]["id"]
        self.at -= SEC
        body = {"request_id": str(uuid4()), "device_id": self.card.pk, "reason": "另一故障"}
        self.assertEqual(self.http(self.admin, FAULTS, body, 503)["code"], "FAULT_CLOCK_UNCERTAIN")
        self.assertEqual(DeviceIssue.objects.filter(status="ACTIVE").count(), 1)
        self.assertEqual(FaultRequest.objects.count(), 1)
        damaged_replay = {"request_id": first["request_id"], "device_id": self.card.pk+999999, "reason": "改变目标"}
        self.assertEqual(self.http(self.admin, FAULTS, damaged_replay, 409)["code"], "REQUEST_ID_ALREADY_USED")
        self.at = AT+3*MIN
        use = DeviceUse.objects.create(device=self.card, user=self.users[4], start_at=AT-MIN, end_at=AT+60*MIN)
        self.http(self.users[4], f"/api/uses/{use.pk}/release/", {})
        self.at -= MIN
        repair = {"request_id": str(uuid4()), "repair_result": "修好"}
        url = f"{FAULTS}{issue}/repair/"
        self.assertEqual(self.http(self.admin, url, repair, 503)["code"], "FAULT_CLOCK_UNCERTAIN")
        self.assertIsNone(DeviceIssue.objects.get(pk=issue).recovered_at)
        self.at = AT+5*MIN
        self.http(self.admin, FAULTS, body, 409)
        self.at -= MIN
        self.assertEqual(self.http(self.admin, url, repair, 503)["code"], "FAULT_CLOCK_UNCERTAIN")
        self.at += MIN
        self.http(self.admin, url, repair)
        self.assertEqual(self.http(self.admin, f"{FAULTS}{issue+999999}/repair/", repair, 409)["code"], "REQUEST_ID_ALREADY_USED")
        self.at -= MIN
        join = {"request_id": str(uuid4()), "device_id": self.card.pk, "duration_minutes": 12}
        self.assertEqual(self.http(self.users[3], "/api/waits/", join, 503)["code"], "WAIT_CLOCK_UNCERTAIN")
        self.assertFalse(DeviceWait.objects.exists())
        self.at += MIN
        self.http(self.users[3], "/api/waits/", join, 201)

    def test_missed_processing_timeout_before_issue_returns_priority_while_ready_expiry_ends_wait(self):
        for processing in (True, False):
            self.card = Device.objects.create(server=self.card.server, gpu_identifier=f"timeout-{processing}", memory_gb=24)
            self.at = AT if processing else AT+60*MIN
            user = self.users[1] if processing else self.users[2]
            wait_id = self.join(user)["wait"]["id"]
            matching.scan_matching()
            old = ClaimAllocation.objects.get(wait_id=wait_id, active=True)
            if processing:
                self.at += SEC
                claims.receive_claim(old.pk, account_id=user.pk)
                self.at += settings.CLAIM_PROCESSING+SEC
            else:
                self.at = old.expires_at+SEC
            DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", start_at=self.at, end_at=self.at+MIN)
            self.at += 2*MIN
            result = self.http(self.users[4], "/api/applications/", self.immediate(self.card), 409 if processing else 200)
            if processing:
                self.assertEqual(result["reason_code"], "WAITING_PRIORITY")
                self.assertEqual(ClaimAllocation.objects.get(wait_id=wait_id, active=True).visible_at, self.at)
            else:
                self.assertEqual(result["code"], "USE_CONFIRMED")
                maintenance.scan_due()
            old.refresh_from_db()
            self.assertEqual(old.outcome, "CLAIM_PROCESSING_TIMEOUT" if processing else "CLAIM_EXPIRED")

    def test_concurrent_distinct_report_ids_create_one_fault_and_one_notification_per_recipient(self):
        other_admin = self.users[4]
        other_admin.groups.add(Group.objects.get(name="admin"))
        self.sessions[other_admin.pk] = self.login(other_admin)
        self.join(self.users[1])
        self.at += SEC
        self.join(self.users[2])
        self.at += SEC
        barrier = Barrier(2)
        def report(actor):
            client, headers = self.sessions[actor.pk]
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pid = cursor.fetchone()[0]
                request_id = str(uuid4())
                barrier.wait(timeout=8)
                reply = client.post(FAULTS, {"request_id": request_id, "device_id": self.card.pk, "reason": "并发登记"},
                                    content_type="application/json", headers=headers)
                return pid, request_id, reply.status_code, reply.json()
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(report, (self.admin, other_admin)))
        self.assertEqual(sorted(item[2] for item in results), [200, 409])
        self.assertEqual(len({item[0] for item in results}), 2)
        self.assertEqual(len({item[1] for item in results}), 2)
        issue = DeviceIssue.objects.get()
        self.assertEqual({item[3]["fault"]["id"] for item in results}, {issue.pk})
        self.assertCountEqual(Notification.objects.filter(issue=issue).values_list("recipient_id", flat=True),
                              [self.users[1].pk, self.users[2].pk])
        self.journal.append({"concurrent_http": results})

    def test_wait_list_prefers_active_over_repaired_and_keeps_both_historical_links(self):
        wait = self.join(self.users[1])["wait"]["id"]
        DeviceUse.objects.create(device=self.card, user=self.users[4], start_at=AT-MIN, end_at=AT+60*MIN)
        self.at += SEC
        prior = DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", start_at=self.at, end_at=AT+10*MIN)
        maintenance.scan_due()
        self.at += SEC
        newer = self.report()["fault"]["id"]
        self.at += SEC
        self.repair(newer)
        current = self.http(self.users[1], "/api/waits/")["waits"][0]
        self.assertEqual((current["status"], current["affected_issue"]["id"]), ("AFFECTED", prior.pk))
        self.at = prior.end_at
        historical = self.http(self.users[1], "/api/waits/")["waits"][0]
        self.assertEqual(historical["affected_issue"]["id"], newer)
        self.assertCountEqual(WaitIssueImpact.objects.filter(wait_id=wait).values_list("issue_id", flat=True), [prior.pk, newer])

    def test_one_off_maintenance_command_reports_settlement_failure_and_skips_busy_devices(self):
        DeviceIssue.objects.create(device=self.card, kind="MAINTENANCE", start_at=AT, end_at=AT+MIN)
        error = StringIO()
        with patch("devices.claims.reconcile_queue", side_effect=DatabaseError("故障注入")), redirect_stderr(error):
            with self.assertRaises(SystemExit) as failure:
                ScanMaintenance(stderr=error).run_from_argv(["manage.py", "scan_maintenance"])
        self.assertEqual(failure.exception.code, 1)
        self.assertIn(str(self.card.pk), error.getvalue())
        with patch("devices.claims.scan_claims", return_value=[
                {"code": "GPU_LOCKED", "device_id": self.card.pk}, {"code": "MATCH_BUSY", "device_id": self.card.pk}]):
            self.assertEqual(maintenance.scan_due(), 0)
        self.journal.append({"command_exit": failure.exception.code, "stderr": error.getvalue()})
