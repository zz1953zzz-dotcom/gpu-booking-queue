"""4.4 real Chromium + production Vue + session/CSRF + isolated PostgreSQL."""
import json
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from playwright.sync_api import expect
from browser_application import ADMIN, DUAL, MEMBER, QUERY_TIME, BrowserApplicationHarness, run_browser_tests
from devices.models import (DeviceUse, DeviceUseReleaseMatch, Notification, ProxyRelease, ReleaseVerification,
    ReleaseVerificationRequest, Reservation, GroupContact)

BASE='**/api/maintenance/release-verifications/'


class BrowserReleaseVerificationTests(BrowserApplicationHarness):
    port=43144
    def setUp(self):
        super().setUp();self.at=QUERY_TIME+timedelta(hours=3)
        for module in ('release_verification','maintenance_views','views','claims','matching','waiting','uses','starts','notifications','intake','reservations'):
            self.enterContext(patch(f'devices.{module}.now',side_effect=lambda:self.at))
        self.clock.return_value=self.at
        self.use=self.database(DeviceUse.objects.create,device=self.card,user_id=self.accounts[MEMBER],start_at=self.at-timedelta(hours=1),end_at=self.at)
        self.booking=self.database(Reservation.objects.create,device=self.card,user_id=self.accounts[DUAL],start_at=self.at,end_at=self.at+timedelta(hours=1))
        self.expected_usages=self.expected_reservations=1
        self.observations=[];self.addCleanup(self.evidence)

    def evidence(self):
        if destination:=os.environ.get('STORY44_EVIDENCE_DIR'):
            root=Path(destination);root.mkdir(parents=True,exist_ok=True)
            rows={model.__name__:self.database(lambda m=model:list(m.objects.order_by('pk').values())) for model in
                (DeviceUse,Reservation,ReleaseVerification,ProxyRelease,ReleaseVerificationRequest,DeviceUseReleaseMatch,Notification)}
            (root/(self._testMethodName+'.json')).write_text(json.dumps({'chromium':self.page.context.browser.version,'observations':self.observations,'committed':rows},ensure_ascii=False,default=str,indent=2),encoding='utf-8')
            self.page.screenshot(path=str(root/(self._testMethodName+'.png')),full_page=True)

    def panel(self):return self.page.get_by_role('region',name='释放核实与代登记',exact=True)
    def row(self):return self.panel().locator(f'[data-release-use="{self.use.pk}"]')
    def click(self,operation,label,status=200):
        with self.page.expect_response(f'**/release-verifications/{self.use.pk}/{operation}/') as response:
            self.row().get_by_role('button',name=label,exact=True).click()
        self.assertEqual(response.value.status,status,response.value.text());self.observations.append(response.value.json())
        return response.value.json()
    def mark(self):
        self.row().get_by_label(f'线下反馈依据 #{self.use.pk}',exact=True).fill('本人线下反馈已用完')
        return self.click('mark','标记释放待核实')
    def fill_verification(self):
        self.row().get_by_label(f'核实依据 #{self.use.pk}',exact=True).fill('现场查看任务结束且GPU无进程')
        self.row().get_by_label(f'任务是否结束 #{self.use.pk}',exact=True).select_option('yes')
        self.row().get_by_label(f'GPU是否腾出 #{self.use.pk}',exact=True).select_option('yes')
    def verify(self):self.fill_verification();return self.click('verify','保存核实依据与结论')
    def change(self,user):
        self.switch_account(user);self.page.reload();expect(self.page.get_by_role('heading',name='当前账号',exact=True)).to_be_visible()

    def test_three_independent_actions_and_both_recipients_open_real_proxy_record(self):
        self.login(ADMIN);self.mark();self.at+=timedelta(minutes=12);self.verify()
        self.assertEqual(self.database(ProxyRelease.objects.count),0)
        expect(self.row().get_by_role('button',name='单独代登记释放',exact=True)).to_be_visible()
        reply=self.click('proxy','单独代登记释放');audit=reply['case']['proxy_release']
        expect(self.panel()).to_contain_text(f"代登记 #{audit['id']}")
        for account in (MEMBER,DUAL):
            self.change(account)
            inbox=self.page.get_by_role('region',name='站内提醒',exact=True)
            inbox.get_by_role('button',name='查看代登记记录',exact=True).click()
            expect(inbox.locator('.notification-detail')).to_contain_text(f"代登记 #{audit['id']}")
            expect(inbox.locator('.notification-detail')).to_contain_text('现场查看任务结束且GPU无进程')
        booking=self.database(Reservation.objects.get,pk=self.booking.pk)
        self.assertEqual(booking.registration_deadline,self.at+timedelta(minutes=15))
        self.assertEqual(booking.end_at,QUERY_TIME+timedelta(hours=4))

    def test_lost_committed_proxy_response_reload_and_original_uuid_retry(self):
        self.login(ADMIN);self.mark();self.verify();requests=[]
        def lose(route):
            requests.append(route.request.post_data_json);response=route.fetch();self.observations.append({'actual_commit':response.json()})
            route.fulfill(status=200,json={'code':'PROXY_RELEASED','message':'损坏的成功回执'})
        self.page.route(f'**/release-verifications/{self.use.pk}/proxy/',lose,times=1)
        self.click('proxy','单独代登记释放')
        expect(self.panel().get_by_role('alert')).to_contain_text('结果尚未确认')
        self.page.reload()
        expect(self.panel().get_by_text(f"待核对的原请求 {requests[0]['request_id']}",exact=True)).to_be_visible()
        with self.page.expect_response(f'**/release-verifications/{self.use.pk}/proxy/') as retry:
            self.panel().get_by_role('button',name='按原编号重试并核对核实请求',exact=True).click()
        self.assertEqual(retry.value.status,200);self.assertEqual(retry.value.request.post_data_json,requests[0])
        expect(self.panel().get_by_role('status')).to_contain_text('已代登记释放')
        self.assertEqual(self.database(ProxyRelease.objects.count),1);self.assertEqual(self.database(DeviceUseReleaseMatch.objects.count),1)
        self.assertEqual(self.database(lambda:Notification.objects.filter(kind='PROXY_RELEASE').count()),2)

    def test_malformed_known_error_and_bad_list_do_not_clear_original_request(self):
        self.login(ADMIN);self.mark();self.fill_verification();posts=[]
        def corrupt(route):
            posts.append(route.request.post_data_json);response=route.fetch();body=response.json();self.observations.append({'actual_commit':body})
            body.update(code='STALE_VERIFICATION',request_id='00000000-0000-0000-0000-000000000000')
            route.fulfill(status=409,json=body)
        self.page.route(f'**/release-verifications/{self.use.pk}/verify/',corrupt,times=1)
        self.click('verify','保存核实依据与结论',409)
        expect(self.panel().get_by_role('alert')).to_contain_text('结果尚未确认')
        self.page.route(BASE,lambda route:route.fulfill(status=200,json={'uses':[None]}),times=1)
        self.panel().get_by_role('button',name='刷新核实记录（保留输入）',exact=True).click()
        expect(self.panel().get_by_role('alert')).to_contain_text('结果尚未核对')
        self.assertEqual(self.page.evaluate("id => JSON.parse(localStorage.getItem(`gpu:release-write:"+str(self.accounts[ADMIN])+":${id}`)).data.request_id",posts[0]['request_id']),posts[0]['request_id'])
        self.panel().get_by_role('button',name='按原编号重试并核对核实请求',exact=True).click()
        expect(self.panel().get_by_role('status')).to_contain_text('已保存核实依据与结论')

    def test_same_account_stale_snapshot_refresh_preserves_evidence_input(self):
        self.login(ADMIN);self.mark();self.fill_verification()
        self.database(lambda:DeviceUse.objects.filter(pk=self.use.pk).update(released_at=self.at))
        self.click('verify','保存核实依据与结论',409)
        expect(self.panel().get_by_role('alert')).to_contain_text('输入已保留')
        expect(self.row().get_by_label(f'核实依据 #{self.use.pk}',exact=True)).to_have_value('现场查看任务结束且GPU无进程')
        reply=self.click('verify','保存核实依据与结论')
        self.assertEqual(reply['case']['usage']['released_at'],self.at.isoformat())
        self.assertEqual(self.database(ProxyRelease.objects.count),0)

    def test_original_admin_notification_opens_actual_processing_entry_and_live_contact_withdrawal(self):
        contact=self.database(GroupContact.objects.create,user_id=self.accounts[MEMBER],value='公开电话123',visible_to_group=True)
        self.login(ADMIN);self.mark()
        inbox=self.page.get_by_role('region',name='站内提醒',exact=True)
        inbox.get_by_role('button',name='刷新提醒',exact=True).click()
        inbox.get_by_role('button',name='查看交接核对',exact=True).click()
        expect(inbox.locator('.notification-detail')).to_contain_text('公开电话123')
        inbox.get_by_role('button',name='打开释放核实与代登记',exact=True).click()
        expect(self.row()).to_be_focused()
        self.database(lambda:GroupContact.objects.filter(pk=contact.pk).update(visible_to_group=False))
        self.panel().get_by_role('button',name='刷新核实记录（保留输入）',exact=True).click()
        expect(self.row()).not_to_contain_text('公开电话123');expect(self.row()).to_contain_text('待确认')

    def test_active_account_switch_isolates_draft_and_unknown_request(self):
        self.login(ADMIN);self.mark();self.fill_verification()
        def lose(route):response=route.fetch();self.observations.append(response.json());route.fulfill(status=200,json={})
        self.page.route(f'**/release-verifications/{self.use.pk}/verify/',lose,times=1)
        self.click('verify','保存核实依据与结论');expect(self.panel().get_by_role('alert')).to_contain_text('尚未确认')
        old=self.page.locator('text=待核对的原请求').inner_text()
        self.change(MEMBER);expect(self.panel()).to_have_count(0)
        expect(self.page.get_by_text(old,exact=True)).to_have_count(0)
        self.change(DUAL);expect(self.panel().get_by_text(old,exact=True)).to_have_count(0)
        expect(self.row().get_by_label(f'线下反馈依据 #{self.use.pk}',exact=True)).to_have_value('')
        self.change(ADMIN);expect(self.panel().get_by_text(old,exact=True)).to_be_visible()

    def test_csrf_rejection_hides_drafts_then_rechecks_same_account(self):
        self.login(ADMIN);self.mark();self.fill_verification()
        self.page.route(f'**/release-verifications/{self.use.pk}/verify/',lambda route:route.fulfill(status=403,json={'code':'CSRF_FAILED','message':'请重新校验'}),times=1)
        self.click('verify','保存核实依据与结论',403)
        expect(self.panel().get_by_role('button',name='按原编号重试并核对核实请求',exact=True)).to_be_visible()
        # A successful identity recheck cannot restore the rejected private draft.
        expect(self.row().get_by_label(f'核实依据 #{self.use.pk}',exact=True)).to_have_value('')
        self.panel().get_by_role('button',name='按原编号重试并核对核实请求',exact=True).click()
        expect(self.panel().get_by_role('status')).to_contain_text('已保存核实依据与结论')

    def stale_live_switch(self,account,status,code):
        self.login(ADMIN);self.mark();self.fill_verification()
        # Switch the HTTP cookie jar while the old rendered page and draft remain mounted.
        self.switch_account(account)
        reply=self.click('verify','保存核实依据与结论',status)
        self.assertEqual(reply['code'],code)
        expect(self.page.get_by_text('账号',exact=True)).to_be_visible()
        if account==MEMBER:
            expect(self.panel()).to_have_count(0)
        else:
            expect(self.panel()).to_be_visible()
            expect(self.panel().get_by_text('待核对的原请求',exact=False)).to_have_count(0)
            expect(self.row().get_by_label(f'核实依据 #{self.use.pk}',exact=True)).to_have_value('')
        self.assertEqual(self.database(lambda:ReleaseVerification.objects.filter(completed_at__isnull=False).count()),0)
        self.assertEqual(self.database(ProxyRelease.objects.count),0)
        keys=self.page.evaluate('Object.keys(localStorage)')
        self.assertTrue(any(key.startswith(f"gpu:release-write:{self.accounts[ADMIN]}:") for key in keys))
        self.assertFalse(any(key.startswith(f"gpu:release-write:{self.accounts[account]}:") for key in keys))

    def test_real_old_page_switch_to_member_rejects_hides_original_draft(self):
        self.stale_live_switch(MEMBER,403,'FORBIDDEN')

    def test_real_old_page_switch_to_other_admin_rejects_and_isolates_original_draft(self):
        self.stale_live_switch(DUAL,409,'SESSION_CHANGED')

    def corrupt_success(self,operation,label,mutate):
        requests=[]
        def corrupt(route):
            requests.append(route.request.post_data_json)
            response=route.fetch();body=response.json();self.observations.append({'actual_commit':body})
            mutate(body);route.fulfill(status=200,json=body)
        self.page.route(f'**/release-verifications/{self.use.pk}/{operation}/',corrupt,times=1)
        self.click(operation,label)
        expect(self.panel().get_by_role('alert')).to_contain_text('结果尚未确认')
        original=requests[0]['request_id']
        expect(self.panel().get_by_text(f'待核对的原请求 {original}',exact=True)).to_be_visible()
        with self.page.expect_response(f'**/release-verifications/{self.use.pk}/{operation}/') as retry:
            self.panel().get_by_role('button',name='按原编号重试并核对核实请求',exact=True).click()
        self.assertEqual(retry.value.request.post_data_json,requests[0])
        expect(self.panel().get_by_text(f'待核对的原请求 {original}',exact=True)).to_have_count(0)

    def test_contradictory_mark_release_preserves_uuid(self):
        self.login(ADMIN)
        self.row().get_by_label(f'线下反馈依据 #{self.use.pk}',exact=True).fill('实际线下反馈')
        self.corrupt_success('mark','标记释放待核实',lambda body:body['case']['usage'].update(released_at=body['decided_at']))

    def test_contradictory_pending_success_preserves_uuid(self):
        self.login(ADMIN);self.mark();self.fill_verification()
        self.corrupt_success('verify','保存核实依据与结论',lambda body:body['case']['usage'].update(release_pending_verification=True))

    def test_proxy_without_latest_qualified_verification_preserves_uuid(self):
        self.login(ADMIN);self.mark();self.verify()
        def corrupt(body):
            latest={**body['case']['verification'],'id':body['case']['verification']['id']+1000,
                'version':body['case']['verification']['version']+1,'gpu_free':False,'qualified':False}
            body['case']['history'].append(latest);body['case']['verification']=latest
        self.corrupt_success('proxy','单独代登记释放',corrupt)

    def test_legacy_adoption_ui_labels_real_actor_time_and_both_conclusions(self):
        self.database(lambda:DeviceUse.objects.filter(pk=self.use.pk).update(release_pending_verification=True))
        self.login(ADMIN)
        expect(self.row().get_by_role('button',name='接续旧待核实登记',exact=True)).to_be_visible()
        expect(self.row().get_by_role('button',name='保存核实依据与结论',exact=True)).to_have_count(0)
        self.row().get_by_label(f'线下反馈依据 #{self.use.pk}',exact=True).fill('接续历史待核实')
        self.click('mark','接续旧待核实登记')
        self.verify()
        self.row().locator('summary').click()
        expect(self.row()).to_contain_text(f"接续登记人 #{self.accounts[ADMIN]}")
        expect(self.row()).to_contain_text('原标记人及原标记时间待确认')
        expect(self.row()).to_contain_text('任务结束：已确认')
        expect(self.row()).to_contain_text('GPU腾出：已确认')

    def test_owner_releases_before_mark_real_panel_preserves_time_and_grace(self):
        self.login(MEMBER)
        usages=self.page.get_by_role('region',name='我的用卡',exact=True)
        usages.locator(f'#use-record-{self.use.pk}').get_by_role('button',name='登记释放',exact=True).click()
        with self.page.expect_response(f'**/api/uses/{self.use.pk}/release/') as release:
            usages.get_by_role('button',name='确认释放',exact=True).click()
        self.assertEqual(release.value.status,200,release.value.text())
        self.observations.append({'owner_actual_release':release.value.json()})
        expect(usages.get_by_text(f'用卡 #{self.use.pk} · 已结束',exact=True)).to_be_visible()
        released=self.at;self.at+=timedelta(minutes=8)
        self.change(ADMIN);self.mark();self.at+=timedelta(minutes=4);self.verify()
        expect(self.row()).to_contain_text('核实通过')
        expect(self.row().get_by_role('button',name='单独代登记释放',exact=True)).to_have_count(0)
        current=self.database(DeviceUse.objects.get,pk=self.use.pk)
        self.assertEqual(current.released_at,released)
        self.assertEqual(self.database(ProxyRelease.objects.count),0)
        booking=self.database(Reservation.objects.get,pk=self.booking.pk)
        self.assertEqual(booking.registration_deadline,self.at+timedelta(minutes=15))
        self.assertEqual(booking.end_at,released+timedelta(hours=1))

    def test_qualified_verify_wrong_verified_timestamp_retains_uuid(self):
        self.login(ADMIN);self.mark();self.fill_verification()
        self.corrupt_success('verify','保存核实依据与结论',lambda body:body['case']['usage'].update(release_verified_at=None))

    def test_mark_wrong_actor_retains_uuid(self):
        self.login(ADMIN)
        self.row().get_by_label(f'线下反馈依据 #{self.use.pk}',exact=True).fill('线下确认')
        def corrupt(body):
            for row in [body['case']['verification'],*body['case']['history']]:row['marked_by_id']=self.accounts[DUAL]
        self.corrupt_success('mark','标记释放待核实',corrupt)

    def test_verify_wrong_actor_retains_uuid(self):
        self.login(ADMIN);self.mark();self.fill_verification()
        def corrupt(body):
            for row in [body['case']['verification'],*body['case']['history']]:row['verified_by_id']=self.accounts[DUAL]
        self.corrupt_success('verify','保存核实依据与结论',corrupt)

    def test_proxy_wrong_actor_retains_uuid(self):
        self.login(ADMIN);self.mark();self.verify()
        self.corrupt_success('proxy','单独代登记释放',lambda body:body['case']['proxy_release'].update(actor_id=self.accounts[DUAL]))

    def test_corrupt_list_latest_qualified_pending_relationship_preserves_unknown_uuid(self):
        self.login(ADMIN);self.mark();self.fill_verification();requests=[]
        def lose(route):
            requests.append(route.request.post_data_json);route.fetch();route.fulfill(status=200,json={})
        self.page.route(f'**/release-verifications/{self.use.pk}/verify/',lose,times=1)
        self.click('verify','保存核实依据与结论')
        def corrupt(route):
            body=route.fetch().json()
            for row in body['uses']:
                if row['usage']['id']==self.use.pk:
                    row['pending']=True;row['usage']['release_pending_verification']=True
            route.fulfill(status=200,json=body)
        self.page.route(BASE,corrupt,times=1)
        self.panel().get_by_role('button',name='刷新核实记录（保留输入）',exact=True).click()
        expect(self.panel().get_by_role('alert')).to_contain_text('尚未核对')
        expect(self.panel().get_by_text(f"待核对的原请求 {requests[0]['request_id']}",exact=True)).to_be_visible()

    def test_corrupted_retained_original_unknown_field_warns_without_post_or_erasure(self):
        self.login(ADMIN);self.mark();self.fill_verification();requests=[]
        def lose(route):
            requests.append(route.request.post_data_json);route.fetch();route.fulfill(status=200,json={})
        self.page.route(f'**/release-verifications/{self.use.pk}/verify/',lose,times=1)
        self.click('verify','保存核实依据与结论')
        expect(self.panel().get_by_role('alert')).to_contain_text('尚未确认')
        key=f"gpu:release-write:{self.accounts[ADMIN]}:{requests[0]['request_id']}"
        damaged=self.page.evaluate("key=>{let value=JSON.parse(localStorage.getItem(key));value.data.unknown='retained';localStorage.setItem(key,JSON.stringify(value));return localStorage.getItem(key)}",key)
        posts=[];self.page.on('request',lambda request:posts.append(request.url) if request.method=='POST' and '/release-verifications/' in request.url else None)
        self.page.reload()
        expect(self.panel().get_by_role('alert')).to_contain_text('记录已损坏')
        expect(self.row().get_by_role('button',name='标记释放待核实',exact=True)).to_be_disabled()
        self.assertEqual(posts,[])
        self.assertEqual(self.page.evaluate('key=>localStorage.getItem(key)',key),damaged)

    def test_empty_list_and_initial_loading_have_visible_feedback(self):
        held=[]
        self.page.route(BASE,lambda route:held.append(route),times=1)
        self.login(ADMIN)
        expect(self.panel()).to_contain_text('正在加载核实记录')
        self.assertEqual(len(held),1)
        held[0].fulfill(status=200,json={'uses':[]})
        expect(self.panel()).to_contain_text('暂无释放核实记录')

    def test_mark_false_handoff_success_retains_uuid_and_recovers_real_barrier(self):
        self.login(ADMIN)
        self.row().get_by_label(f'线下反馈依据 #{self.use.pk}',exact=True).fill('反馈')
        self.corrupt_success('mark','标记释放待核实',lambda body:body.update(can_handoff=True))
        expect(self.panel().get_by_role('status')).to_contain_text('仍有交接阻碍')

    def test_qualified_verify_unreleased_false_handoff_retains_uuid_and_recovers(self):
        self.login(ADMIN);self.mark();self.fill_verification()
        self.corrupt_success('verify','保存核实依据与结论',lambda body:body.update(can_handoff=True))
        expect(self.panel().get_by_role('status')).to_contain_text('仍有交接阻碍')


if __name__=='__main__':run_browser_tests(BrowserReleaseVerificationTests)
