"""4.4 HTTP/CSRF, real PostgreSQL transactions and persisted audit evidence."""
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
from django.db import close_old_connections, transaction, connection, connections
from django.test import Client, TransactionTestCase, override_settings

from . import matching, notifications, starts, uses
from .models import (Device, DeviceIssue, DeviceUse, DeviceUseReleaseMatch, DeviceWait, GroupContact,
    Notification, PendingAdminReminder, ProxyRelease, ReleaseVerification, ReleaseVerificationRequest, Reservation, Server,
    ClaimAllocation, ClaimNotification, ClaimHold)

AT = datetime(2026, 12, 31, 8, tzinfo=UTC)
MIN = timedelta(minutes=1)
BASE = '/api/maintenance/release-verifications/'


@override_settings(APPLICATION_RECOVERY_AUTOSTART=False)
class ReleaseVerificationTests(TransactionTestCase):
    def setUp(self):
        admin, member = [Group.objects.create(name=role) for role in ('admin', 'member')]
        self.users = [get_user_model().objects.create_user(f'verify-{i}') for i in range(5)]
        self.admin = self.users[0]; self.admin.groups.add(admin)
        for user in self.users[1:]: user.groups.add(member)
        self.card = Device.objects.create(server=Server.objects.create(name='实验室'), gpu_identifier='GPU-A', memory_gb=24)
        self.at = AT
        for name in ('release_verification', 'maintenance_views', 'views', 'claims', 'matching', 'starts', 'uses', 'notifications', 'waiting', 'intake', 'reservations'):
            self.enterContext(patch(f'devices.{name}.now', side_effect=lambda: self.at))
        original_start_ingress = starts.lock_ingress
        self.enterContext(patch('devices.starts.lock_ingress', side_effect=lambda *args, **kwargs: original_start_ingress(
            *args, **{**kwargs, 'received_at': self.at})))
        self.sessions = {user.pk: self.login(user) for user in self.users}
        self.use = DeviceUse.objects.create(device=self.card, user=self.users[1], start_at=AT-60*MIN, end_at=AT)
        self.booking = Reservation.objects.create(device=self.card, user=self.users[2], start_at=AT, end_at=AT+60*MIN)
        self.journal = []; self.addCleanup(self.archive)

    def login(self, user):
        client = Client(enforce_csrf_checks=True); client.force_login(user)
        session = client.get('/api/auth/me/').headers.get('X-Device-Session', '')
        token = client.get('/api/auth/csrf/').json()['csrf_token']
        return client, {'X-Device-Session': session, 'X-Application-Account': str(user.pk), 'X-CSRFToken': token}

    def archive(self):
        if destination := os.environ.get('STORY44_EVIDENCE_DIR'):
            root=Path(destination); root.mkdir(parents=True, exist_ok=True)
            rows={model.__name__: list(model.objects.order_by('pk').values()) for model in (DeviceUse, ReleaseVerification,
                ProxyRelease, ReleaseVerificationRequest, DeviceUseReleaseMatch, Reservation, Notification, PendingAdminReminder,
                DeviceWait, ClaimAllocation, ClaimNotification)}
            (root/(self._testMethodName+'.json')).write_text(json.dumps({'observations': self.journal, 'committed': rows}, ensure_ascii=True, default=str, indent=2), encoding='utf-8')

    def http(self, user, path, body=None, status=200, headers=None):
        client, bound=self.sessions[user.pk]
        response=client.get(path, headers=headers or bound) if body is None else client.post(path, body, content_type='application/json', headers=headers or bound)
        self.assertEqual(response.status_code,status,response.content)
        data=response.json(); self.journal.append({'at': self.at,'user':user.pk,'path':path,'body':body,'status':status,'response':data});return data

    def payload(self, **extra):
        self.use.refresh_from_db()
        return {'request_id':str(uuid4()),'expected_version':self.use.verification_version,
            'expected_released_at':self.use.released_at.isoformat() if self.use.released_at else None,**extra}

    def action(self, operation, *, user=None, status=200, body=None, **extra):
        return self.http(user or self.admin, f'{BASE}{self.use.pk}/{operation}/', body or self.payload(**extra), status)

    def mark(self): return self.action('mark', reason='使用者线下反馈已结束')
    def verify(self, **extra): return self.action('verify',evidence='核对任务列表并现场确认GPU空闲',task_finished=True,gpu_free=True,**extra)

    def test_ac01_02_03_10_11_12_13_pending_keeps_slot_live_contact_and_blocks_all_starts(self):
        contact=GroupContact.objects.create(user=self.users[1],value='组内电话123',visible_to_group=True)
        self.mark(); data=self.http(self.admin,BASE)
        self.assertEqual(data['uses'][0]['contact']['value'],'组内电话123')
        self.assertEqual(data['uses'][0]['usage']['id'],self.use.pk)
        detail=starts.registration_data(self.booking,self.at)
        self.assertEqual(detail['start_at'],AT.isoformat());self.assertEqual(detail['end_at'],(AT+60*MIN).isoformat())
        self.assertFalse(detail['can_start']);self.assertIn('RELEASE_PENDING_VERIFICATION',[r['code'] for r in detail['start_blockers']])
        contact.visible_to_group=False;contact.save()
        self.assertIsNone(self.http(self.admin,BASE)['uses'][0]['contact']['value'])
        self.users[1].is_active=False;self.users[1].save()
        self.assertIsNone(self.http(self.admin,BASE)['uses'][0]['contact'])
        for user,kind in [(self.admin,'ADMIN_BLOCKED'),(self.users[2],'RESERVATION_BLOCKED')]:
            notice=Notification.objects.get(recipient=user,kind=kind)
            opened=self.http(user,f'/api/notifications/{notice.pk}/')
            self.assertEqual(opened['current_record']['id'],opened['record']['id'])
            self.assertEqual(opened['usage_id'],self.use.pk)
        self.assertEqual(DeviceUse.objects.count(),1)

    def test_ac05_06_08_16_17_18_21_three_actions_proxy_audit_notices_and_grace(self):
        self.mark();self.at=AT+12*MIN
        verified=self.verify(); self.assertEqual(ProxyRelease.objects.count(),0)
        self.assertFalse(verified['can_handoff'])
        released=self.action('proxy');audit=ProxyRelease.objects.get()
        self.assertEqual((audit.original_user_id,audit.actor_id,audit.evidence,audit.released_at),
            (self.users[1].pk,self.admin.pk,'核对任务列表并现场确认GPU空闲',self.at))
        self.assertTrue(released['can_handoff']);self.assertEqual(DeviceUseReleaseMatch.objects.count(),1)
        self.booking.refresh_from_db();self.assertEqual(self.booking.registration_deadline,AT+27*MIN)
        self.assertEqual(self.booking.end_at,AT+60*MIN)
        for user in (self.users[1],self.users[2]):
            notice=Notification.objects.get(recipient=user,kind='PROXY_RELEASE')
            opened=self.http(user,f'/api/notifications/{notice.pk}/')
            self.assertEqual(opened['current_record']['proxy_release']['id'],audit.pk)
            self.assertEqual(opened['record']['id'],audit.pk)
        self.assertEqual(ReleaseVerification.objects.get().completed_at,self.at)

    def test_ac07_19_20_owner_first_keeps_original_release_and_independent_verification(self):
        self.mark();self.at=AT+8*MIN
        self.http(self.users[1],f'/api/uses/{self.use.pk}/release/',{})
        self.at=AT+12*MIN;self.verify()
        self.use.refresh_from_db();self.booking.refresh_from_db()
        self.assertEqual(self.use.released_at,AT+8*MIN);self.assertEqual(self.use.release_verified_at,self.at)
        self.assertEqual(self.booking.registration_deadline,AT+27*MIN)
        self.assertEqual(ProxyRelease.objects.count(),0)
        self.assertEqual(ReleaseVerification.objects.get().release_event_id, DeviceUseReleaseMatch.objects.get().pk)
        self.action('proxy');self.assertEqual(ProxyRelease.objects.count(),0)
        self.assertEqual(DeviceUseReleaseMatch.objects.count(),1)

    def test_ac04_14_15_auth02_four_branches_three_rounds_preserve_use_and_release(self):
        self.mark();self.verify()
        for branch in ('member','unverified','revoked','switched'):
            for round_number in range(3):
                if branch=='unverified':
                    if not self.use.release_pending_verification:self.mark()
                    payload=self.payload();user=self.admin;status=409;headers=None
                elif branch=='member':payload=self.payload();user=self.users[2];status=403;headers=None
                elif branch=='revoked':
                    self.admin.groups.clear();payload=self.payload();user=self.admin;status=401;headers=None
                else:
                    payload=self.payload();user=self.admin;status=409
                    headers={**self.sessions[self.admin.pk][1],'X-Application-Account':str(self.users[2].pk)}
                before=list(DeviceUse.objects.values());events=list(DeviceUseReleaseMatch.objects.values())
                self.http(user,f'{BASE}{self.use.pk}/proxy/',payload,status,headers)
                self.assertEqual(list(DeviceUse.objects.values()),before);self.assertEqual(list(DeviceUseReleaseMatch.objects.values()),events)
                self.assertEqual(ProxyRelease.objects.count(),0)
                if branch=='revoked':
                    self.admin.groups.add(Group.objects.get(name='admin'));self.sessions[self.admin.pk]=self.login(self.admin)

    def test_original_uuid_retry_and_receipt_exact_result_and_changed_parameters_rejected(self):
        self.mark();self.verify();payload=self.payload()
        result=self.action('proxy',body=payload)
        self.at+=MIN
        self.assertEqual(self.action('proxy',body=payload),result)
        receipt=self.http(self.admin,f"/api/maintenance/release-verification-requests/{payload['request_id']}/")
        self.assertEqual(receipt['result'],result)
        other=get_user_model().objects.create_user('second-admin');other.groups.add(Group.objects.get(name='admin'));self.sessions[other.pk]=self.login(other)
        self.http(other,f"/api/maintenance/release-verification-requests/{payload['request_id']}/",status=404)
        self.action('proxy',body={**payload,'expected_version':99},status=409)
        self.assertEqual(ProxyRelease.objects.count(),1);self.assertEqual(Notification.objects.filter(kind='PROXY_RELEASE').count(),2)

    def test_owner_commits_after_snapshot_before_proxy_stale_preserves_latest(self):
        self.mark();self.verify();payload=self.payload();self.at+=MIN
        self.http(self.users[1],f'/api/uses/{self.use.pk}/release/',{})
        result=self.action('proxy',body=payload,status=409)
        self.assertEqual(result['code'],'STALE_VERIFICATION');self.assertEqual(ProxyRelease.objects.count(),0)
        self.assertEqual(DeviceUseReleaseMatch.objects.count(),1)

    def test_proxy_first_owner_retry_still_one_actual_release(self):
        self.mark();self.verify();self.action('proxy');self.at+=MIN
        self.http(self.users[1],f'/api/uses/{self.use.pk}/release/',{})
        self.assertEqual(DeviceUseReleaseMatch.objects.count(),1);self.assertEqual(ProxyRelease.objects.count(),1)
        self.use.refresh_from_db();self.assertEqual(self.use.released_at,AT)

    def test_ac09_expiry_pending_never_revives_on_late_qualified_result(self):
        self.mark();self.at=AT+60*MIN;starts.scan_starts();self.booking.refresh_from_db()
        self.assertEqual(self.booking.status,'UNABLE_TO_START')
        self.assertIn('因释放未确认而未能开始',[r['message'] for r in self.booking.start_reasons])
        self.verify();self.action('proxy');self.booking.refresh_from_db()
        self.assertEqual(self.booking.status,'UNABLE_TO_START')

    def test_negative_conclusions_retained_until_later_positive_and_clock_rollback_rejected(self):
        self.mark();self.at+=MIN
        self.action('verify',evidence='任务仍在运行',task_finished=False,gpu_free=True)
        self.action('proxy',status=409)
        self.at+=MIN;self.verify()
        self.assertEqual(ReleaseVerification.objects.count(),2)
        first=ReleaseVerification.objects.order_by('pk').first();self.assertFalse(first.task_finished)
        self.at-=MIN;self.action('proxy',status=503)
        self.assertEqual(ProxyRelease.objects.count(),0)

    def test_last_fault_barrier_controls_matching_new_real_hold_and_notification(self):
        self.booking.delete()
        wait=DeviceWait.objects.create(device=self.card,user=self.users[3],registered_at=AT-MIN,sequence=8,duration_minutes=30)
        issue=DeviceIssue.objects.create(device=self.card,kind='FAULT',start_at=AT-MIN)
        self.mark();self.verify();self.action('proxy')
        self.assertEqual(ClaimAllocation.objects.count(),0)
        self.at+=MIN
        from .faults import change_fault
        with patch('devices.faults.now',return_value=self.at):change_fault({'request_id':str(uuid4()),'repair_result':'修复并检查'},self.admin.pk,issue_id=issue.pk)
        allocation=ClaimAllocation.objects.get(active=True)
        self.assertEqual(allocation.wait_id,wait.pk);self.assertEqual(allocation.visible_at,self.at)
        self.assertEqual(ClaimNotification.objects.get().allocation_id,allocation.pk)

    def test_already_released_pending_notifies_and_missing_admin_fact_delivers_current_state(self):
        self.at+=8*MIN;uses.release_use(self.use.pk,account_id=self.users[1].pk)
        self.admin.groups.clear()
        # Legacy pending facts also survive absent administrators.
        self.use.refresh_from_db();self.use.release_pending_verification=True;self.use.save()
        notifications.scan_reminders();self.assertTrue(PendingAdminReminder.objects.exists())
        self.admin.groups.add(Group.objects.get(name='admin'));notifications.scan_reminders()
        self.assertTrue(Notification.objects.filter(recipient=self.admin,kind='ADMIN_BLOCKED').exists())
        self.assertEqual(Notification.objects.get(recipient=self.admin,kind='ADMIN_BLOCKED').usage_id,self.use.pk)

    def test_release_and_audit_and_notifications_rollback_together(self):
        self.mark();self.verify();payload=self.payload()
        with patch('devices.release_verification.Notification.objects.bulk_create',side_effect=RuntimeError('write failed')):
            with self.assertRaises(RuntimeError):self.action('proxy',body=payload)
        self.use.refresh_from_db();self.assertIsNone(self.use.released_at)
        self.assertEqual(ProxyRelease.objects.count(),0);self.assertEqual(DeviceUseReleaseMatch.objects.count(),0)
        self.assertFalse(ReleaseVerificationRequest.objects.filter(request_id=payload['request_id']).exists())
        self.action('proxy',body=payload)

    def test_pending_released_use_rejects_three_real_http_entrypoints_without_new_use(self):
        from . import claims
        self.use.released_at=AT;self.use.save();self.mark()
        self.assertEqual(ClaimHold.objects.filter(device=self.card).count(),0)
        result=self.http(self.users[2],f'/api/reservations/{self.booking.pk}/start/',{'request_id':str(uuid4()),'version':1},409)
        self.assertEqual(result['reason_code'],'HANDOFF_BLOCKED')
        self.assertEqual([item['code'] for item in result['blockers']],['RELEASE_PENDING_VERIFICATION'])
        self.assertEqual(DeviceUse.objects.filter(device=self.card).count(),1)
        for mode in ('immediate','claim'):
            self.card=Device.objects.create(server=self.card.server,gpu_identifier=mode,memory_gb=24)
            self.use=DeviceUse.objects.create(device=self.card,user=self.users[1],start_at=AT-60*MIN,end_at=AT,released_at=AT)
            self.mark()
            self.assertEqual(Reservation.objects.filter(device=self.card).count(),0)
            self.assertEqual(ClaimHold.objects.filter(device=self.card).count(),0)
            if mode=='immediate':
                result=self.http(self.users[4],'/api/applications/',{'request_id':str(uuid4()),'device_id':self.card.pk,
                    'duration_minutes':'30','start_mode':'now','min_memory_gb':'8'},409)
                self.assertEqual(result['reason_code'],'RELEASE_PENDING_VERIFICATION')
            else:
                wait=DeviceWait.objects.create(device=self.card,user=self.users[3],registered_at=AT-MIN,sequence=1,duration_minutes=30,status='READY')
                hold=ClaimHold.objects.create(device=self.card,user=self.users[3],start_at=AT,end_at=AT+40*MIN,visible_at=AT,expires_at=AT+10*MIN)
                allocation=ClaimAllocation.objects.create(wait=wait,hold=hold,visible_at=AT,expires_at=AT+10*MIN,window_seconds=600)
                ClaimNotification.objects.create(allocation=allocation,recipient=self.users[3],visible_at=AT)
                original=claims.lock_ingress
                with patch('devices.claims.lock_ingress',side_effect=lambda pk,**kw:original(pk,received_at=self.at)):
                    result=self.http(self.users[3],f'/api/claim-allocations/{allocation.pk}/claim/',{},409)
                self.assertEqual(result['outcome'],'HANDOFF_BLOCKED')
            self.assertEqual(DeviceUse.objects.filter(device=self.card).count(),1)

    def test_auth02_qualified_and_previous_release_three_independent_initial_states_each(self):
        for branch in ('qualified','previously_released'):
            for round_number in range(3):
                self.card=Device.objects.create(server=self.card.server,gpu_identifier=f'{branch}-{round_number}',memory_gb=24)
                self.use=DeviceUse.objects.create(device=self.card,user=self.users[1],start_at=AT-60*MIN,end_at=AT)
                self.booking=Reservation.objects.create(device=self.card,user=self.users[2],start_at=AT,end_at=AT+60*MIN)
                self.at=AT
                self.mark()
                if branch=='previously_released':
                    self.at=AT+8*MIN;self.http(self.users[1],f'/api/uses/{self.use.pk}/release/',{})
                self.at=AT+12*MIN;self.verify();result=self.action('proxy')
                self.assertEqual(result['code'],'PROXY_RELEASED' if branch=='qualified' else 'RELEASE_ALREADY_RECORDED')
                self.assertEqual(ProxyRelease.objects.filter(usage=self.use).count(),int(branch=='qualified'))
                self.assertEqual(DeviceUseReleaseMatch.objects.filter(usage=self.use).count(),1)
                self.use.refresh_from_db();self.assertEqual(self.use.released_at,AT+(12 if branch=='qualified' else 8)*MIN)
                self.journal.append({'auth02_branch':branch,'round':round_number+1,
                    'audit':list(ProxyRelease.objects.filter(usage=self.use).values()),
                    'release':list(DeviceUseReleaseMatch.objects.filter(usage=self.use).values()),
                    'notifications':list(Notification.objects.filter(usage=self.use).values())})

    def compete(self, first):
        import time
        self.mark();self.verify();payload=self.payload();self.at=AT+12*MIN
        locked=Event();finish=Event();second_started=Event();pids={};results={}
        def work(kind, leading):
            try:
                with connection.cursor() as cursor:cursor.execute('SELECT pg_backend_pid()');pids[kind]=cursor.fetchone()[0]
                if leading:
                    with transaction.atomic():
                        Device.objects.select_for_update(no_key=True).get(pk=self.card.pk)
                        locked.set();self.assertTrue(finish.wait(10))
                        results[kind]=self.http(self.admin if kind=='proxy' else self.users[1],
                            f'{BASE}{self.use.pk}/proxy/' if kind=='proxy' else f'/api/uses/{self.use.pk}/release/',
                            payload if kind=='proxy' else {})
                else:
                    second_started.set()
                    results[kind]=self.http(self.admin if kind=='proxy' else self.users[1],
                        f'{BASE}{self.use.pk}/proxy/' if kind=='proxy' else f'/api/uses/{self.use.pk}/release/',
                        payload if kind=='proxy' else {},409 if kind=='proxy' else 200)
            finally:connections.close_all()
        second='owner' if first=='proxy' else 'proxy'
        with ThreadPoolExecutor(max_workers=2) as pool:
            one=pool.submit(work,first,True);self.assertTrue(locked.wait(5))
            two=pool.submit(work,second,False);self.assertTrue(second_started.wait(5))
            waiting=False
            try:
                for _ in range(100):
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s",[pids[second]])
                        result=cursor.fetchone();waiting=bool(result and result[0]=='Lock')
                    if waiting:break
                    time.sleep(.01)
                self.assertTrue(waiting,'second connection must really wait on PostgreSQL GPU lock')
            finally:finish.set()
            one.result(15);two.result(15)
        self.journal.append({'connection_pids':pids,'first_commit':first,'second_waited_on_gpu':waiting,'results':results})
        self.assertEqual(DeviceUseReleaseMatch.objects.count(),1)
        self.assertEqual(ProxyRelease.objects.count(),int(first=='proxy'))
        self.assertEqual(Notification.objects.filter(kind='PROXY_RELEASE').count(),2 if first=='proxy' else 0)

    def test_pg_concurrency_proxy_confirms_first_owner_waits(self):self.compete('proxy')
    def test_pg_concurrency_owner_confirms_first_proxy_waits(self):self.compete('owner')

    def test_old_page_cannot_mark_historical_use_after_successor_started(self):
        self.use.released_at=AT;self.use.save();payload=self.payload(reason='旧页线下反馈')
        self.at=AT+MIN
        DeviceUse.objects.create(device=self.card,user=self.users[3],start_at=self.at,end_at=self.at+30*MIN)
        before=list(DeviceUse.objects.order_by('pk').values())
        result=self.action('mark',body=payload,status=409)
        self.assertEqual(result['code'],'STALE_VERIFICATION')
        self.assertEqual(list(DeviceUse.objects.order_by('pk').values()),before)
        self.assertEqual(ReleaseVerification.objects.count(),0)

    def test_mark_before_booking_start_attaches_later_blocked_member_before_proxy_notice(self):
        self.at=AT-5*MIN;marked=self.mark()
        self.assertEqual(marked['case']['verification']['reservation_ids'],[])
        future=Reservation.objects.create(device=self.card,user=self.users[4],start_at=AT+30*MIN,end_at=AT+90*MIN)
        self.at=AT+12*MIN;self.verify();released=self.action('proxy')
        self.assertEqual(released['case']['verification']['reservation_ids'],[self.booking.pk])
        self.assertNotIn(future.pk,released['case']['verification']['reservation_ids'])
        for user in (self.users[1],self.users[2]):
            notice=Notification.objects.get(recipient=user,kind='PROXY_RELEASE')
            opened=self.http(user,f'/api/notifications/{notice.pk}/')
            self.assertEqual(opened['current_record']['proxy_release']['id'],released['case']['proxy_release']['id'])
        self.assertEqual(Notification.objects.filter(kind='PROXY_RELEASE').count(),2)

    def test_receipt_replay_and_get_project_contacts_after_withdrawal_and_account_disable(self):
        contact=GroupContact.objects.create(user=self.users[1],value='仅组内公开123',visible_to_group=True)
        payload=self.payload(reason='线下反馈');result=self.action('mark',body=payload)
        self.assertEqual(result['case']['contact']['value'],'仅组内公开123')
        self.assertIsNone(ReleaseVerificationRequest.objects.get(request_id=payload['request_id']).result['case']['contact'])
        contact.visible_to_group=False;contact.save()
        retry=self.action('mark',body=payload)
        self.assertIsNone(retry['case']['contact']['value'])
        receipt=self.http(self.admin,f"/api/maintenance/release-verification-requests/{payload['request_id']}/")
        self.assertIsNone(receipt['result']['case']['contact']['value'])
        self.assertNotIn('仅组内公开123',json.dumps(receipt,ensure_ascii=False))
        self.users[1].is_active=False;self.users[1].save()
        self.assertIsNone(self.action('mark',body=payload)['case']['contact'])
        receipt=self.http(self.admin,f"/api/maintenance/release-verification-requests/{payload['request_id']}/")
        self.assertIsNone(receipt['result']['case']['contact'])
        self.assertEqual(receipt['result']['decided_at'],result['decided_at'])
        self.assertEqual(receipt['result']['case']['version'],result['case']['version'])

    def test_late_mark_keeps_unreleased_interval_and_original_booking(self):
        self.at=AT+20*MIN;self.mark();starts.scan_starts();self.booking.refresh_from_db()
        self.assertEqual(self.booking.status,'CONFIRMED')
        self.assertTrue(starts.registration_window(self.booking,self.at).preserved)
        self.at+=MIN;self.verify();self.action('proxy');self.booking.refresh_from_db()
        self.assertEqual(self.booking.registration_deadline,self.at+15*MIN)
        self.assertEqual(self.booking.end_at,AT+60*MIN)

    def test_legacy_pending_adoption_released_and_unreleased_then_complete(self):
        for released in (False,True):
            self.card=Device.objects.create(server=self.card.server,gpu_identifier=f'legacy-{released}',memory_gb=24)
            self.booking=Reservation.objects.create(device=self.card,user=self.users[2],start_at=AT,end_at=AT+60*MIN)
            self.use=DeviceUse.objects.create(device=self.card,user=self.users[1],start_at=AT-30*MIN,
                end_at=AT,released_at=AT if released else None,release_pending_verification=True)
            self.at=AT+20*MIN
            before=starts.registration_window(self.booking,self.at)
            self.assertTrue(before.preserved)
            self.action('verify',status=409,evidence='不能隐式接续',task_finished=True,gpu_free=True)
            self.action('mark',user=self.users[2],status=403,reason='越权接续')
            payload=self.payload(reason='正式接续旧状态')
            result=self.action('mark',body=payload)
            self.assertEqual(self.action('mark',body=payload),result)
            row=ReleaseVerification.objects.get(usage=self.use)
            self.assertEqual(row.origin,'LEGACY_ADOPTED');self.assertEqual(row.marked_at,self.at)
            self.assertEqual(row.marked_by_id,self.admin.pk)
            self.assertEqual(row.obstruction_from_at,AT if released else AT-30*MIN)
            self.assertFalse(DeviceUseReleaseMatch.objects.filter(usage=self.use).exists())
            self.assertEqual(starts.registration_window(self.booking,self.at),before)
            self.verify();self.action('proxy');self.use.refresh_from_db()
            self.assertEqual(self.use.released_at,AT if released else self.at)
            self.assertEqual(ProxyRelease.objects.filter(usage=self.use).count(),int(not released))
            self.booking.refresh_from_db()
            self.assertEqual(self.booking.status,'CONFIRMED')
            self.assertEqual(self.booking.registration_deadline,self.at+15*MIN)
            self.assertEqual(self.booking.end_at,AT+60*MIN)
            self.assertEqual(starts.registration_window(self.booking,self.at).blockers,[])
            # Do not leave overlapping unreleased fixtures between the two cases.
            self.at=AT

    def test_same_microsecond_successor_id_prevents_old_mark(self):
        self.use.released_at=self.use.start_at;self.use.save()
        DeviceUse.objects.create(device=self.card,user=self.users[3],start_at=self.use.start_at,end_at=AT+30*MIN)
        result=self.action('mark',status=409,reason='旧页')
        self.assertEqual(result['code'],'STALE_VERIFICATION')
        self.assertEqual(ReleaseVerification.objects.count(),0)

    def test_owner_release_then_verification_http_publishes_real_allocation_without_scan(self):
        self.booking.delete()
        wait=DeviceWait.objects.create(device=self.card,user=self.users[3],registered_at=AT-MIN,sequence=1,duration_minutes=30)
        self.mark();self.at=AT+8*MIN
        self.http(self.users[1],f'/api/uses/{self.use.pk}/release/',{})
        self.assertEqual(ClaimAllocation.objects.count(),0)
        self.at=AT+12*MIN;self.verify()
        allocation=ClaimAllocation.objects.get(active=True)
        self.assertEqual(allocation.wait_id,wait.pk);self.assertEqual(allocation.visible_at,self.at)
        self.assertEqual(ClaimHold.objects.get().pk,allocation.hold_id)
        self.assertEqual(ClaimNotification.objects.get().allocation_id,allocation.pk)
        self.assertEqual(DeviceUseReleaseMatch.objects.count(),1)
        self.assertEqual(ProxyRelease.objects.count(),0)

    def test_pre_origin_receipt_replay_projects_only_additive_metadata(self):
        payload=self.payload(reason='旧版正式标记');result=self.action('mark',body=payload)
        receipt=ReleaseVerificationRequest.objects.get(request_id=payload['request_id'])
        for record in [*receipt.result['case']['history'],receipt.result['case']['verification']]:
            record.pop('origin');record.pop('obstruction_from_at')
        receipt.save(update_fields=['result'])
        self.assertEqual(self.action('mark',body=payload),result)
        self.assertEqual(self.http(self.admin,f"/api/maintenance/release-verification-requests/{payload['request_id']}/")['result'],result)
        receipt.refresh_from_db();self.assertNotIn('origin',receipt.result['case']['verification'])

    def test_pg_two_legacy_adoptions_serialize_and_only_one_creates_history(self):
        import time
        self.use.release_pending_verification=True;self.use.save()
        payloads=[self.payload(reason='接续A'),self.payload(reason='接续B')]
        locked=Event();finish=Event();started=Event();pids={};results={}
        def work(index):
            try:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_backend_pid()');pids[index]=cursor.fetchone()[0]
                if index==0:
                    with transaction.atomic():
                        Device.objects.select_for_update(no_key=True).get(pk=self.card.pk)
                        locked.set();self.assertTrue(finish.wait(10))
                        results[index]=self.action('mark',body=payloads[index])
                else:
                    started.set();results[index]=self.action('mark',body=payloads[index],status=409)
            finally:connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            one=pool.submit(work,0);self.assertTrue(locked.wait(5))
            two=pool.submit(work,1);self.assertTrue(started.wait(5))
            waited=False
            try:
                for _ in range(100):
                    with connection.cursor() as cursor:
                        cursor.execute('SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s',[pids[1]])
                        row=cursor.fetchone();waited=bool(row and row[0]=='Lock')
                    if waited:break
                    time.sleep(.01)
                self.assertTrue(waited)
            finally:finish.set()
            one.result(15);two.result(15)
        self.assertEqual(ReleaseVerification.objects.count(),1)
        self.assertEqual(results[1]['code'],'STALE_VERIFICATION')
        self.assertEqual(DeviceUseReleaseMatch.objects.count(),0)
        self.journal.append({'connection_pids':pids,'second_waited_on_gpu':waited,'results':results})

    def test_same_timestamp_new_pending_episode_is_not_closed_by_prior_positive(self):
        self.http(self.users[1],f'/api/uses/{self.use.pk}/release/',{})
        self.mark();self.verify();self.mark()
        self.use.refresh_from_db();self.assertTrue(self.use.release_pending_verification)
        window=starts.registration_window(self.booking,self.at)
        self.assertIn('RELEASE_PENDING_VERIFICATION',[item['code'] for item in window.blockers])
        starts.scan_starts();self.booking.refresh_from_db()
        self.assertEqual(self.booking.status,'CONFIRMED')
        result=self.http(self.users[2],f'/api/reservations/{self.booking.pk}/start/',
            {'request_id':str(uuid4()),'version':self.booking.version},409)
        self.assertEqual(result['reason_code'],'HANDOFF_BLOCKED')
        self.assertEqual(DeviceUse.objects.count(),1)

    def test_list_includes_latest_personally_released_without_history_and_keeps_history(self):
        self.mark();self.verify();self.action('proxy')
        self.at+=MIN
        newer=DeviceUse.objects.create(device=self.card,user=self.users[3],start_at=self.at,
            end_at=self.at+30*MIN,released_at=self.at)
        data=self.http(self.admin,BASE)
        self.assertEqual({row['usage']['id'] for row in data['uses']},{self.use.pk,newer.pk})
        latest=next(row for row in data['uses'] if row['usage']['id']==newer.pk)
        self.assertEqual(latest['version'],0);self.assertEqual(latest['history'],[])
        self.assertEqual(latest['usage']['released_at'],self.at.isoformat())
        self.action('mark',status=409,reason='历史旧页不能阻塞后继')

    def test_expired_unblocked_booking_is_not_linked_by_late_mark_or_notified(self):
        self.at=AT-MIN
        self.http(self.users[1],f'/api/uses/{self.use.pk}/release/',{})
        self.at=AT+20*MIN
        marked=self.mark();self.booking.refresh_from_db()
        self.assertEqual(self.booking.status,'EXPIRED')
        self.assertEqual(marked['case']['verification']['reservation_ids'],[])
        self.verify();self.action('proxy')
        self.assertEqual(ReleaseVerification.objects.get().reservation_ids,[])
        self.assertFalse(Notification.objects.filter(recipient=self.users[2],kind='PROXY_RELEASE').exists())
        self.assertEqual(ProxyRelease.objects.count(),0)
        self.assertEqual(self.booking.status,'EXPIRED')

    def test_invalid_release_snapshot_rejected_before_any_receipt_or_business_write(self):
        invalid=[0,1.2,True,[],{},'bad-time','2026-12-31T08:00:00','2026-12-31',
            '2026-12-31T08:00:00+00:00\x00','2026-99-31T08:00:00Z',
            '2026-12-31'+chr(0xd800)+'08:00:00+00:00']
        before={m.__name__:list(m.objects.values()) for m in (DeviceUse,Reservation,ReleaseVerification,
            ReleaseVerificationRequest,ProxyRelease,DeviceUseReleaseMatch,Notification)}
        for operation in ('mark','verify','proxy'):
            for snapshot in invalid:
                body=self.payload(expected_released_at=snapshot,**({'reason':'反馈'} if operation=='mark' else
                    {'evidence':'核实','task_finished':True,'gpu_free':True} if operation=='verify' else {}))
                result=self.action(operation,body=body,status=400)
                self.assertEqual(result['code'],'INVALID_INPUT')
                self.assertEqual({m.__name__:list(m.objects.values()) for m in (DeviceUse,Reservation,ReleaseVerification,
                    ReleaseVerificationRequest,ProxyRelease,DeviceUseReleaseMatch,Notification)},before)
        self.mark();self.verify();self.action('proxy')
        self.assertEqual(ProxyRelease.objects.count(),1)

    def wait_clock_probe(self,negative):
        from .models import WaitRequest
        self.at=AT+10*MIN;self.mark()
        if negative:
            self.at=AT+20*MIN
            self.action('verify',evidence='任务仍在运行',task_finished=False,gpu_free=False)
        latest=self.at;self.at=latest-MIN
        self.assertIsNone(DeviceUse.objects.get(pk=self.use.pk).released_at)
        self.assertIsNone(DeviceUse.objects.get(pk=self.use.pk).release_verified_at)
        self.assertEqual(DeviceWait.objects.count(),0)
        self.assertEqual(DeviceUseReleaseMatch.objects.count(),0)
        body={'request_id':str(uuid4()),'device_id':self.card.pk,'duration_minutes':'30'}
        result=self.http(self.users[3],'/api/waits/',body,503)
        self.assertEqual(result['code'],'WAIT_CLOCK_UNCERTAIN')
        self.assertEqual(DeviceWait.objects.count(),0)
        self.assertFalse(WaitRequest.objects.filter(request_id=body['request_id']).exists())
        self.at=latest
        accepted=self.http(self.users[3],'/api/waits/',body,201)
        self.assertEqual(accepted['code'],'WAIT_JOINED')
        self.assertEqual(DeviceWait.objects.get().registered_at,latest)
        self.assertEqual(DeviceWait.objects.get().sequence,1)
        self.assertEqual(WaitRequest.objects.filter(request_id=body['request_id']).count(),1)
        self.assertEqual(ClaimAllocation.objects.count(),0)

    def test_wait_admission_latest_mark_clock_lower_bound_same_uuid_recovers(self):self.wait_clock_probe(False)
    def test_wait_admission_latest_negative_clock_lower_bound_same_uuid_recovers(self):self.wait_clock_probe(True)
