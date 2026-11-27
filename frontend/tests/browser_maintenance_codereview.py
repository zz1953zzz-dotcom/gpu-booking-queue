"""Four-layer review regressions: real PostgreSQL, built Vue and Chromium."""
from copy import deepcopy
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from playwright.sync_api import expect
from browser_application import ADMIN, DUAL, MEMBER, QUERY_TIME, BrowserApplicationHarness, run_browser_tests
from browser_maintenance import BrowserMaintenanceCoordinationTests as Coordination
from devices import maintenance
from devices.models import Reservation, DeviceIssue, MaintenancePlan, MaintenanceVersion, MaintenanceDecision


class BrowserMaintenanceCodeReviewTests(BrowserApplicationHarness):
    port = 43244
    panel = Coordination.panel
    confirms = Coordination.confirms
    change_account = Coordination.change_account
    create_plan = Coordination.create_plan
    open_plan = Coordination.open_plan
    agree = Coordination.agree
    activate = Coordination.activate
    evidence = Coordination.evidence

    def setUp(self):
        super().setUp()
        self.at = QUERY_TIME + timedelta(hours=2)
        for module in ('maintenance', 'maintenance_views', 'intake', 'reservations', 'views'):
            self.enterContext(patch(f'devices.{module}.now', return_value=self.at))
        self.clock.return_value = self.at
        self.original = self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            start_at=self.at+timedelta(hours=2), end_at=self.at+timedelta(hours=4), min_memory_gb='8')
        self.expected_reservations = 1
        self.observations = []
        self.addCleanup(self.evidence)

    def assert_unknown(self):
        expect(self.panel()).to_contain_text('写入结果尚未确认')
        expect(self.panel().get_by_role('button', name='按原请求编号核对写入')).to_be_enabled()
        expect(self.panel().get_by_role('button', name='新建维护方案')).to_be_disabled()

    def retry_version(self, plan, request):
        with self.page.expect_response(f'**/api/maintenance/plans/{plan}/versions/') as received:
            self.panel().get_by_role('button', name='按原请求编号核对写入').click()
        self.assertEqual(received.value.status, 200)
        self.assertEqual(received.value.request.post_data_json, request)
        expect(self.panel().get_by_role('button', name='保存新版并重新确认')).to_be_enabled()
        return received.value.json()

    def test_committed_save_reload_keeps_original_uuid_account_boundary_and_minimal_storage(self):
        plan=self.create_plan()
        self.panel().get_by_label('维护原因').fill('保存提交后重新打开原页')
        committed=[]
        def lose(route):
            response=route.fetch(); committed.append((route.request.post_data_json, response.json())); route.abort('failed')
        self.page.route(f'**/api/maintenance/plans/{plan}/versions/', lose, times=1)
        self.panel().get_by_role('button', name='保存新版并重新确认').click()
        self.assert_unknown()
        request=committed[0][0]
        stored=self.page.evaluate("Object.entries(localStorage).filter(([k]) => k.startsWith('gpu:maintenance-write:')).map(([k,v]) => [k,JSON.parse(v)])")
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0][0], f"gpu:maintenance-write:{self.accounts[ADMIN]}:{request['request_id']}")
        self.assertEqual(set(stored[0][1]), {'account_id', 'path', 'data'})
        self.assertEqual(stored[0][1]['data'], request)
        self.assertNotIn('csrf', str(stored).lower()); self.assertNotIn('deviceSession', str(stored))
        self.page.reload(); self.assert_unknown()
        expect(self.panel()).to_contain_text(request['request_id'])
        self.change_account(DUAL)
        expect(self.panel().get_by_role('button', name='新建维护方案')).to_be_enabled()
        expect(self.panel()).not_to_contain_text(request['request_id'])
        self.change_account(ADMIN); self.assert_unknown()
        self.retry_version(plan, request)
        self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count), 2)
        self.assertEqual(self.page.evaluate("Object.keys(localStorage).filter(k => k.startsWith('gpu:maintenance-write:'))"), [])
        self.observations.append({'reload_original_request': request, 'cache_before_reload': stored})

    def test_committed_activation_reload_reconciles_original_target_once(self):
        plan=self.create_plan(); self.agree(plan); self.change_account(ADMIN); self.open_plan(plan)
        committed=[]
        def lose(route):
            response=route.fetch(); committed.append((route.request.post_data_json,response.json())); route.abort('failed')
        self.page.route(f'**/api/maintenance/plans/{plan}/activate/', lose, times=1)
        self.panel().get_by_role('button', name='最新复检并整批生效').click()
        self.assert_unknown()
        self.page.reload(); self.assert_unknown()
        expect(self.panel()).to_contain_text(committed[0][0]['request_id'])
        with self.page.expect_response(f'**/api/maintenance/plans/{plan}/activate/') as received:
            self.panel().get_by_role('button', name='按原请求编号核对写入').click()
        self.assertEqual(received.value.request.post_data_json, committed[0][0])
        expect(self.panel().get_by_text('已生效', exact=True)).to_be_visible()
        self.assertEqual(self.database(DeviceIssue.objects.filter(kind='MAINTENANCE').count), 1)
        self.assertEqual(self.database(Reservation.objects.get, pk=self.original.pk).version, 2)
        self.observations.append({'reload_activation': committed[0][0], 'reconciled': received.value.json()})

    def test_storage_failure_blocks_post_with_explicit_safe_feedback(self):
        plan=self.create_plan()
        self.panel().get_by_label('维护原因').fill('存储失败不发送')
        posts=[]
        self.page.on('request', lambda req: posts.append(req.post_data_json) if req.url.endswith('/versions/') else None)
        self.page.evaluate("""() => {
          window.originalStorageSet = Storage.prototype.setItem;
          Storage.prototype.setItem = function(k,v) {
            if (k.startsWith('gpu:maintenance-write:')) throw new DOMException('blocked', 'QuotaExceededError');
            return window.originalStorageSet.call(this,k,v);
          };
        }""")
        self.panel().get_by_role('button', name='保存新版并重新确认').click()
        expect(self.panel()).to_contain_text('尚未发送')
        expect(self.panel().get_by_role('button', name='保存新版并重新确认')).to_be_disabled()
        self.assertEqual(posts, [])
        self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count), 1)
        self.page.evaluate('() => { Storage.prototype.setItem = window.originalStorageSet; }')
        self.panel().get_by_role('button', name='刷新方案列表').click()
        expect(self.panel().get_by_role('button', name='保存新版并重新确认')).to_be_enabled()

    def test_feedback_null_bad_time_or_bad_intersection_keeps_committed_write_unreadable(self):
        plan=self.create_plan()
        def feedback(time='2026-12-31T07:00:00Z', overlap=None):
            return [{'kind': 'ACTIVATION', 'checked_at': time, 'code': 'MAINTENANCE_CONFLICT', 'message': '持久冲突',
                'conflicts': [{'code':'RESERVATION_OVERLAP','reservation_id':self.original.pk,
                    'source':{'type':'reservation','id':self.original.pk,'device_id':self.card.pk},
                    'overlap': overlap or {'start_at':'2026-12-31T11:00:00Z','end_at':'2026-12-31T12:00:00Z'}}]}]
        variants=[[None], feedback('bad-time'), feedback(overlap={'start_at':'2026-12-31T12:00:00Z','end_at':'2026-12-31T11:00:00Z'})]
        for index, bad in enumerate(variants, start=2):
            self.panel().get_by_label('维护原因').fill(f'坏反馈回执{index}')
            committed=[]
            def corrupt(route):
                response=route.fetch(); body=response.json(); committed.append(route.request.post_data_json)
                body['feedback']=bad; route.fulfill(status=200, json=body)
            self.page.route(f'**/api/maintenance/plans/{plan}/versions/', corrupt, times=1)
            self.panel().get_by_role('button', name='保存新版并重新确认').click()
            self.assert_unknown()
            self.retry_version(plan, committed[0])
            self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count), index)

    def test_stale_version_receipt_and_empty_admin_opinions_never_replace_draft(self):
        plan=self.create_plan()
        variants=['old-version', 'empty-opinions', 'wrong-status']
        old=self.database(lambda: maintenance.plan_data(MaintenancePlan.objects.get(pk=plan)))
        for index, mode in enumerate(variants, start=2):
            self.panel().get_by_label('维护原因').fill(f'保留草稿{mode}')
            committed=[]
            def corrupt(route):
                response=route.fetch(); body=response.json(); committed.append(route.request.post_data_json)
                if mode=='old-version': body=deepcopy(old)
                elif mode=='empty-opinions': body['current']['decisions']=[]; body['status']='READY'
                else: body['status']='READY'
                route.fulfill(status=200, json=body)
            self.page.route(f'**/api/maintenance/plans/{plan}/versions/', corrupt, times=1)
            self.panel().get_by_role('button', name='保存新版并重新确认').click()
            self.assert_unknown()
            expect(self.panel().get_by_label('维护原因')).to_have_value(f'保留草稿{mode}')
            expect(self.panel()).not_to_contain_text('本版无须改排确认')
            body=self.retry_version(plan, committed[0]); old=body
            self.assertEqual(body['current']['version'], index)

    def test_old_member_decision_success_requires_refresh_for_new_revision(self):
        plan=self.create_plan(); self.change_account(MEMBER)
        expect(self.confirms().get_by_role('button', name='同意当前版本人调整')).to_be_enabled()
        old=self.database(lambda: maintenance.plan_data(MaintenancePlan.objects.get(pk=plan), self.accounts[MEMBER]))
        def corrupt(route):
            response=route.fetch(); self.observations.append({'actual_committed_opinion': response.json(), 'stale_response': old})
            route.fulfill(status=200, json=old)
        self.page.route(f'**/api/maintenance/confirmations/{plan}/decision/', corrupt, times=1)
        self.confirms().get_by_role('button', name='同意当前版本人调整').click()
        expect(self.confirms()).to_contain_text('意见结果尚未确认')
        expect(self.confirms().get_by_role('button', name='同意当前版本人调整')).to_be_disabled()
        self.confirms().get_by_role('button', name='刷新本人确认').click()
        expect(self.confirms()).to_contain_text('本人意见：同意 · 意见序号 1')

    def test_untrusted_maintenance_error_envelopes_keep_original_committed_request(self):
        plan=self.create_plan()
        variants=[(409,{}),(409,{'code':'SURPRISE','message':'未知'}),
            (409,{'code':'INVALID_INPUT','message':'状态不匹配'}), (409,{'code':'STALE_VERSION','message':[]}),
            (409,{'code':{'toString':None},'message':'坏code类型'})]
        for index,(status,bad) in enumerate(variants,start=2):
            self.panel().get_by_label('维护原因').fill(f'坏错误{index}')
            committed=[]
            def corrupt(route):
                route.fetch(); committed.append(route.request.post_data_json); route.fulfill(status=status,json=bad)
            self.page.route(f'**/api/maintenance/plans/{plan}/versions/', corrupt,times=1)
            self.panel().get_by_role('button',name='保存新版并重新确认').click()
            self.assert_unknown()
            self.retry_version(plan,committed[0])
            self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count),index)

    def test_fractional_times_survive_reason_only_edit_and_only_edited_time_is_converted(self):
        plan=self.create_plan()
        def fractional():
            old=MaintenanceVersion.objects.get(plan_id=plan,number=1).original_payload
            data={**old,'request_id':str(uuid4()),'expected_version':1,
                'start_at':'2026-12-31T16:00:00.123451+08:00','end_at':'2026-12-31T18:00:00.123455+08:00',
                'adjustments':[{**old['adjustments'][0],'start_at':'2026-12-31T18:00:00.123456+08:00',
                    'end_at':'2026-12-31T20:00:00.123456+08:00'}]}
            maintenance.save_plan(data,self.accounts[ADMIN],plan)
            return maintenance.plan_data(MaintenancePlan.objects.get(pk=plan))
        before=self.database(fractional)
        self.panel().get_by_role('button',name='查看当前版（替换表单）').click()
        expect(self.panel()).to_contain_text('.123456')
        self.panel().get_by_label('维护原因').fill('只改原因，保留全部微秒')
        with self.page.expect_response(f'**/api/maintenance/plans/{plan}/versions/') as received:
            self.panel().get_by_role('button',name='保存新版并重新确认').click()
        self.assertEqual(received.value.status,200)
        body=received.value.request.post_data_json
        for field in ('start_at','end_at'):
            self.assertEqual(body[field],before['current'][field])
            self.assertEqual(body['adjustments'][0][field],before['current']['adjustments'][0]['after'][field])
        self.panel().get_by_label('维护结束（北京时间）',exact=True).fill('2026-12-31T18:00:30')
        with self.page.expect_response(f'**/api/maintenance/plans/{plan}/versions/') as edited:
            self.panel().get_by_role('button',name='保存新版并重新确认').click()
        self.assertEqual(edited.value.request.post_data_json['end_at'],'2026-12-31T18:00:30+08:00')
        self.assertEqual(edited.value.request.post_data_json['start_at'],before['current']['start_at'])
        self.assertEqual(edited.value.request.post_data_json['adjustments'][0],body['adjustments'][0])
        self.observations.append({'original_fractional':before,'reason_only_post':body,'edited_time_post':edited.value.request.post_data_json})

    def test_legitimate_batch_maintenance_source_null_id_is_visible_after_reopening(self):
        plan=self.create_plan()
        def overlap():
            old=MaintenanceVersion.objects.get(plan_id=plan,number=1).original_payload
            maintenance.save_plan({**old,'request_id':str(uuid4()),'expected_version':1,
                'adjustments':[{**old['adjustments'][0],'start_at':'2026-12-31T17:30:00+08:00',
                    'end_at':'2026-12-31T19:30:00+08:00'}]},self.accounts[ADMIN],plan)
            maintenance.decide(plan,{'expected_version':2,'decision_revision':0,'decision':'AGREE'},self.accounts[MEMBER])
        self.database(overlap)
        self.panel().get_by_role('button',name='查看当前版（替换表单）').click()
        expect(self.panel()).to_contain_text('第 2 版')
        with self.page.expect_response(f'**/api/maintenance/plans/{plan}/activate/') as received:
            self.panel().get_by_role('button',name='最新复检并整批生效').click()
        self.assertEqual(received.value.status,409)
        result=received.value.json()
        self.assertTrue(any(c['source']['type']=='proposed' and c['source']['id'] is None for c in result['conflicts']))
        self.assertTrue(any(c['reservation_id'] is None for c in result['conflicts']))
        expect(self.panel()).to_contain_text('BATCH_OVERLAP')
        activations=[]
        self.page.on('request',lambda request: activations.append(request.url) if request.url.endswith('/activate/') else None)
        self.page.reload()
        self.panel().get_by_role('button',name=f'方案 {plan} · 第 2 版 · 挂起 · 待最新复检',exact=True).click()
        expect(self.panel()).to_contain_text('BATCH_OVERLAP')
        expect(self.panel()).to_contain_text('17:30:00')
        expect(self.panel()).to_contain_text('18:00:00')
        self.assertEqual(activations,[])
        self.observations.append({'legal_nullable_batch_sources':result})


if __name__ == '__main__':
    run_browser_tests(BrowserMaintenanceCodeReviewTests)
