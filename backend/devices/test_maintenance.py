"""4.2 real PostgreSQL coordination, atomic batch changes and admission ordering."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, connections, transaction
from django.test import Client, TransactionTestCase

from . import maintenance as m, reservations, intake
from .application import normalize_application
from .models import (Device, Server, Reservation, DeviceUse, ClaimHold, DeviceIssue, DeviceWait,
    MaintenancePlan, MaintenanceVersion, MaintenanceDecision, MaintenanceDecisionHistory,
    MaintenanceFeedback, MaintenanceActivation, IntakeEntry)

AT = datetime(2026, 12, 31, 7, tzinfo=UTC)  # 15:00 Beijing, maintenance 16–18.


class MaintenanceCoordinationTests(TransactionTestCase):
    def setUp(self):
        member, admin = Group.objects.create(name="member"), Group.objects.create(name="admin")
        self.users = []
        for name, roles in (("maint-admin", [admin]), ("member-a", [member]), ("member-b", [member]), ("dual", [admin, member])):
            user = get_user_model().objects.create_user(name)
            user.groups.add(*roles)
            self.users.append(user)
        self.admin, self.a, self.b, self.dual = self.users
        server = Server.objects.create(name="maintenance-server")
        self.gpu = Device.objects.create(server=server, gpu_identifier="A", memory_gb=24)
        self.other = Device.objects.create(server=server, gpu_identifier="B", memory_gb=24)
        self.enterContext(patch("devices.maintenance.now", return_value=AT))
        self.enterContext(patch("devices.reservations.now", return_value=AT))
        self.enterContext(patch("devices.maintenance_views.now", return_value=AT))
        self.enterContext(patch("devices.intake.now", return_value=AT))
        self.enterContext(patch("devices.views.now", return_value=AT))
        self.evidence = []
        self.addCleanup(self.save_evidence)

    def save_evidence(self):
        root = os.environ.get("STORY42_EVIDENCE_DIR")
        if root:
            path = Path(root); path.mkdir(parents=True, exist_ok=True)
            (path / (self._testMethodName + ".json")).write_text(json.dumps({"observations": self.evidence,
                "plans": list(MaintenancePlan.objects.values()), "versions": list(MaintenanceVersion.objects.values()),
                "reservations": list(Reservation.objects.values()), "issues": list(DeviceIssue.objects.values()),
                "receipts": list(MaintenanceActivation.objects.values()), "feedback": list(MaintenanceFeedback.objects.values()),
                "decisions": list(MaintenanceDecision.objects.values()), "history": list(MaintenanceDecisionHistory.objects.values())},
                default=str, ensure_ascii=False, indent=2), encoding="utf-8")

    def t(self, hour): return AT + timedelta(hours=hour-15)
    def reservation(self, user=None, device=None, start=17, end=19, **fields):
        return Reservation.objects.create(user=user or self.a, device=device or self.gpu,
            start_at=self.t(start), end_at=self.t(end), min_memory_gb="8", **fields)
    def content(self, changes=(), **fields):
        return {"request_id": str(uuid4()), "device_id": self.gpu.pk, "start_at": self.t(16).isoformat(),
            "end_at": self.t(18).isoformat(), "reason": "更换风扇", "adjustments": [
                {"reservation_id": r.pk, "device_id": device.pk, "start_at": self.t(start).isoformat(), "end_at": self.t(end).isoformat()}
                for r, device, start, end in changes], **fields}
    def save(self, body): return m.save_plan(body, self.admin.pk)
    def opinion(self, plan, user=None, value="AGREE", version=1, revision=0):
        return m.decide(plan, {"expected_version": version, "decision_revision": revision, "decision": value}, (user or self.a).pk)
    def activate(self, plan, version=1, actor=None, **fields):
        result = m.activate(plan, {"expected_version": version, "request_id": str(uuid4()), **fields}, (actor or self.admin).pk, AT)
        self.evidence.append(result); return result
    def current(self, plan): return m.plan_data(MaintenancePlan.objects.get(pk=plan))
    def assert_original(self, record):
        record.refresh_from_db(); self.assertEqual((record.start_at, record.end_at, record.version), (self.t(17), self.t(19), 1))
        self.assertFalse(DeviceIssue.objects.exists())

    def test_ac01_separate_reservation_use_hold_save_is_pending_and_original_unchanged(self):
        for kind in ("reservation", "use", "hold"):
            with self.subTest(kind=kind):
                if kind == "reservation": record = self.reservation()
                elif kind == "use": record = DeviceUse.objects.create(device=self.gpu, user=self.a, start_at=self.t(14), end_at=self.t(17))
                else: record = ClaimHold.objects.create(device=self.gpu, user=self.a, start_at=self.t(15), end_at=self.t(17), visible_at=self.t(14), expires_at=self.t(15.1))
                before = type(record).objects.values().get(pk=record.pk)
                plan = self.save(self.content())
                self.assertFalse(MaintenancePlan.objects.get(pk=plan).issue_id)
                record.refresh_from_db(); self.assertEqual(before, type(record).objects.values().get(pk=record.pk))
                self.assertEqual(self.activate(plan)["code"], "MAINTENANCE_CONFLICT")
                record.delete()

    def test_ac02_03_pending_does_not_block_real_booking_or_continuous_gap(self):
        from .matching import current_gap, select_candidate
        plan = self.save(self.content())
        boundary = self.reservation(user=self.b, start=18.5, end=19.5)
        wait = DeviceWait.objects.create(device=self.gpu, user=self.a, registered_at=self.t(14), sequence=1, duration_minutes=170)
        self.assertEqual(current_gap(self.gpu.pk, self.t(15.5))["end_at"], self.t(18.5))
        self.assertEqual(select_candidate(self.gpu.pk, self.t(15.5))["candidate_id"], wait.pk)
        payload = {"request_id": str(uuid4()), "device_id": self.gpu.pk, "start_mode": "scheduled",
            "start_at": self.t(15.5).isoformat(), "duration_minutes": "180", "min_memory_gb": "8"}
        status, result = reservations.submit_application(payload, account_id=self.a.pk, received_at=AT)
        self.assertEqual(status, 200, result)
        self.assertEqual(Reservation.objects.get(pk=result["reservation"]["id"]).end_at, self.t(18.5))
        self.assertFalse(DeviceIssue.objects.exists())
        self.evidence.append(result)

    def test_ac04_05_11_12_versions_and_history_old_confirmation_never_authorizes(self):
        original = self.reservation()
        body = self.content([(original, self.gpu, 18, 20)]); plan = self.save(body)
        self.assertEqual(self.current(plan)["status"], "PENDING")
        self.assertEqual(self.activate(plan)["code"], "CONFIRMATIONS_REQUIRED"); self.assert_original(original)
        self.opinion(plan, value="DISAGREE")
        self.assertEqual(self.current(plan)["status"], "DISPUTED")
        self.assertEqual(self.activate(plan)["code"], "CONFIRMATIONS_REQUIRED"); self.assert_original(original)
        self.opinion(plan, revision=1)
        revised = {**body, "request_id": str(uuid4()), "expected_version": 1, "reason": "更换风扇及清洁"}
        m.save_plan(revised, self.admin.pk, plan)
        self.assertEqual(self.current(plan)["current"]["decisions"][0]["decision"], "PENDING")
        with self.assertRaises(m.CoordinationError) as caught: self.opinion(plan, revision=2)
        self.assertEqual(caught.exception.code, "STALE_VERSION")
        self.assertEqual(MaintenanceVersion.objects.count(), 2)
        self.assertEqual(MaintenanceDecisionHistory.objects.count(), 2)
        self.assert_original(original)

    def test_ac06_13_14_atomic_success_keeps_original_id_and_confirmation_snapshot(self):
        original = self.reservation()
        body = self.content([(original, self.gpu, 18, 20)]); plan = self.save(body)
        self.opinion(plan)
        result = self.activate(plan)
        self.assertEqual(result["code"], "MAINTENANCE_ACTIVE")
        original.refresh_from_db(); self.assertEqual((original.start_at, original.end_at, original.version), (self.t(18), self.t(20), 2))
        issue = DeviceIssue.objects.get(); self.assertEqual((issue.start_at, issue.end_at, issue.status), (self.t(16), self.t(18), "ACTIVE"))
        snapshot = MaintenanceVersion.objects.get(plan_id=plan).adjustments.get()
        self.assertEqual(snapshot.before["start_at"], self.t(17).isoformat())
        self.assertEqual(result["changed_reservations"][0]["id"], original.pk)

    def test_ac07_15_new_conflict_precise_half_open_intersection_and_no_partial_change(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)]))
        self.opinion(plan)
        new = self.reservation(user=self.b, start=19, end=20)
        result = self.activate(plan)
        self.assertEqual(result["code"], "MAINTENANCE_CONFLICT")
        self.assertIn({"start_at": self.t(19).isoformat(), "end_at": self.t(20).isoformat()}, [c["overlap"] for c in result["conflicts"]])
        self.assert_original(original); new.refresh_from_db(); self.assertEqual(new.start_at, self.t(19))

    def test_ac08_use_requires_real_release_and_hold_real_close(self):
        for kind in ("use", "hold"):
            with self.subTest(kind=kind):
                if kind == "use": record = DeviceUse.objects.create(device=self.gpu, user=self.a, start_at=self.t(14), end_at=self.t(17))
                else: record = ClaimHold.objects.create(device=self.gpu, user=self.a, start_at=self.t(15), end_at=self.t(17), visible_at=self.t(14), expires_at=self.t(15.1))
                plan = self.save(self.content())
                self.assertEqual(self.activate(plan)["code"], "MAINTENANCE_CONFLICT")
                if kind == "use": record.released_at = AT; record.save(update_fields=["released_at"])
                else: record.status = "CLOSED"; record.save(update_fields=["status"])
                self.assertEqual(self.activate(plan)["code"], "MAINTENANCE_ACTIVE")
                DeviceIssue.objects.filter(pk=MaintenancePlan.objects.get(pk=plan).issue_id).update(status="INACTIVE")
                record.delete()

    def test_ac09_10_16_due_scan_restart_idempotent_and_late_activation_rejected(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)]))
        self.opinion(plan)
        with patch("devices.maintenance.now", return_value=self.t(16)):
            m.scan_due(); m.scan_due()
            # This is a fresh HTTP request received at 16:00; the two lock-wait
            # tests below keep their earlier received timestamp while blocked.
            late = m.activate(plan, {"request_id": str(uuid4()), "expected_version": 1}, self.admin.pk, self.t(16))
            self.assertEqual(late["code"], "MAINTENANCE_START_PASSED")
        self.assertEqual(MaintenanceFeedback.objects.filter(kind="DUE").count(), 1)
        self.assertIn("重新确认可执行时段", MaintenanceFeedback.objects.get(kind="DUE").result["message"])
        self.assert_original(original)

    def test_two_members_dedup_each_member_required_and_private_member_view(self):
        first, second = self.reservation(), self.reservation(user=self.b, start=19, end=20)
        plan = self.save(self.content([(first, self.gpu, 18, 19), (second, self.gpu, 19, 20.5)]))
        self.assertEqual(MaintenanceDecision.objects.count(), 2)
        self.opinion(plan)
        self.assertEqual(self.activate(plan)["code"], "CONFIRMATIONS_REQUIRED")
        member_data = m.plan_data(MaintenancePlan.objects.get(pk=plan), self.a.pk)
        self.assertEqual([r["reservation_id"] for r in member_data["current"]["adjustments"]], [first.pk])
        self.assertEqual([d["member_id"] for d in member_data["current"]["decisions"]], [self.a.pk])
        self.assertNotIn("history", member_data); self.assertNotIn("feedback", member_data)
        self.opinion(plan, self.b); self.assertEqual(self.activate(plan)["code"], "MAINTENANCE_ACTIVE")

    def test_same_version_opinion_change_withdraw_revision_and_active_guard(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)]))
        self.opinion(plan)
        self.opinion(plan, value="PENDING", revision=1)
        with self.assertRaises(m.CoordinationError) as caught: self.opinion(plan, value="DISAGREE", revision=1)
        self.assertEqual(caught.exception.code, "STALE_DECISION")
        self.assertEqual(self.activate(plan)["code"], "CONFIRMATIONS_REQUIRED")
        self.opinion(plan, revision=2); self.assertEqual(self.activate(plan)["code"], "MAINTENANCE_ACTIVE")
        with self.assertRaises(m.CoordinationError) as caught: self.opinion(plan, revision=3, value="PENDING")
        self.assertEqual(caught.exception.code, "PLAN_ALREADY_ACTIVE")
        self.assertEqual(MaintenanceDecisionHistory.objects.count(), 3)

    def test_save_activation_retries_bound_to_parameters_and_unique_issue(self):
        original = self.reservation(); body = self.content([(original, self.gpu, 18, 20)])
        plan = self.save(body); self.assertEqual(self.save(body), plan)
        with self.assertRaises(m.CoordinationError): self.save({**body, "reason": "changed"})
        self.opinion(plan); rid = str(uuid4())
        first = self.activate(plan, request_id=rid); second = self.activate(plan, request_id=rid)
        self.assertEqual(first, second); self.assertEqual(DeviceIssue.objects.count(), 1)
        with self.assertRaises(m.CoordinationError): self.activate(plan, request_id=rid, expected_version=2)

    def test_cross_card_owner_conflict_and_batch_internal_conflict(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.other, 18, 20)])); self.opinion(plan)
        other = self.reservation(device=self.gpu, start=19, end=20)
        self.assertEqual(self.activate(plan)["code"], "MAINTENANCE_CONFLICT"); self.assert_original(original)
        other.delete()
        second = self.reservation(user=self.b, start=19, end=20)
        plan2 = self.save(self.content([(original, self.other, 18, 20), (second, self.other, 19, 21)]))
        self.opinion(plan2); self.opinion(plan2, self.b)
        self.assertIn("BATCH_OVERLAP", [c["code"] for c in self.activate(plan2)["conflicts"]])
        self.assert_original(original)

    def test_full_batch_excludes_all_originals_and_checks_final_arrangements(self):
        first = self.reservation(); second = self.reservation(user=self.b, start=19, end=21)
        plan = self.save(self.content([(first, self.gpu, 19, 21), (second, self.gpu, 18, 19)]))
        self.opinion(plan); self.opinion(plan, self.b)
        self.assertEqual(self.activate(plan)["code"], "MAINTENANCE_ACTIVE")
        first.refresh_from_db(); second.refresh_from_db(); self.assertEqual((first.start_at, second.start_at), (self.t(19), self.t(18)))

    def test_admin_recusal_and_single_admin(self):
        original = self.reservation(user=self.dual)
        plan = self.save(self.content([(original, self.gpu, 18, 20)])); self.opinion(plan, self.dual)
        self.assertEqual(self.activate(plan, actor=self.dual)["code"], "ADMIN_RECUSAL_REQUIRED")
        self.admin.groups.remove(Group.objects.get(name="admin"))
        self.assertEqual(self.activate(plan, actor=self.dual)["code"], "MAINTENANCE_ACTIVE")

    def test_minimum_memory_missing_must_be_versioned_no_change_existing_requirement(self):
        original = self.reservation(); body = self.content([(original, self.gpu, 18, 20)])
        for minimum in ("7", "9"):
            body["request_id"] = str(uuid4()); body["adjustments"][0]["min_memory_gb"] = minimum
            with self.assertRaises(m.CoordinationError): self.save(body)
        original.min_memory_gb = None; original.save(update_fields=["min_memory_gb"])
        del body["adjustments"][0]["min_memory_gb"]
        with self.assertRaises(m.CoordinationError): self.save(body)
        body["adjustments"][0]["min_memory_gb"] = "8"; body["request_id"] = str(uuid4())
        plan = self.save(body); self.opinion(plan); self.assertEqual(self.activate(plan)["code"], "MAINTENANCE_ACTIVE")

    def test_lock_wait_cross_start_and_late_insert_rolls_back_entire_batch(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)])); self.opinion(plan)
        create = DeviceIssue.objects.create
        clock = {"value": AT}
        def delayed_issue(**kwargs):
            result = create(**kwargs); clock["value"] = self.t(16); return result
        with patch("devices.maintenance.now", side_effect=lambda: clock["value"]), patch("devices.maintenance.DeviceIssue.objects.create", side_effect=delayed_issue):
            result = self.activate(plan)
        self.assertEqual(result["code"], "MAINTENANCE_START_PASSED")
        self.assert_original(original)

    def test_failure_during_second_change_rolls_back_all_business_writes(self):
        first, second = self.reservation(), self.reservation(user=self.b, start=19, end=21)
        plan = self.save(self.content([(first, self.gpu, 19, 21), (second, self.gpu, 18, 19)])); self.opinion(plan); self.opinion(plan, self.b)
        actual = reservations.confirm_change
        def fail_second(*args):
            if args[2].pk == second.pk: raise DatabaseError("injected atomic rollback")
            return actual(*args)
        with patch("devices.maintenance.reservations.confirm_change", side_effect=fail_second), self.assertRaises(DatabaseError): self.activate(plan)
        self.assert_original(first); second.refresh_from_db(); self.assertEqual(second.version, 1)

    def worker(self, callback):
        def run():
            try: return callback()
            finally: connections.close_all()
        return run

    def test_ordinary_intake_first_then_maintenance_waits_and_reports_new_conflict(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)])); self.opinion(plan)
        body = {"request_id": str(uuid4()), "device_id": self.gpu.pk, "start_mode": "scheduled",
            "start_at": self.t(19).isoformat(), "duration_minutes": "60", "min_memory_gb": "8"}
        application = normalize_application(body, account_id=self.b.pk, received_at=AT)
        prior = reservations.record_intake(application, body)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.worker(lambda: self.activate(plan)))
                for _ in range(100):
                    if MaintenanceActivation.objects.exists(): break
                    __import__('time').sleep(.01)
                self.assertFalse(pending.done())
                reservations.settle(prior, application.min_memory_gb)
                result = pending.result(timeout=5)
            self.assertEqual(result["code"], "MAINTENANCE_CONFLICT")
            self.assert_original(original)
        finally: prior._lease.close()

    def test_maintenance_first_prevents_later_ordinary_application_overtaking(self):
        plan = self.save(self.content())
        attempt = m.receive_activation(plan, {"request_id": str(uuid4()), "expected_version": 1}, self.admin.pk, AT)
        body = {"request_id": str(uuid4()), "device_id": self.gpu.pk, "start_mode": "scheduled",
            "start_at": self.t(16.5).isoformat(), "duration_minutes": "60", "min_memory_gb": "8"}
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.worker(lambda: reservations.submit_application(body, account_id=self.b.pk, received_at=AT)))
            for _ in range(100):
                if IntakeEntry.objects.count() == 2: break
                __import__('time').sleep(.01)
            self.assertFalse(pending.done())
            result = m.settle_activation(attempt)
            self.assertEqual(result["code"], "MAINTENANCE_ACTIVE")
            status, reply = pending.result(timeout=5)
        self.assertEqual(status, 409); self.assertEqual(reply["reason_code"], "MAINTENANCE")
        self.evidence.append(reply)

    def test_http_real_roles_csrf_account_binding_and_private_confirmation_three_rounds(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)]))
        def session(user):
            client = Client(enforce_csrf_checks=True); client.force_login(user)
            csrf = client.get('/api/auth/csrf/').json()['csrf_token']; me = client.get('/api/auth/me/')
            return client, {"X-CSRFToken": csrf, "X-Device-Session": me.headers.get("X-Device-Session", ""), "X-Application-Account": str(user.pk)}
        member, mh = session(self.a); other, oh = session(self.b); admin, ah = session(self.admin)
        decision = {"expected_version": 1, "decision_revision": 0, "decision": "AGREE"}
        for _ in range(3):
            self.assertEqual(member.post('/api/maintenance/plans/', self.content(), content_type='application/json', headers=mh).status_code, 403)
            self.assertEqual(admin.post('/api/maintenance/plans/', self.content(), content_type='application/json', headers={**ah, 'X-Device-Session': 'stale'}).status_code, 409)
            self.assertEqual(admin.post('/api/maintenance/plans/', self.content(), content_type='application/json', headers={'X-Device-Session': ah['X-Device-Session']}).status_code, 403)
            url=f'/api/maintenance/confirmations/{plan}/decision/'
            self.assertEqual(other.post(url, decision, content_type='application/json', headers=oh).status_code, 404)
            self.assertEqual(member.post(url, decision, content_type='application/json', headers={**mh, 'X-Application-Account': str(self.b.pk)}).status_code, 409)
        private = member.get('/api/maintenance/confirmations/', headers=mh)
        self.assertEqual(private.status_code, 200, private.content)
        self.assertNotIn('decision_history', private.json()['plans'][0])
        self.assertEqual(member.post(url, decision, content_type='application/json', headers=mh).status_code, 200)
        self.assertEqual(admin.get(f'/api/maintenance/plans/{plan}/', headers=ah).status_code, 200)
        self.evidence.append(private.json())

    def test_second_gpu_earlier_application_is_respected_then_failure_allows_batch(self):
        original = self.reservation()
        plan = self.save(self.content([(original, self.other, 18, 20)])); self.opinion(plan)
        body = {"request_id": str(uuid4()), "device_id": self.other.pk, "start_mode": "scheduled",
            "start_at": self.t(19).isoformat(), "duration_minutes": "60", "min_memory_gb": "100"}
        application = normalize_application(body, account_id=self.b.pk, received_at=AT)
        prior = reservations.record_intake(application, body)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.worker(lambda: self.activate(plan)))
                for _ in range(100):
                    if MaintenanceActivation.objects.exists(): break
                    __import__('time').sleep(.01)
                self.assertFalse(pending.done())
                rejected = reservations.settle(prior, application.min_memory_gb)
                self.assertEqual(rejected['reason_code'], 'INSUFFICIENT_MEMORY')
                self.assertEqual(pending.result(timeout=5)['code'], 'MAINTENANCE_ACTIVE')
            self.evidence.append({'prior_second_gpu_failure': rejected, 'entry_periods': list(prior.intakeentry.periods.values())})
        finally: prior._lease.close()

    def test_second_gpu_earlier_confirmation_conflicts_with_target(self):
        original = self.reservation()
        plan = self.save(self.content([(original, self.other, 18, 20)])); self.opinion(plan)
        body = {"request_id": str(uuid4()), "device_id": self.other.pk, "start_mode": "scheduled",
            "start_at": self.t(19).isoformat(), "duration_minutes": "60", "min_memory_gb": "8"}
        application = normalize_application(body, account_id=self.b.pk, received_at=AT)
        prior = reservations.record_intake(application, body)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.worker(lambda: self.activate(plan)))
                for _ in range(100):
                    if MaintenanceActivation.objects.exists(): break
                    __import__('time').sleep(.01)
                self.assertFalse(pending.done())
                confirmed = reservations.settle(prior, application.min_memory_gb)
                self.assertEqual(confirmed['code'], 'RESERVATION_CONFIRMED')
                result = pending.result(timeout=5)
                self.assertEqual(result['code'], 'MAINTENANCE_CONFLICT')
                self.assertTrue(any(c['source']['device_id'] == self.other.pk for c in result['conflicts']))
            self.assert_original(original)
        finally: prior._lease.close()

    def test_reverse_cross_gpu_batches_register_whole_then_finish_without_deadlock(self):
        from threading import Barrier
        first = self.reservation()
        second = self.reservation(user=self.b, device=self.other)
        plan1 = self.save(self.content([(first, self.other, 18, 20)]))
        plan2 = self.save(self.content([(second, self.gpu, 18, 20)], device_id=self.other.pk))
        self.opinion(plan1); self.opinion(plan2, self.b)
        barrier = Barrier(2)
        def execute(plan):
            barrier.wait(5); return self.activate(plan)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.worker(lambda p=p: execute(p))) for p in (plan1, plan2)]
            results = [f.result(timeout=8) for f in futures]
        self.assertEqual([r['code'] for r in results], ['MAINTENANCE_CONFLICT', 'MAINTENANCE_CONFLICT'])
        entries = list(IntakeEntry.objects.order_by('pk'))
        self.assertEqual(len(entries), 2)
        for entry in entries:
            self.assertEqual(set(entry.periods.values_list('device_id', flat=True)), {self.gpu.pk, self.other.pk})
        self.assert_original(first); self.assert_original(second)
        self.evidence.append({'reverse_batch_sequences': [e.pk for e in entries], 'complete_lock_devices': [self.gpu.pk, self.other.pk]})

    def test_opinion_withdrawal_commits_first_and_prevents_parallel_activation(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)])); self.opinion(plan)
        entered, release = Event(), Event()
        create = MaintenanceDecisionHistory.objects.create
        def paused_history(**kwargs):
            result = create(**kwargs); entered.set(); self.assertTrue(release.wait(5)); return result
        with ThreadPoolExecutor(max_workers=2) as pool, patch('devices.maintenance.MaintenanceDecisionHistory.objects.create', side_effect=paused_history):
            decision = pool.submit(self.worker(lambda: self.opinion(plan, value='PENDING', revision=1)))
            self.assertTrue(entered.wait(5))
            activation = pool.submit(self.worker(lambda: self.activate(plan)))
            try:
                for _ in range(100):
                    if MaintenanceActivation.objects.exists(): break
                    __import__('time').sleep(.01)
                self.assertFalse(activation.done())
            finally: release.set()
            decision.result(timeout=5)
            self.assertEqual(activation.result(timeout=5)['code'], 'CONFIRMATIONS_REQUIRED')
        self.assert_original(original)
        self.evidence.append({'serialization': 'withdrawal committed before activation recheck'})

    def test_activation_commits_first_and_parallel_opinion_is_refused(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)])); self.opinion(plan)
        entered, release = Event(), Event()
        create = DeviceIssue.objects.create
        def paused_issue(**kwargs):
            result = create(**kwargs); entered.set(); self.assertTrue(release.wait(5)); return result
        def withdraw():
            try: self.opinion(plan, value='PENDING', revision=1)
            except m.CoordinationError as failure: return failure.code
        with ThreadPoolExecutor(max_workers=2) as pool, patch('devices.maintenance.DeviceIssue.objects.create', side_effect=paused_issue):
            activation = pool.submit(self.worker(lambda: self.activate(plan)))
            self.assertTrue(entered.wait(5))
            opinion = pool.submit(self.worker(withdraw))
            try:
                __import__('time').sleep(.1); self.assertFalse(opinion.done())
            finally: release.set()
            self.assertEqual(activation.result(timeout=5)['code'], 'MAINTENANCE_ACTIVE')
            self.assertEqual(opinion.result(timeout=5), 'PLAN_ALREADY_ACTIVE')
        self.assertEqual(MaintenanceDecisionHistory.objects.count(), 1)
        self.evidence.append({'serialization': 'activation committed before withdrawal'})

    def test_original_started_target_window_duration_memory_and_stale_source_guards(self):
        original = self.reservation()
        for mutation, expected in (
            ({'start_at': self.t(15)}, 'STALE_RESERVATION'),
            ({'version': 2}, 'STALE_RESERVATION'),
        ):
            plan = self.save(self.content([(original, self.gpu, 18, 20)])); self.opinion(plan)
            Reservation.objects.filter(pk=original.pk).update(**mutation)
            self.assertEqual(self.activate(plan)['code'], expected)
            Reservation.objects.filter(pk=original.pk).update(start_at=self.t(17), version=1)
        for start, end, code in ((15, 16, 'INVALID_CHANGE_WINDOW'), (18, 27, 'INVALID_CHANGE_DURATION'),
            (18, 18.001, 'INVALID_CHANGE_DURATION'), (200, 201, 'INVALID_CHANGE_WINDOW')):
            plan = self.save(self.content([(original, self.other, start, end)])); self.opinion(plan)
            self.assertEqual(self.activate(plan)['code'], code)
        plan = self.save(self.content([(original, self.other, 18, 20)])); self.opinion(plan)
        Device.objects.filter(pk=self.other.pk).update(memory_gb=None)
        self.assertEqual(self.activate(plan)['code'], 'INSUFFICIENT_MEMORY')
        self.assert_original(original)

    def test_actual_gpu_lock_wait_crosses_start_and_never_starts_maintenance(self):
        from django.db import connection
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)])); self.opinion(plan)
        clock = {'value': AT}
        with ThreadPoolExecutor(max_workers=1) as pool, patch('devices.maintenance.now', side_effect=lambda: clock['value']):
            with transaction.atomic():
                Device.objects.select_for_update(no_key=True).get(pk=self.gpu.pk)
                pending = pool.submit(self.worker(lambda: self.activate(plan)))
                blocked = []
                for _ in range(200):
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_stat_clear_snapshot()")
                        cursor.execute("SELECT pid,wait_event_type,wait_event FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND wait_event_type='Lock'")
                        blocked = cursor.fetchall()
                    if blocked: break
                    __import__('time').sleep(.01)
                if not blocked and pending.done():
                    self.fail(f'activation finished before GPU wait: {pending.result()}')
                self.assertTrue(blocked)
                self.assertFalse(pending.done())
                clock['value'] = self.t(16)
            result = pending.result(timeout=5)
        self.assertEqual(result['code'], 'MAINTENANCE_START_PASSED')
        self.assert_original(original)
        self.evidence.append({'blocked_postgres_backends': blocked, 'clock_after_wait': self.t(16)})

    def test_source_gpu_and_owner_move_retries_complete_lock_set_before_rejecting_stale_snapshot(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)])); self.opinion(plan)
        actual = reservations.lock_devices
        sets = []
        def lock(gpu_ids, **options):
            sets.append(sorted(gpu_ids))
            if len(sets) == 1:
                def move():
                    with transaction.atomic():
                        actual({self.gpu.pk, self.other.pk})
                        list(get_user_model().objects.filter(pk__in=[self.a.pk,self.b.pk]).order_by('pk').select_for_update(no_key=True))
                        Reservation.objects.filter(pk=original.pk).update(device_id=self.other.pk, user_id=self.b.pk, version=2)
                with ThreadPoolExecutor(max_workers=1) as pool: pool.submit(self.worker(move)).result(timeout=5)
            return actual(gpu_ids, **options)
        with patch('devices.maintenance.reservations.lock_devices', side_effect=lock): result = self.activate(plan)
        self.assertEqual(result['code'], 'STALE_RESERVATION')
        self.assertEqual(sets, [[self.gpu.pk], sorted([self.gpu.pk, self.other.pk])])
        original.refresh_from_db(); self.assertEqual((original.device_id, original.user_id, original.version), (self.other.pk, self.b.pk, 2))
        self.assertFalse(DeviceIssue.objects.exists())
        self.evidence.append({'complete_gpu_lock_retries': sets, 'new_owner': self.b.pk})

    def test_recovery_skips_later_work_blocked_by_maintenance_without_spending_worker_slots(self):
        from . import recovery
        from .models import ScheduledApplication
        plan = self.save(self.content())
        attempt = m.receive_activation(plan, {'request_id': str(uuid4()), 'expected_version': 1}, self.admin.pk, AT)
        body = {'request_id': str(uuid4()), 'device_id': self.gpu.pk, 'start_mode': 'scheduled',
            'start_at': self.t(16.5).isoformat(), 'duration_minutes': '60', 'min_memory_gb': '8'}
        application = normalize_application(body, account_id=self.b.pk, received_at=AT)
        later = reservations.record_intake(application, body)
        later._lease.close()  # This is now a real orphan for the existing recovery scanner.
        with patch('devices.recovery.now', return_value=AT):
            self.assertEqual(recovery.scan_recovery(), [])
            self.assertEqual(ScheduledApplication.objects.get(pk=later.pk).status, 'PROCESSING')
            self.assertEqual(m.settle_activation(attempt)['code'], 'MAINTENANCE_ACTIVE')
            self.assertEqual(recovery.scan_recovery(wait=True), [later.pk])
        recovered = ScheduledApplication.objects.get(pk=later.pk)
        self.assertEqual(recovered.result['reason_code'], 'MAINTENANCE')
        self.evidence.append({'recovery_before_predecessor_closed': [], 'recovered_after': recovered.result})

    def test_due_scanner_skips_busy_plan_and_finishes_other_plan_before_retry(self):
        first = self.save(self.content()); second = self.save(self.content(reason='second plan'))
        with ThreadPoolExecutor(max_workers=1) as pool, patch('devices.maintenance.now', return_value=self.t(16)):
            with transaction.atomic():
                MaintenancePlan.objects.select_for_update().get(pk=first)
                pending = pool.submit(self.worker(m.scan_due))
                pending.result(timeout=5)
                self.assertEqual(list(MaintenanceFeedback.objects.filter(kind='DUE').values_list('version__plan_id', flat=True)), [second])
            m.scan_due(); m.scan_due()
        self.assertEqual(set(MaintenanceFeedback.objects.filter(kind='DUE').values_list('version__plan_id', flat=True)), {first, second})
        self.assertEqual(MaintenanceFeedback.objects.filter(kind='DUE').count(), 2)
        self.assertFalse(DeviceIssue.objects.exists())
        self.evidence.append({'busy_plan_deferred': first, 'other_plan_finished_while_first_locked': second})

    def test_fresh_activation_uuid_after_active_has_complete_bound_receipt_and_replays(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)])); self.opinion(plan)
        first = self.activate(plan)
        request_id = str(uuid4())
        second = self.activate(plan, request_id=request_id)
        self.assertEqual(second['issue_id'], first['issue_id'])
        self.assertEqual(second['version'], 1)
        self.assertEqual(second['request_id'], request_id)
        receipt = MaintenanceActivation.objects.get(request_id=request_id)
        self.assertEqual(second['sequence'], receipt.entry_id)
        self.assertEqual(second['received_at'], receipt.received_at.isoformat())
        self.assertEqual(self.activate(plan, request_id=request_id), second)
        self.assertEqual(DeviceIssue.objects.count(), 1)
        original.refresh_from_db(); self.assertEqual(original.version, 2)

    def test_authenticated_member_malformed_decision_values_return_400_without_writes(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)]))
        client = Client(enforce_csrf_checks=True); client.force_login(self.a)
        headers = {'X-CSRFToken': client.get('/api/auth/csrf/').json()['csrf_token'], 'X-Application-Account': str(self.a.pk)}
        before = list(MaintenanceDecision.objects.values())
        for value in ([], {}, ['AGREE'], {'decision': 'AGREE'}, None, True, 1):
            response = client.post(f'/api/maintenance/confirmations/{plan}/decision/',
                {'expected_version': 1, 'decision_revision': 0, 'decision': value}, content_type='application/json', headers=headers)
            self.assertEqual(response.status_code, 400, response.content)
            self.assertEqual(response.json()['code'], 'INVALID_INPUT')
        self.assertEqual(list(MaintenanceDecision.objects.values()), before)
        self.assertFalse(MaintenanceDecisionHistory.objects.exists())

    def test_activation_processing_deadline_expires_before_future_start_and_replay_is_identical(self):
        original = self.reservation(); plan = self.save(self.content([(original, self.gpu, 18, 20)])); self.opinion(plan)
        payload = {'request_id': str(uuid4()), 'expected_version': 1}
        attempt = m.receive_activation(plan, payload, self.admin.pk, AT)
        before = {model.__name__: list(model.objects.order_by('pk').values()) for model in
            (Reservation, DeviceUse, ClaimHold, DeviceWait, DeviceIssue)}
        self.assertLess(attempt.deadline, self.t(16))
        with patch('devices.maintenance.now', return_value=attempt.deadline):
            m.scan_due(); attempt.refresh_from_db()
            self.assertEqual(attempt.result['code'], 'ACTIVATION_TIMEOUT')
            replay = m.activate(plan, payload, self.admin.pk, attempt.deadline)
            self.assertEqual(replay, attempt.result)
            m.scan_due(); attempt.refresh_from_db(); self.assertEqual(replay, attempt.result)
        self.assertEqual(before, {model.__name__: list(model.objects.order_by('pk').values()) for model in
            (Reservation, DeviceUse, ClaimHold, DeviceWait, DeviceIssue)})
        self.assertFalse(MaintenanceFeedback.objects.filter(kind='DUE').exists())
        self.evidence.append({'deadline': attempt.deadline, 'future_start': self.t(16), 'stored_replay': replay})

    def test_post_commit_read_failure_503_is_neutral_and_original_save_receipt_reconciles(self):
        original = self.reservation(); body = self.content([(original, self.gpu, 18, 20)])
        client = Client(enforce_csrf_checks=True); client.force_login(self.admin)
        headers = {'X-CSRFToken': client.get('/api/auth/csrf/').json()['csrf_token'],
            'X-Device-Session': client.get('/api/auth/me/').headers['X-Device-Session']}
        with patch('devices.maintenance_views.read_plan', side_effect=DatabaseError('read failed after commit')):
            failed = client.post('/api/maintenance/plans/', body, content_type='application/json', headers=headers)
        self.assertEqual(failed.status_code, 503)
        self.assertIn('尚未确认', failed.json()['message'])
        self.assertNotIn('原安排保持不变', failed.json()['message'])
        self.assertEqual(MaintenanceVersion.objects.count(), 1)
        retry = client.post('/api/maintenance/plans/', body, content_type='application/json', headers=headers)
        self.assertEqual(retry.status_code, 200, retry.content)
        self.assertEqual(MaintenanceVersion.objects.count(), 1)

    def test_owner_third_gpu_ready_and_processing_holds_block_batch_with_exact_intersection(self):
        third = Device.objects.create(server=self.gpu.server, gpu_identifier='C', memory_gb=24)
        original = self.reservation()
        for status in ('READY', 'PROCESSING'):
            with self.subTest(status=status):
                times = ({'visible_at': self.t(14), 'expires_at': AT+timedelta(minutes=1)} if status == 'READY' else
                    {'visible_at': self.t(14), 'expires_at': AT-timedelta(seconds=1),
                     'processing_started_at': AT-timedelta(seconds=2), 'processing_deadline_at': AT+timedelta(seconds=30)})
                hold = ClaimHold.objects.create(device=third, user=self.a, status=status,
                    start_at=self.t(15), end_at=self.t(16.5), **times)
                before = ClaimHold.objects.values().get(pk=hold.pk)
                plan = self.save(self.content([(original, self.other, 16, 18)])); self.opinion(plan)
                result = self.activate(plan)
                self.assertEqual(result['code'], 'MAINTENANCE_CONFLICT')
                self.assertIn({'code': 'HOLD_OVERLAP', 'reservation_id': original.pk,
                    'source': {'type': 'claimhold', 'id': hold.pk, 'device_id': third.pk},
                    'overlap': {'start_at': self.t(16).isoformat(), 'end_at': self.t(16.5).isoformat()}}, result['conflicts'])
                self.assert_original(original)
                self.assertEqual(ClaimHold.objects.values().get(pk=hold.pk), before)
                self.assertIsNone(MaintenancePlan.objects.get(pk=plan).issue_id)
                self.evidence.append({'hold_status': status, 'hold_before_and_after': before, 'blocked_activation': result})
                hold.delete()

    def test_confirmation_membership_and_contents_share_repeatable_read_during_removal(self):
        from . import maintenance_views
        original = self.reservation()
        first = self.save(self.content([(original, self.gpu, 18, 20)]))
        second = self.save(self.content([(original, self.gpu, 18, 20)], reason='second visible plan'))
        client=Client(); client.force_login(self.a)
        reached, release = Event(), Event()
        actual=maintenance_views.read_plan
        def paused(*args, **kwargs):
            reached.set(); self.assertTrue(release.wait(5)); return actual(*args, **kwargs)
        with ThreadPoolExecutor(max_workers=1) as pool, patch('devices.maintenance_views.read_plan', side_effect=paused):
            response=pool.submit(self.worker(lambda: client.get('/api/maintenance/confirmations/')))
            self.assertTrue(reached.wait(5))
            old=MaintenanceVersion.objects.get(plan_id=first, number=1).original_payload
            try: m.save_plan({**old, 'expected_version': 1, 'request_id': str(uuid4()), 'adjustments': []}, self.admin.pk, first)
            finally: release.set()
            reply=response.result(timeout=5)
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertEqual({p['id'] for p in reply.json()['plans']}, {first, second})
        self.assertTrue(all(p['current']['version'] == 1 for p in reply.json()['plans']))
        next_reply=client.get('/api/maintenance/confirmations/')
        self.assertEqual([p['id'] for p in next_reply.json()['plans']], [second])
        self.evidence.append({'old_consistent_snapshot': reply.json(), 'next_snapshot': next_reply.json()})

    def test_due_scan_excludes_completed_feedback_before_lock_and_expiry_feedback_is_once(self):
        overdue = self.save(self.content(start_at=self.t(14).isoformat(), end_at=self.t(16).isoformat()))
        future = self.save(self.content(device_id=self.other.pk))
        early=AT-timedelta(seconds=31)
        with patch('devices.maintenance.now', return_value=early):
            attempt=m.receive_activation(future, {'request_id': str(uuid4()), 'expected_version': 1}, self.admin.pk, early)
        m.scan_due()
        attempt.refresh_from_db(); expected=attempt.result
        self.assertEqual(expected['code'], 'ACTIVATION_TIMEOUT')
        self.assertEqual(MaintenanceFeedback.objects.filter(version__plan_id=future, kind='ACTIVATION').count(), 1)
        with patch('devices.maintenance.MaintenancePlan.objects.select_for_update', side_effect=AssertionError('historical DUE must not be locked')):
            self.assertEqual(m.scan_due(), 0)
        attempt.refresh_from_db(); self.assertEqual(attempt.result, expected)
        self.assertEqual(MaintenanceFeedback.objects.filter(version__plan_id=overdue, kind='DUE').count(), 1)
        self.assertEqual(MaintenanceFeedback.objects.filter(version__plan_id=future, kind='ACTIVATION').count(), 1)
        self.assertIn('ACTIVATION_TIMEOUT', json.dumps(m.plan_data(MaintenancePlan.objects.get(pk=future))))
        self.assertFalse(DeviceIssue.objects.exists())

    def test_bounded_actual_recovery_loop_persists_due_and_expired_activation_feedback(self):
        from .recovery import recovery_loop
        overdue=self.save(self.content(start_at=self.t(14).isoformat(), end_at=self.t(16).isoformat()))
        original=self.reservation()
        future=self.save(self.content([(original, self.gpu, 18, 20)]))
        early=AT-timedelta(seconds=31)
        with patch('devices.maintenance.now', return_value=early):
            attempt=m.receive_activation(future, {'request_id': str(uuid4()), 'expected_version': 1}, self.admin.pk, early)
        before={model.__name__: list(model.objects.values()) for model in (Reservation, DeviceUse, ClaimHold, DeviceWait, DeviceIssue)}
        stop=Event()
        from time import monotonic, sleep
        with ThreadPoolExecutor(max_workers=1) as pool:
            running=pool.submit(self.worker(lambda: recovery_loop(stop)))
            try:
                end=monotonic()+4
                while monotonic()<end:
                    attempt.refresh_from_db()
                    if (attempt.result and MaintenanceFeedback.objects.filter(version__plan_id=overdue, kind='DUE').exists()
                        and MaintenanceFeedback.objects.filter(version__plan_id=future, kind='ACTIVATION').exists()): break
                    sleep(.02)
                self.assertEqual(attempt.result['code'] if attempt.result else None, 'ACTIVATION_TIMEOUT')
                self.assertEqual(MaintenanceFeedback.objects.filter(version__plan_id=overdue, kind='DUE').count(), 1)
                self.assertEqual(MaintenanceFeedback.objects.filter(version__plan_id=future, kind='ACTIVATION').count(), 1)
            finally: stop.set()
            running.result(timeout=5)
        self.assertEqual(before, {model.__name__: list(model.objects.values()) for model in (Reservation, DeviceUse, ClaimHold, DeviceWait, DeviceIssue)})
        self.evidence.append({'actual_loop_stopped': stop.is_set(), 'expiry_receipt': attempt.result})

    def test_activation_period_originals_are_loaded_in_one_batch(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        records=[self.reservation() for _ in range(8)]
        plan=self.save(self.content([(r, self.other, 18, 20) for r in records]))
        version=MaintenanceVersion.objects.get(plan_id=plan)
        with CaptureQueriesContext(connection) as queries: periods=m.activation_periods(version)
        self.assertEqual(len(queries), 2)
        self.assertEqual(len(periods), 1+3*len(records))

    def test_activation_intake_global_and_fk_lock_waits_are_bounded_and_other_gpu_can_continue(self):
        from django.db import connection
        from django.test import override_settings
        from time import monotonic, sleep
        original=self.reservation(); plan=self.save(self.content([(original, self.gpu, 18, 20)])); self.opinion(plan)
        other_plan=self.save(self.content(device_id=self.other.pk))
        client=Client(enforce_csrf_checks=True); client.force_login(self.admin)
        headers={'X-CSRFToken': client.get('/api/auth/csrf/').json()['csrf_token'],
                 'X-Device-Session': client.get('/api/auth/me/').headers['X-Device-Session']}
        receipts=[]
        with override_settings(APPLICATION_RECOVERY_WINDOW=timedelta(seconds=1)), ThreadPoolExecutor(max_workers=2) as pool:
            for kind in ('global', 'fk'):
                with transaction.atomic():
                    if kind == 'global':
                        with connection.cursor() as cursor: cursor.execute('SELECT pg_advisory_xact_lock(211, 0)')
                    else: MaintenancePlan.objects.select_for_update().get(pk=plan)
                    payload={'request_id': str(uuid4()), 'expected_version': 1}
                    start=monotonic()
                    pending=pool.submit(self.worker(lambda: client.post(f'/api/maintenance/plans/{plan}/activate/', payload,
                        content_type='application/json', headers=headers)))
                    blocked=[]
                    while monotonic()-start<.8:
                        with connection.cursor() as cursor:
                            cursor.execute('SELECT pg_stat_clear_snapshot()')
                            cursor.execute("SELECT pid,wait_event_type,wait_event FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND wait_event_type='Lock'")
                            blocked=cursor.fetchall()
                        if blocked: break
                        sleep(.01)
                    self.assertTrue(blocked, kind)
                    result=pending.result(timeout=4)
                    self.assertEqual(result.status_code, 503, result.content)
                    self.assertEqual(result.json()['code'], 'COORDINATION_UNAVAILABLE')
                    self.assertLess(monotonic()-start, 4)
                    self.assertFalse(MaintenanceActivation.objects.filter(request_id=payload['request_id']).exists())
                    self.assertEqual(Reservation.objects.get(pk=original.pk).version, 1)
                    self.assertIsNone(MaintenancePlan.objects.get(pk=plan).issue_id)
                    receipts.append({'blocked_on': kind, 'blocked_backends': blocked, 'result': result.json()})
                    if kind == 'fk':
                        activated=pool.submit(self.worker(lambda: self.activate(other_plan))).result(timeout=4)
                        self.assertEqual(activated['code'], 'MAINTENANCE_ACTIVE')
        self.assertEqual(MaintenancePlan.objects.get(pk=other_plan).issue_id, DeviceIssue.objects.get().pk)
        self.evidence.extend(receipts)

    def test_terminal_replay_with_original_received_time_bypasses_gate_after_deadline_and_new_expired_is_rejected(self):
        from django.db import connection
        plan=self.save(self.content())
        payload={'request_id': str(uuid4()), 'expected_version': 1}
        first=m.activate(plan, payload, self.admin.pk, AT)
        attempt=MaintenanceActivation.objects.get(request_id=payload['request_id'])
        with ThreadPoolExecutor(max_workers=1) as pool, patch('devices.maintenance.now', return_value=AT+timedelta(minutes=1)):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_xact_lock(211,0)')
                replay=pool.submit(self.worker(lambda: m.activate(plan, payload, self.admin.pk, AT))).result(timeout=3)
                self.assertEqual(replay, first)
                with self.assertRaises(m.CoordinationError) as caught:
                    m.receive_activation(plan, {'request_id': str(uuid4()), 'expected_version': 1}, self.admin.pk, AT)
                self.assertEqual(caught.exception.code, 'ACTIVATION_TIMEOUT')
        self.assertEqual(MaintenanceActivation.objects.count(), 1)
        self.assertEqual(DeviceIssue.objects.count(), 1)
        self.assertEqual(MaintenanceActivation.objects.get(pk=attempt.pk).result, first)

    def test_ordinary_target_fifo_and_maintenance_source_period_visibility_are_distinct(self):
        from .models import ApplicationRecoveryFence, ScheduledApplication
        original=self.reservation()
        third=Device.objects.create(server=self.gpu.server, gpu_identifier='ordinary-target-C', memory_gb=24)
        applications=[]
        def receive(target):
            payload={'request_id':str(uuid4()),'version':original.version,'device_id':target.pk,
                'start_at':self.t(18).isoformat(),'duration_minutes':'120','min_memory_gb':'8'}
            normalized=normalize_application(payload,account_id=self.a.pk,received_at=AT,
                change_reservation_id=original.pk,original_minimum=reservations.reservation_minimum(original))
            application=reservations.record_intake(normalized,payload)
            applications.append(application)
            return application, IntakeEntry.objects.get(application=application)
        try:
            first,first_entry=receive(self.other)
            second,second_entry=receive(third)
            self.assertFalse(intake.has_predecessor(second_entry,AT), 'Different ordinary targets must not queue on shared source A')
            same,same_entry=receive(self.other)
            self.assertTrue(intake.has_predecessor(same_entry,AT), 'Ordinary target B still respects its own earlier overlap')
            plan=self.save(self.content())
            attempt=m.receive_activation(plan,{'request_id':str(uuid4()),'expected_version':1},self.admin.pk,AT)
            self.assertTrue(intake.has_predecessor(attempt.entry,AT), 'Maintenance A must see ordinary sources on A even when targets are B/C')
            for application in applications:
                ApplicationRecoveryFence.objects.create(application_id=application.pk,started_at=AT,
                    deadline=AT+timedelta(seconds=30),decided_at=AT,result={'code':'APPLICATION_PROCESSING_TIMEOUT','message':'处理超时'})
            self.assertFalse(intake.has_predecessor(same_entry,AT), 'A completed recovery fence removes the earlier ordinary predecessor')
            later,later_entry=receive(third)
            self.assertTrue(intake.has_predecessor(later_entry,AT), 'Ordinary target C must still see earlier maintenance through source A')
            self.assertFalse(intake.has_predecessor(later_entry,AT+timedelta(seconds=31)), 'Expired maintenance does not block the shared entry')
            for entry in (first_entry,second_entry,same_entry,later_entry):
                self.assertIn(self.gpu.pk, set(entry.periods.values_list('device_id',flat=True)))
            self.assertEqual(ScheduledApplication.objects.filter(pk__in=[a.pk for a in applications],status='PROCESSING').count(),4)
            self.assert_original(original)
            self.evidence.append({'ordinary_different_target_predecessor':False,'ordinary_same_target_predecessor':True,
                'maintenance_sees_original_gpu':True,'ordinary_sees_maintenance_through_source':True,
                'entries':[{'id':entry.pk,'periods':list(entry.periods.values())} for entry in
                    (first_entry,second_entry,same_entry,attempt.entry,later_entry)]})
        finally:
            for application in applications: application._lease.close()
