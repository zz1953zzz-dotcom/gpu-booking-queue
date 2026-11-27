"""4.5 正式构建、真实会话及隔离PostgreSQL浏览器验收。"""
import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from playwright.sync_api import expect
from browser_application import ADMIN, DUAL, MEMBER, QUERY_TIME, BrowserApplicationHarness, run_browser_tests
from devices.models import DeviceUse, DeviceWait, Reservation, CoordinationPlan, CoordinationVersion, CoordinationRequest


class BrowserArrangementCoordinationTests(BrowserApplicationHarness):
    port = 43145

    def test_readable_versions_opinions_and_real_transfer_history(self):
        plan=self.create_reservation();self.agree(plan);self.change(ADMIN)
        card=self.panel().locator(f'[data-coordination-plan="{plan}"]')
        expect(card).to_contain_text(f'组员 #{self.accounts[MEMBER]}')
        card.get_by_role('button',name='改版此方案',exact=True).click();self.form().get_by_label('调整原因',exact=True).fill('readable second reason')
        with self.page.expect_response(f'**/plans/{plan}/versions/') as revised:self.form().get_by_role('button',name='保存协调新版',exact=True).click()
        self.assertEqual(revised.value.status,201)
        card.locator('summary').click();history=card.get_by_role('region',name='历史版本 1',exact=True)
        expect(history).to_contain_text('经本人协商调整实验时段');expect(history).to_contain_text('意见序号 1：同意')
        expect(card.get_by_role('region',name='历史版本 2',exact=True)).to_contain_text('readable second reason')
        card.get_by_label(f'承接协调人 #{plan}',exact=True).select_option(str(self.accounts[DUAL]))
        with self.page.expect_response(f'**/plans/{plan}/transfer/') as transferred:card.get_by_role('button',name='转交协调',exact=True).click()
        self.assertEqual(transferred.value.status,200)
        audit=card.get_by_role('region',name='协调人转交记录',exact=True)
        expect(audit).to_contain_text(f'原协调人 #{self.accounts[ADMIN]} → 承接协调人 #{self.accounts[DUAL]}')
        expect(audit).to_contain_text(f'办理人 #{self.accounts[ADMIN]}');expect(audit).to_contain_text('责任版本 2')
        expect(card.get_by_role('button',name='转交协调',exact=True)).to_be_disabled()

    def test_affected_admin_not_offered_and_member_wait_identity_includes_gpu(self):
        waits=self.waits();self.database(lambda:DeviceWait.objects.filter(pk=waits[1].pk).update(user_id=self.accounts[DUAL]))
        self.login(ADMIN)
        self.form().get_by_label('协调类型',exact=True).select_option('WAIT_ORDER');self.form().get_by_label('改序GPU',exact=True).select_option(str(self.card.pk))
        self.form().get_by_label('调整原因',exact=True).fill('affected admin must recuse')
        with self.page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/coordination/plans/')) as saved:self.form().get_by_role('button',name='保存协调方案',exact=True).click()
        self.assertEqual(saved.value.status,201);plan=saved.value.json()['plan']['id'];card=self.panel().locator(f'[data-coordination-plan="{plan}"]')
        expect(card.get_by_label(f'承接协调人 #{plan}',exact=True).locator(f'option[value="{self.accounts[DUAL]}"]')).to_have_count(0)
        self.change(MEMBER);own=self.panel().locator(f'[data-coordination-confirmation="{plan}"]');expect(own).to_contain_text(f'GPU #{self.card.pk}')

    def test_all_conflict_sources_and_exact_overlaps_visible_with_inputs_preserved(self):
        plan=self.create_reservation();self.agree(plan);self.change(ADMIN)
        version=self.database(CoordinationVersion.objects.get,plan_id=plan,number=1);start=datetime.fromisoformat(version.after[0]['start_at'])
        for index in (1,2):self.database(Reservation.objects.create,device=self.card,user_id=self.accounts[DUAL],start_at=start+timedelta(minutes=index*10,microseconds=7),end_at=start+timedelta(minutes=index*10+5,microseconds=17),min_memory_gb='8')
        self.expected_reservations=3;self.form().get_by_label('调整原因',exact=True).fill('preserve draft on conflict')
        with self.page.expect_response(f'**/plans/{plan}/execute/') as response:self.panel().locator(f'[data-coordination-plan="{plan}"]').get_by_role('button',name='复检并执行当前版',exact=True).click()
        self.assertEqual(response.value.status,409);body=response.value.json();self.assertEqual(body['code'],'ARRANGEMENT_CONFLICT');self.assertGreaterEqual(len(body['conflicts']),2)
        details=self.panel().get_by_role('list',name='协调冲突详情',exact=True)
        def beijing(value):
            parsed=datetime.fromisoformat(value).astimezone(ZoneInfo('Asia/Shanghai'))
            return parsed.strftime('%Y/%m/%d %H:%M:%S')+'.'+value.split('.')[1].split('+')[0]
        for item in body['conflicts']:
            expect(details).to_contain_text(f"预约 #{item['reservation_id']}");expect(details).to_contain_text(f"来源 已确认预约 #{item['source']['id']}")
            expect(details).to_contain_text('预约时段重叠');expect(details).to_contain_text(self.card.gpu_identifier)
            expect(details).to_contain_text(beijing(item['overlap']['start_at']));expect(details).to_contain_text(beijing(item['overlap']['end_at']))
        expect(details).not_to_contain_text('RESERVATION_OVERLAP');expect(details).not_to_contain_text('reservation')
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('preserve draft on conflict')
        for damaged in ('overlap','uuid'):
            captured=[]
            def corrupt(route):
                result=route.fetch().json();captured.append(route.request.post_data_json)
                if damaged=='overlap':result['conflicts'][0]['overlap']['end_at']=result['conflicts'][0]['overlap']['start_at']
                else:result.pop('request_id')
                route.fulfill(status=409,json=result)
            self.page.route(f'**/api/coordination/plans/{plan}/execute/',corrupt,times=1)
            self.panel().locator(f'[data-coordination-plan="{plan}"]').get_by_role('button',name='复检并执行当前版',exact=True).click()
            expect(self.panel().get_by_role('alert')).to_contain_text('结果尚未确认');expect(self.panel()).to_contain_text(captured[0]['request_id'])
            self.panel().get_by_role('button',name='查回协调原结果',exact=True).click();expect(self.panel().get_by_role('button',name='查回协调原结果',exact=True)).to_have_count(0)
            expect(details).to_contain_text(beijing(body['conflicts'][0]['overlap']['start_at']))

    def test_storage_recheck_recovers_after_terminal_clear_failure_without_losing_uuid(self):
        captured=self.lost_save(reject=True);rid=captured['data']['request_id']
        self.page.evaluate("""() => { window.originalCoordinationRemove=Storage.prototype.removeItem; Storage.prototype.removeItem=function(key) { if(key.startsWith('gpu:coordination-write:'))throw new Error('storage unavailable'); return window.originalCoordinationRemove.call(this,key) } }""")
        self.panel().get_by_role('button',name='查回协调原结果',exact=True).click()
        expect(self.panel().get_by_role('button',name='重新检查存储并核对原结果',exact=True)).to_be_enabled();expect(self.panel()).to_contain_text(rid)
        self.page.evaluate('() => { Storage.prototype.removeItem=window.originalCoordinationRemove }')
        self.panel().get_by_role('button',name='重新检查存储并核对原结果',exact=True).click()
        expect(self.panel().get_by_role('button',name='查回协调原结果',exact=True)).to_have_count(0)
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value(captured['data']['reason'])
        self.assertFalse(self.page.evaluate('(key)=>localStorage.getItem(key)!==null',f'gpu:coordination-write:{self.accounts[ADMIN]}:{rid}'))
        self.assertEqual(self.database(CoordinationPlan.objects.count),0)

    def test_unavailable_second_plan_cannot_mix_previous_draft(self):
        first=self.create_reservation()
        second_booking=self.database(Reservation.objects.create,device=self.card,user_id=self.accounts[DUAL],start_at=self.at+timedelta(hours=4),end_at=self.at+timedelta(hours=5),min_memory_gb='8')
        self.expected_reservations=2
        response=self.post('plans',{'kind':'RESERVATION','reason':'second plan','adjustments':[{'reservation_id':second_booking.pk,'expected_version':1,'device_id':self.card.pk,'start_at':(self.at+timedelta(hours=5)).isoformat(),'end_at':(self.at+timedelta(hours=6)).isoformat(),'minimum_memory_gb':'8'}]})
        second=response['body']['plan']['id']
        self.database(lambda:Reservation.objects.filter(pk=second_booking.pk).update(started_at=self.at))
        self.panel().get_by_role('button',name='刷新协调方案',exact=True).click()
        first_card=self.panel().locator(f'[data-coordination-plan="{first}"]');second_card=self.panel().locator(f'[data-coordination-plan="{second}"]')
        first_card.get_by_role('button',name='改版此方案',exact=True).click()
        self.form().get_by_label('调整原因',exact=True).fill('first unsaved draft')
        second_card.get_by_role('button',name='改版此方案',exact=True).click()
        expect(self.panel().get_by_role('alert')).to_contain_text('原预约已不可改排')
        expect(self.form()).to_contain_text(f'改版方案 {first}')
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('first unsaved draft')
        with self.page.expect_response(f'**/plans/{first}/versions/') as saved:self.form().get_by_role('button',name='保存协调新版',exact=True).click()
        self.assertEqual(saved.value.status,201);self.assertEqual(saved.value.request.post_data_json['adjustments'][0]['reservation_id'],self.booking.pk)
        self.assertEqual(self.database(CoordinationVersion.objects.filter(plan_id=second).count),1)

    def test_reload_rejected_create_restores_original_fields_and_keeps_them_after_receipt(self):
        captured=self.lost_save(reject=True);data=captured['data'];self.page.reload()
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value(data['reason'])
        expect(self.form().locator('[data-coordination-adjustment]')).to_have_count(1)
        expected=datetime.fromisoformat(data['adjustments'][0]['start_at']).astimezone(ZoneInfo('Asia/Shanghai')).isoformat()[:16]
        self.assertEqual(self.form().get_by_label(f'新开始 #{self.booking.pk}',exact=True).input_value()[:16],expected)
        self.panel().get_by_role('button',name='查回协调原结果',exact=True).click()
        expect(self.panel().get_by_role('button',name='查回协调原结果',exact=True)).to_have_count(0)
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value(data['reason'])
        expect(self.form()).to_contain_text('原版本 1')

    def test_reload_version_restores_original_path_version_and_failed_inputs(self):
        plan=self.create_reservation();self.panel().locator(f'[data-coordination-plan="{plan}"]').get_by_role('button',name='改版此方案',exact=True).click()
        self.form().get_by_label('调整原因',exact=True).fill('lost version draft');captured=[]
        def lose(route):
            actual=route.fetch();captured.append(route.request.post_data_json);route.abort('failed')
        self.page.route(f'**/api/coordination/plans/{plan}/versions/',lose,times=1)
        self.form().get_by_role('button',name='保存协调新版',exact=True).click();expect(self.panel()).to_contain_text('结果尚未确认')
        self.page.reload();expect(self.form()).to_contain_text(f'改版方案 {plan}');expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('lost version draft')
        requests=[]
        self.page.on('request',lambda request:requests.append(request.post_data_json) if request.method=='POST' and request.url.endswith(f'/plans/{plan}/versions/') else None)
        self.panel().get_by_role('button',name='按原编号重试协调请求',exact=True).click()
        expect(self.panel().get_by_role('button',name='按原编号重试协调请求',exact=True)).to_have_count(0)
        self.assertEqual(requests[0],captured[0]);self.assertEqual(requests[0]['expected_version'],1)

    def test_processing_reload_resumes_get_after_network_and_503_until_terminal(self):
        from devices import intake
        plan=self.create_reservation();self.agree(plan);self.change(ADMIN)
        def block():
            return CoordinationRequest.objects.create(actor_id=self.accounts[ADMIN],request_id=uuid4(),operation='execute',plan_id=plan,original_payload={},received_at=self.at,deadline=self.at+timedelta(seconds=30),entry=intake.register([(self.card.pk,self.at+timedelta(hours=3),self.at+timedelta(hours=4))],self.at)).pk
        blocker=self.database(block)
        with self.page.expect_response(f'**/plans/{plan}/execute/') as response:self.panel().get_by_role('button',name='复检并执行当前版',exact=True).click()
        self.assertEqual(response.value.status,202);rid=response.value.json()['request_id'];calls=[]
        def recover(route):
            calls.append(route.request.method)
            if len(calls)==1:route.abort('failed')
            elif len(calls)==2:
                route.fulfill(status=503,json={'code':'COORDINATION_UNAVAILABLE','message':'retry later'})
                self.database(lambda:CoordinationRequest.objects.filter(pk=blocker).update(result={'code':'REJECTED'},http_status=409))
            else:route.continue_()
        self.page.route(f'**/api/coordination/requests/{rid}/',recover)
        self.page.reload();expect(self.panel()).to_contain_text('已生效',timeout=20000)
        expect(self.panel().get_by_role('button',name='查回协调原结果',exact=True)).to_have_count(0)
        self.assertGreaterEqual(len(calls),3);self.assertEqual(set(calls),{'GET'})
        self.assertEqual(self.database(Reservation.objects.get,pk=self.booking.pk).version,2)

    def test_positive_decimal_underflow_original_and_missing_memory_save_exactly(self):
        small='0.'+'0'*400+'1'
        for original in (small,None):
            self.database(lambda:Reservation.objects.filter(pk=self.booking.pk).update(min_memory_gb=original))
            if self.page.url != 'about:blank':self.panel().get_by_role('button',name='刷新协调方案',exact=True).click()
            self.fill_reservation_draft('exact tiny decimal')
            memory=self.form().get_by_label(f'最低显存GB #{self.booking.pk}',exact=True)
            if original is None:memory.fill(small)
            expect(memory).to_have_value(small)
            with self.page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/coordination/plans/')) as response:self.form().get_by_role('button',name='保存协调方案',exact=True).click()
            self.assertEqual(response.value.status,201,response.value.text());self.assertEqual(response.value.request.post_data_json['adjustments'][0]['minimum_memory_gb'],small)
            expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('')

    def test_last_decimal_digit_corruption_retains_original_uuid(self):
        original='1.123456789012345678901';self.database(lambda:Reservation.objects.filter(pk=self.booking.pk).update(min_memory_gb=original))
        captured=self.lost_save();rid=captured['data']['request_id']
        def corrupt(route):
            data=route.fetch().json();data['result']['plan']['current_version']['after'][0]['minimum_memory_gb']='1.123456789012345678902';route.fulfill(status=200,json=data)
        self.page.route(f'**/api/coordination/requests/{rid}/',corrupt,times=1)
        self.panel().get_by_role('button',name='查回协调原结果',exact=True).click()
        expect(self.panel().get_by_role('alert')).to_contain_text('结果尚未确认');expect(self.panel()).to_contain_text(rid)
        self.assertTrue(self.page.evaluate('(key)=>localStorage.getItem(key)!==null',f'gpu:coordination-write:{self.accounts[ADMIN]}:{rid}'))
        self.panel().get_by_role('button',name='查回协调原结果',exact=True).click();expect(self.panel().get_by_role('button',name='查回协调原结果',exact=True)).to_have_count(0)

    def setUp(self):
        super().setUp(); self.at = QUERY_TIME + timedelta(hours=1)
        for module in ('coordination', 'coordination_views', 'maintenance', 'intake', 'reservations', 'waiting', 'matching', 'claims', 'views'):
            self.enterContext(patch(f'devices.{module}.now', side_effect=lambda: self.at))
        self.clock.return_value = self.at
        self.database(lambda: type(self.card).objects.filter(pk=self.card.pk).update(model='A100'))
        self.booking = self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            start_at=self.at+timedelta(hours=2), end_at=self.at+timedelta(hours=3), min_memory_gb='8.5')
        self.expected_reservations = 1; self.observations=[]; self.addCleanup(self.evidence)

    def evidence(self):
        if output := os.environ.get('STORY45_EVIDENCE_DIR'):
            root=Path(output); root.mkdir(parents=True,exist_ok=True)
            rows={m.__name__:self.database(lambda model=m:list(model.objects.order_by('pk').values())) for m in (Reservation,DeviceWait,CoordinationPlan,CoordinationVersion,CoordinationRequest)}
            (root/(self._testMethodName+'.json')).write_text(json.dumps({'observations':self.observations,'committed':rows,'chromium':self.page.context.browser.version},default=str,ensure_ascii=True,indent=2),encoding='utf-8')
            self.page.screenshot(path=str(root/(self._testMethodName+'.png')),full_page=True)

    def panel(self): return self.page.get_by_role('region', name='安排协调与本人确认',exact=True)
    def form(self): return self.panel().get_by_role('form',name='安排协调方案',exact=True)
    def change(self,user):
        self.switch_account(user); self.page.reload(); expect(self.panel().get_by_role('button',name='刷新协调方案',exact=True)).to_be_enabled()
    def post(self,path,body,account=None):
        data={**body,'request_id':body.get('request_id',str(uuid4()))}
        result=self.page.evaluate("""async ({path,data,account}) => {
          const csrf=await (await fetch('/api/auth/csrf/')).json();
          const session=await fetch('/api/auth/me/'); const binding=session.headers.get('X-Device-Session');
          const headers={'Content-Type':'application/json','X-CSRFToken':csrf.csrf_token,'X-Application-Account':String(account)};
          if(binding)headers['X-Device-Session']=binding;
          const response=await fetch('/api/coordination/'+path+'/',{method:'POST',headers,body:JSON.stringify(data)});
          return {status:response.status,body:await response.json()};
        }""",{'path':path,'data':data,'account':account or self.accounts[ADMIN]})
        self.observations.append(result); return result
    def create_reservation(self):
        if self.page.url=='about:blank':self.login(ADMIN)
        self.form().get_by_label('选择原预约',exact=True).select_option(str(self.booking.pk))
        self.form().get_by_role('button',name='加入本次改排',exact=True).click()
        self.form().get_by_label('调整原因',exact=True).fill('经本人协商调整实验时段')
        self.form().get_by_label(f'新开始 #{self.booking.pk}',exact=True).fill('2026-12-31T17:00:00')
        self.form().get_by_label(f'新结束 #{self.booking.pk}',exact=True).fill('2026-12-31T18:00:00')
        with self.page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/coordination/plans/')) as response:
            self.form().get_by_role('button',name='保存协调方案',exact=True).click()
        self.assertEqual(response.value.status,201,response.value.text()); self.observations.append(response.value.json())
        expect(self.panel()).to_contain_text('待确认')
        return response.value.json()['plan']['id']
    def agree(self,plan,user=MEMBER):
        self.change(user)
        with self.page.expect_response(f'**/confirmations/{plan}/decision/') as response:
            self.panel().locator(f'[data-coordination-confirmation="{plan}"]').get_by_role('button',name='同意当前版安排',exact=True).click()
        self.assertEqual(response.value.status,200,response.value.text()); self.observations.append(response.value.json())
        expect(self.panel().get_by_text('本人意见：同意 · 意见序号 1',exact=True)).to_be_visible()
        return response.value.request.post_data_json

    def test_reservation_current_confirmation_and_atomic_apply_keeps_original_id_snapshot(self):
        plan=self.create_reservation(); before=self.database(Reservation.objects.get,pk=self.booking.pk)
        self.assertEqual(before.start_at,self.booking.start_at)
        self.agree(plan); self.change(ADMIN)
        with self.page.expect_response(f'**/plans/{plan}/execute/') as response:
            self.panel().locator(f'[data-coordination-plan="{plan}"]').get_by_role('button',name='复检并执行当前版',exact=True).click()
        self.assertEqual(response.value.status,200,response.value.text()); self.observations.append(response.value.json())
        expect(self.panel()).to_contain_text('已生效')
        after=self.database(Reservation.objects.get,pk=self.booking.pk)
        self.assertEqual(after.pk,before.pk); self.assertEqual(after.start_at.isoformat(),'2026-12-31T09:00:00+00:00')
        self.assertEqual(after.min_memory_gb,before.min_memory_gb)

    def test_saved_revision_resets_confirmation_and_old_page_cannot_confirm(self):
        plan=self.create_reservation(); old=self.agree(plan)
        self.change(ADMIN)
        self.panel().locator(f'[data-coordination-plan="{plan}"]').get_by_role('button',name='改版此方案',exact=True).click()
        self.form().get_by_label('调整原因',exact=True).fill('本人确认后修订，必须重新确认')
        with self.page.expect_response(f'**/plans/{plan}/versions/') as response:
            self.form().get_by_role('button',name='保存协调新版',exact=True).click()
        self.assertEqual(response.value.status,201,response.value.text())
        self.change(MEMBER); expect(self.panel()).to_contain_text('本人意见：待确认 · 意见序号 0')
        old['request_id']=str(uuid4())
        result=self.post(f'confirmations/{plan}/decision',old,self.accounts[MEMBER]); self.assertEqual(result['status'],409); self.assertEqual(result['body']['code'],'STALE_VERSION')

    def test_lost_save_response_reload_and_same_uuid_retry_does_not_create_second_plan(self):
        captured=[]
        def lose(route):
            actual=route.fetch(); captured.append({'data':route.request.post_data_json,'actual':actual.json()}); route.abort('failed')
        self.page.route('**/api/coordination/plans/',lambda route:lose(route) if route.request.method=='POST' else route.continue_())
        self.login(ADMIN)
        self.form().get_by_label('选择原预约',exact=True).select_option(str(self.booking.pk)); self.form().get_by_role('button',name='加入本次改排',exact=True).click()
        self.form().get_by_label('调整原因',exact=True).fill('丢响应后保留原编号')
        self.form().get_by_role('button',name='保存协调方案',exact=True).click()
        expect(self.panel().get_by_role('alert')).to_contain_text('结果尚未确认')
        self.page.unroute('**/api/coordination/plans/'); self.page.reload()
        expect(self.panel()).to_contain_text(captured[0]['data']['request_id'])
        with self.page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/coordination/plans/')) as response:
            self.panel().get_by_role('button',name='按原编号重试协调请求',exact=True).click()
        self.assertEqual(response.value.status,201); self.assertEqual(response.value.json(),captured[0]['actual'])
        self.assertEqual(self.database(CoordinationPlan.objects.count),1)
        expect(self.panel().get_by_role('button',name='保存协调方案',exact=True)).to_be_enabled()

    def waits(self):
        self.database(DeviceUse.objects.create,device=self.card,user_id=self.accounts[ADMIN],start_at=self.at-timedelta(hours=1),end_at=self.at+timedelta(hours=4)); self.expected_usages=1
        return [self.database(DeviceWait.objects.create,device=self.card,user_id=self.accounts[user],status='WAITING',registered_at=self.at-timedelta(minutes=2-i),sequence=i+1,duration_minutes=20) for i,user in enumerate((MEMBER,DUAL))]
    def create_queue(self):
        waits=self.waits(); self.login(ADMIN); self.form().get_by_label('协调类型',exact=True).select_option('WAIT_ORDER')
        self.form().get_by_label('调整原因',exact=True).fill('经两人协商调整顺序')
        self.form().get_by_label('改序GPU',exact=True).select_option(str(self.card.pk))
        self.form().get_by_role('button',name=f'上移等待 #{waits[1].pk}',exact=True).click()
        with self.page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/coordination/plans/')) as response:self.form().get_by_role('button',name='保存协调方案',exact=True).click()
        self.assertEqual(response.value.status,201,response.value.text()); return waits,response.value.json()['plan']['id']

    def test_queue_version_requires_every_member_and_success_uses_effective_projection(self):
        waits,plan=self.create_queue(); self.agree(plan,MEMBER)
        own=self.panel().locator(f'[data-coordination-confirmation="{plan}"]')
        expect(own).to_contain_text('第 1 位'); expect(own).to_contain_text('第 2 位')
        self.agree(plan,DUAL); self.change(ADMIN)
        with self.page.expect_response(f'**/plans/{plan}/execute/') as response:self.panel().locator(f'[data-coordination-plan="{plan}"]').get_by_role('button',name='复检并执行当前版',exact=True).click()
        self.assertEqual(response.value.status,200,response.value.text())
        self.assertEqual(self.database(lambda:list(DeviceWait.objects.filter(device=self.card).order_by('effective_order').values_list('pk',flat=True))),[waits[1].pk,waits[0].pk])
        for old in waits:
            after=self.database(DeviceWait.objects.get,pk=old.pk); self.assertEqual((after.registered_at,after.sequence),(old.registered_at,old.sequence))

    def test_new_join_during_confirmation_stales_old_page_and_revision_includes_newcomer(self):
        from django.contrib.auth import get_user_model
        from django.contrib.auth.models import Group
        from devices.waiting import join_wait
        waits,plan=self.create_queue(); self.agree(plan)
        def newcomer():
            user=get_user_model().objects.create_user('coordination-newcomer'); user.groups.add(Group.objects.get(name='member'))
            return user.pk,join_wait({'request_id':str(uuid4()),'device_id':self.card.pk,'duration_minutes':20},account_id=user.pk)
        # The same production join service commits a real queue-generation change.
        user_id,joined=self.database(newcomer); self.observations.append({'newcomer':user_id,'join':joined})
        self.panel().get_by_role('button',name='同意当前版安排',exact=True).click()
        expect(self.panel().get_by_role('alert')).to_contain_text('队列')
        self.change(ADMIN); expect(self.panel()).to_contain_text('须改版')
        self.panel().get_by_role('button',name='改版此方案',exact=True).click()
        expect(self.form().locator('[data-coordination-wait]')).to_have_count(3)
        with self.page.expect_response(f'**/plans/{plan}/versions/') as response:self.form().get_by_role('button',name='保存协调新版',exact=True).click()
        self.assertEqual(response.value.status,201,response.value.text()); v=response.value.json()['plan']['current_version']
        self.assertIn(user_id,v['affected_user_ids']); self.assertTrue(all(d['decision']=='PENDING' for d in v['decisions']))

    def test_csrf_rejection_after_account_switch_hides_prior_account_and_drafts(self):
        self.create_reservation(); self.switch_account(MEMBER)
        self.page.route('**/api/auth/csrf/',lambda route:route.fulfill(status=200,json={'csrf_token':'A'*64}),times=1)
        self.form().get_by_label('调整原因',exact=True).fill('切号后不应继续显示管理员草稿')
        self.form().get_by_role('button',name='保存协调方案',exact=True).click()
        expect(self.page.get_by_text(MEMBER,exact=True)).to_be_visible()
        expect(self.panel().get_by_role('form',name='安排协调方案')).to_have_count(0)
        expect(self.panel()).not_to_contain_text('切号后不应继续显示管理员草稿')

    def test_real_202_processing_polls_original_receipt_then_shows_final_result(self):
        from devices import intake
        plan=self.create_reservation(); self.agree(plan); self.change(ADMIN)
        def block():
            entry=intake.register([(self.card.pk,self.at+timedelta(hours=3),self.at+timedelta(hours=4))],self.at)
            return CoordinationRequest.objects.create(actor_id=self.accounts[ADMIN],request_id=uuid4(),operation='execute',plan_id=plan,
                original_payload={},received_at=self.at,deadline=self.at+timedelta(seconds=30),entry=entry).pk
        blocker=self.database(block)
        with self.page.expect_response(f'**/plans/{plan}/execute/') as response:
            self.panel().get_by_role('button',name='复检并执行当前版',exact=True).click()
        self.assertEqual(response.value.status,202,response.value.text()); request_id=response.value.json()['request_id']
        expect(self.panel()).to_contain_text('协调执行处理中，尚未确认')
        expect(self.panel()).to_contain_text(request_id)
        self.assertEqual(self.database(Reservation.objects.get,pk=self.booking.pk).version,1)
        self.database(lambda:CoordinationRequest.objects.filter(pk=blocker).update(result={'code':'REJECTED'},http_status=409))
        expect(self.panel()).to_contain_text('已生效',timeout=10000)
        self.assertEqual(self.database(Reservation.objects.get,pk=self.booking.pk).version,2)

    def test_storage_failure_blocks_new_write_before_sending(self):
        self.login(ADMIN)
        self.form().get_by_label('选择原预约',exact=True).select_option(str(self.booking.pk)); self.form().get_by_role('button',name='加入本次改排',exact=True).click()
        self.form().get_by_label('调整原因',exact=True).fill('存储失败不能提交')
        self.page.evaluate("() => { Storage.prototype.setItem=function(){throw new DOMException('blocked','QuotaExceededError')} }")
        writes=[];self.page.on('request',lambda r:writes.append(r.url) if r.method=='POST' and '/api/coordination/' in r.url else None)
        self.form().get_by_role('button',name='保存协调方案',exact=True).click()
        expect(self.panel().get_by_role('alert')).to_contain_text('本次未提交')
        self.assertEqual(writes,[]);self.assertEqual(self.database(CoordinationPlan.objects.count),0)

    def test_old_opinion_page_cannot_overwrite_saved_opinion_and_own_view_is_scoped(self):
        plan=self.create_reservation(); first=self.agree(plan)
        self.assertEqual(self.post(f'confirmations/{plan}/decision',{**first,'request_id':str(uuid4()),'decision':'DISAGREE','expected_decision_revision':0},self.accounts[MEMBER])['body']['code'],'STALE_DECISION')
        response=self.page.evaluate("""async(account)=>{const r=await fetch('/api/coordination/confirmations/',{headers:{'X-Application-Account':String(account)}});return r.json()}""",self.accounts[MEMBER])
        v=response['plans'][0]['current_version'];self.assertEqual(v['affected_user_ids'],[self.accounts[MEMBER]])
        self.assertTrue(all(r['user_id']==self.accounts[MEMBER] for r in v['before']+v['after']+v['decisions']))
        self.assertEqual(v['decisions'][0]['decision'],'AGREE')

    def fill_reservation_draft(self,reason='保留本次协调输入'):
        if self.page.url=='about:blank':self.login(ADMIN)
        self.form().get_by_label('选择原预约',exact=True).select_option(str(self.booking.pk))
        self.form().get_by_role('button',name='加入本次改排',exact=True).click()
        self.form().get_by_label('调整原因',exact=True).fill(reason)

    def test_legacy_null_duration_keeps_options_usable_and_displays_incomplete_metadata(self):
        waits=self.waits();self.database(lambda:DeviceWait.objects.filter(pk=waits[0].pk).update(duration_minutes=None,registered_at=None,sequence=None))
        self.login(ADMIN);self.form().get_by_label('协调类型',exact=True).select_option('WAIT_ORDER')
        self.form().get_by_label('改序GPU',exact=True).select_option(str(self.card.pk))
        expect(self.form()).to_contain_text('需求时长待补充');expect(self.form()).to_contain_text('登记资料待补充')
        expect(self.form().locator('[data-coordination-wait]')).to_have_count(2)
        self.form().get_by_label('协调类型',exact=True).select_option('RESERVATION')
        expect(self.form().get_by_label('选择原预约',exact=True)).to_be_enabled()

    def test_refresh_then_explicit_revision_uses_current_original_version_and_preserves_proposed_times(self):
        plan=self.create_reservation()
        def independently_change():
            from devices import reservations
            return reservations.submit_application({'request_id':str(uuid4()),'version':1,'device_id':self.card.pk,
                'start_at':(self.at+timedelta(hours=4)).isoformat(),'duration_minutes':'60','min_memory_gb':'8.5'},
                account_id=self.accounts[MEMBER],received_at=self.at,change_reservation_id=self.booking.pk)
        self.assertEqual(self.database(independently_change)[0],200)
        self.panel().get_by_role('button',name='刷新协调方案',exact=True).click()
        expect(self.panel()).to_contain_text('须改版')
        self.panel().locator(f'[data-coordination-plan="{plan}"]').get_by_role('button',name='改版此方案',exact=True).click()
        expect(self.form()).to_contain_text('原版本 2')
        expect(self.form().get_by_label(f'新开始 #{self.booking.pk}',exact=True)).to_have_value('2026-12-31T17:00')
        with self.page.expect_response(f'**/plans/{plan}/versions/') as response:self.form().get_by_role('button',name='保存协调新版',exact=True).click()
        self.assertEqual(response.value.status,201,response.value.text())
        v=response.value.json()['plan']['current_version'];self.assertEqual(v['before'][0]['expected_version'],2)
        self.assertEqual(v['after'][0]['start_at'],'2026-12-31T09:00:00+00:00');self.assertEqual(v['decisions'][0]['decision'],'PENDING')
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('')
        expect(self.form().locator('[data-coordination-adjustment]')).to_have_count(0)
        self.form().get_by_role('button',name='保存协调方案',exact=True).click()
        self.assertEqual(self.database(CoordinationPlan.objects.count),1);self.assertEqual(self.database(CoordinationVersion.objects.count),2)

    def test_confirmed_create_clears_draft_and_coordinator_selection_is_per_plan(self):
        first=self.create_reservation()
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('')
        self.form().get_by_role('button',name='保存协调方案',exact=True).click();self.assertEqual(self.database(CoordinationPlan.objects.count),1)
        second=self.create_reservation()
        first_card=self.panel().locator(f'[data-coordination-plan="{first}"]');second_card=self.panel().locator(f'[data-coordination-plan="{second}"]')
        expect(first_card.get_by_label(f'承接协调人 #{first}',exact=True).locator(f'option[value="{self.accounts[ADMIN]}"]')).to_have_count(0)
        first_card.get_by_label(f'承接协调人 #{first}',exact=True).select_option(str(self.accounts[DUAL]))
        expect(first_card.get_by_role('button',name='转交协调',exact=True)).to_be_enabled()
        expect(second_card.get_by_role('button',name='转交协调',exact=True)).to_be_disabled()

    def lost_save(self,reject=False,send=True):
        captured=[]
        def lose(route):
            if route.request.method!='POST':route.continue_();return
            if reject:self.database(lambda:Reservation.objects.filter(pk=self.booking.pk).update(version=2))
            actual=route.fetch() if send else None
            captured.append({'data':route.request.post_data_json,'actual':actual.json() if actual else None})
            route.abort('failed')
        self.page.route('**/api/coordination/plans/',lose)
        self.fill_reservation_draft();self.form().get_by_role('button',name='保存协调方案',exact=True).click()
        expect(self.panel().get_by_role('alert')).to_contain_text('结果尚未确认')
        self.page.unroute('**/api/coordination/plans/')
        return captured[0]

    def test_same_number_terminal_rejection_unlocks_preserves_draft_and_missing_receipt_keeps_number(self):
        captured=self.lost_save(reject=True)
        self.panel().get_by_role('button',name='按原编号重试协调请求',exact=True).click()
        expect(self.panel().get_by_role('button',name='按原编号重试协调请求',exact=True)).to_have_count(0)
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('保留本次协调输入')
        expect(self.form().locator('[data-coordination-adjustment]')).to_have_count(1)
        self.page.reload();captured=self.lost_save(send=False)
        self.panel().get_by_role('button',name='查回协调原结果',exact=True).click()
        expect(self.panel()).to_contain_text(captured['data']['request_id'])
        self.panel().get_by_role('button',name='按原编号重试协调请求',exact=True).click()
        expect(self.panel().get_by_role('button',name='按原编号重试协调请求',exact=True)).to_have_count(0)
        self.assertEqual(self.database(CoordinationPlan.objects.count),1)

    def corrupted_receipts(self,reject):
        captured=self.lost_save(reject=reject);request_id=captured['data']['request_id']
        url=f'**/api/coordination/requests/{request_id}/'
        mutations=['operation','original_payload','inner_uuid','status','code']
        if not reject:mutations+=['version','action','wrapper_target','reason','after_target']
        for mutation in mutations:
            def corrupt(route):
                actual=route.fetch();data=actual.json()
                if mutation=='operation':data['operation']='execute'
                elif mutation=='original_payload':data['original_payload']['reason']='other original payload'
                elif mutation=='inner_uuid':data['result']['request_id']=str(uuid4())
                elif mutation=='status':data['http_status']=200 if reject else 409
                elif mutation=='code':data['result']['code']='NOT_A_KNOWN_RESULT'
                elif mutation=='version':data['result']['plan']['current_version']['number']=9
                elif mutation=='action':data['result']['code']='ARRANGEMENT_APPLIED'
                elif mutation=='wrapper_target':data['plan_id']=data['result']['plan']['id']+100
                elif mutation=='reason':data['result']['plan']['current_version']['reason']='another plan reason'
                elif mutation=='after_target':data['result']['plan']['current_version']['after'][0]['device_id']+=100
                route.fulfill(status=200,json=data)
            self.page.route(url,corrupt,times=1)
            self.panel().get_by_role('button',name='查回协调原结果',exact=True).click()
            expect(self.panel().get_by_role('alert')).to_contain_text('结果尚未确认')
            expect(self.panel()).to_contain_text(request_id)
            expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('保留本次协调输入')
            self.assertEqual(self.page.evaluate('(key)=>localStorage.getItem(key)!==null',f'gpu:coordination-write:{self.accounts[ADMIN]}:{request_id}'),True)
        self.panel().get_by_role('button',name='查回协调原结果',exact=True).click()
        expect(self.panel().get_by_role('button',name='查回协调原结果',exact=True)).to_have_count(0)
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('保留本次协调输入' if reject else '')

    def test_corrupt_success_receipts_preserve_original_until_fully_validated(self):self.corrupted_receipts(False)
    def test_corrupt_error_receipts_preserve_original_until_fully_validated(self):self.corrupted_receipts(True)

    def test_recovered_version_receipt_checks_wrapper_and_result_targets(self):
        plan=self.create_reservation()
        self.panel().locator(f'[data-coordination-plan="{plan}"]').get_by_role('button',name='改版此方案',exact=True).click()
        self.form().get_by_label('调整原因',exact=True).fill('核对改版回执目标')
        captured=[]
        def lose(route):
            actual=route.fetch();captured.append(route.request.post_data_json);route.abort('failed')
        self.page.route(f'**/api/coordination/plans/{plan}/versions/',lose,times=1)
        self.form().get_by_role('button',name='保存协调新版',exact=True).click()
        expect(self.panel().get_by_role('alert')).to_contain_text('结果尚未确认');request_id=captured[0]['request_id']
        for field in ('wrapper_target','result_target','version'):
            def corrupt(route):
                data=route.fetch().json()
                if field=='wrapper_target':data['plan_id']=plan+100
                elif field=='result_target':data['result']['plan']['id']=plan+100
                else:data['result']['plan']['current_version']['number']=99
                route.fulfill(status=200,json=data)
            self.page.route(f'**/api/coordination/requests/{request_id}/',corrupt,times=1)
            self.panel().get_by_role('button',name='查回协调原结果',exact=True).click()
            expect(self.panel()).to_contain_text(request_id);expect(self.panel().get_by_role('alert')).to_contain_text('结果尚未确认')
        self.panel().get_by_role('button',name='查回协调原结果',exact=True).click()
        expect(self.panel().get_by_role('button',name='查回协调原结果',exact=True)).to_have_count(0)
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('')
        self.assertEqual(self.database(CoordinationVersion.objects.count),2)

    def test_confirmed_saves_normalize_python_whitespace_and_preserve_microseconds(self):
        self.database(lambda:Reservation.objects.filter(pk=self.booking.pk).update(start_at=self.booking.start_at.replace(microsecond=7),end_at=self.booking.end_at.replace(microsecond=7)))
        self.fill_reservation_draft('\x1c 协调微秒边界 \x1f')
        with self.page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/coordination/plans/')) as response:
            self.form().get_by_role('button',name='保存协调方案',exact=True).click()
        self.assertEqual(response.value.status,201,response.value.text());reply=response.value.json();plan=reply['plan']['id']
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('')
        self.assertEqual(reply['plan']['current_version']['reason'],'协调微秒边界')
        self.assertTrue(response.value.request.post_data_json['adjustments'][0]['start_at'].endswith('.000007+00:00'))
        self.panel().locator(f'[data-coordination-plan="{plan}"]').get_by_role('button',name='改版此方案',exact=True).click()
        self.form().get_by_label('调整原因',exact=True).fill('\x1c 仅修改原因 \x1f')
        with self.page.expect_response(f'**/plans/{plan}/versions/') as revised:self.form().get_by_role('button',name='保存协调新版',exact=True).click()
        self.assertEqual(revised.value.status,201,revised.value.text())
        self.assertTrue(revised.value.request.post_data_json['adjustments'][0]['start_at'].endswith('.000007+00:00'))
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('')

    def test_original_positive_memory_below_one_millionth_is_preserved_on_save(self):
        self.database(lambda:Reservation.objects.filter(pk=self.booking.pk).update(min_memory_gb='0.0000001'))
        self.fill_reservation_draft('沿用原申请的合法正小数显存')
        memory=self.form().get_by_label(f'最低显存GB #{self.booking.pk}',exact=True)
        expect(memory).to_have_value('0.0000001');expect(memory).to_have_attribute('min','0')
        with self.page.expect_response(lambda r:r.request.method=='POST' and r.url.endswith('/api/coordination/plans/')) as response:
            self.form().get_by_role('button',name='保存协调方案',exact=True).click()
        self.assertEqual(response.value.status,201,response.value.text())
        self.assertEqual(response.value.request.post_data_json['adjustments'][0]['minimum_memory_gb'],'0.0000001')
        self.assertEqual(response.value.json()['plan']['current_version']['after'][0]['minimum_memory_gb'],'0.0000001')
        expect(self.form().get_by_label('调整原因',exact=True)).to_have_value('')


if __name__ == '__main__':
    raise SystemExit(run_browser_tests(BrowserArrangementCoordinationTests))
