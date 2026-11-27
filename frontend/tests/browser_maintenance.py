"""4.2 production Vue in Chromium with actual isolated PostgreSQL/API writes."""
import json
import os
from datetime import timedelta
from copy import deepcopy
from django.db import DatabaseError
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from playwright.sync_api import expect
from browser_application import ADMIN, DUAL, MEMBER, BrowserApplicationHarness, QUERY_TIME, run_browser_tests
from devices import maintenance
from devices.models import Reservation, DeviceIssue, MaintenancePlan, MaintenanceVersion, MaintenanceDecision


class BrowserMaintenanceCoordinationTests(BrowserApplicationHarness):
    port = 43142

    def setUp(self):
        super().setUp()
        self.at = QUERY_TIME + timedelta(hours=2)  # 15:00 Beijing.
        for module in ('maintenance', 'maintenance_views', 'intake', 'reservations', 'views'):
            self.enterContext(patch(f'devices.{module}.now', return_value=self.at))
        self.clock.return_value = self.at
        self.original = self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            start_at=self.at+timedelta(hours=2), end_at=self.at+timedelta(hours=4), min_memory_gb='8')
        self.expected_reservations = 1
        self.observations = []
        self.addCleanup(self.evidence)

    def evidence(self):
        if destination := os.environ.get('STORY42_EVIDENCE_DIR'):
            root = Path(destination); root.mkdir(parents=True, exist_ok=True)
            (root/(self._testMethodName+'.json')).write_text(json.dumps({'observations': self.observations,
                'chromium': self.page.context.browser.version,
                'plans': self.database(lambda: list(MaintenancePlan.objects.values())),
                'reservations': self.database(lambda: list(Reservation.objects.values())),
                'opinions': self.database(lambda: list(MaintenanceDecision.objects.values()))}, default=str, ensure_ascii=False, indent=2), encoding='utf8')
            self.page.screenshot(path=str(root/(self._testMethodName+'.png')), full_page=True)

    def panel(self): return self.page.get_by_role('region', name='计划维护协调', exact=True)
    def confirms(self): return self.page.get_by_role('region', name='本人的维护调整确认', exact=True)
    def change_account(self, username):
        self.switch_account(username); self.page.reload()
        expect(self.page.get_by_role('heading', name='当前账号', exact=True)).to_be_visible()
    def create_plan(self):
        self.login(ADMIN)
        panel = self.panel()
        expect(panel.get_by_label('维护 GPU', exact=True)).to_be_enabled()
        panel.get_by_label('维护 GPU', exact=True).select_option(str(self.card.pk))
        panel.get_by_label('维护开始（北京时间）', exact=True).fill('2026-12-31T16:00')
        panel.get_by_label('维护结束（北京时间）', exact=True).fill('2026-12-31T18:00')
        panel.get_by_label('维护原因', exact=True).fill('更换风扇')
        panel.get_by_role('button', name='添加拟调整预约', exact=True).click()
        panel.get_by_label('原预约编号', exact=True).fill(str(self.original.pk))
        panel.get_by_label('拟改开始', exact=True).fill('2026-12-31T18:00')
        panel.get_by_label('拟改结束', exact=True).fill('2026-12-31T20:00')
        with self.page.expect_response(lambda r: r.url.endswith('/api/maintenance/plans/') and r.request.method == 'POST') as received:
            panel.get_by_role('button', name='保存挂起方案', exact=True).click()
        reply = received.value
        self.assertEqual(reply.status, 200, reply.text()); self.observations.append(reply.json())
        expect(panel.get_by_text('挂起 · 待确认', exact=True)).to_be_visible()
        return reply.json()['id']
    def open_plan(self, plan):
        self.panel().get_by_role('button', name=f'方案 {plan} · 第 1 版 · 挂起 · 待最新复检', exact=True).click()
    def agree(self, plan):
        self.change_account(MEMBER)
        with self.page.expect_response(f'**/api/maintenance/confirmations/{plan}/decision/') as response:
            self.confirms().get_by_role('button', name='同意当前版本人调整', exact=True).click()
        self.assertEqual(response.value.status, 200, response.value.text()); self.observations.append(response.value.json())
        expect(self.confirms()).to_contain_text('本人意见：同意 · 意见序号 1')
    def activate(self, plan):
        self.change_account(ADMIN); self.open_plan(plan)
        with self.page.expect_response(f'**/api/maintenance/plans/{plan}/activate/') as response:
            self.panel().get_by_role('button', name='最新复检并整批生效', exact=True).click()
        self.observations.append(response.value.json()); return response.value

    def test_atomic_admin_member_roundtrip_and_beijing_display(self):
        plan = self.create_plan()
        self.assertEqual(self.database(DeviceIssue.objects.filter(kind='MAINTENANCE').count), 0)
        self.agree(plan)
        expect(self.confirms()).to_contain_text('18:00:00')
        self.assertEqual(self.activate(plan).status, 200)
        expect(self.panel().get_by_text('已生效', exact=True)).to_be_visible()
        current = self.database(Reservation.objects.get, pk=self.original.pk)
        self.assertEqual((current.pk, current.version, current.start_at), (self.original.pk, 2, self.at+timedelta(hours=3)))
        self.change_account(MEMBER)
        expect(self.confirms()).to_contain_text('已生效')
        expect(self.confirms().get_by_role('button', name='撤回意见，恢复待确认')).to_be_disabled()

    def test_stale_version_requires_explicit_refresh_and_resubmission(self):
        plan = self.create_plan(); self.change_account(MEMBER)
        expect(self.confirms()).to_contain_text('第 1 版')
        def revise():
            original = MaintenanceVersion.objects.get(plan_id=plan, number=1).original_payload
            maintenance.save_plan({**original, 'request_id': str(uuid4()), 'expected_version': 1, 'reason': '新原因，重新核对'}, self.accounts[ADMIN], plan)
        self.database(revise)
        with self.page.expect_response(f'**/api/maintenance/confirmations/{plan}/decision/') as response:
            self.confirms().get_by_role('button', name='同意当前版本人调整', exact=True).click()
        self.assertEqual(response.value.status, 409)
        expect(self.confirms().get_by_role('alert')).to_contain_text('方案已有新版')
        expect(self.confirms().get_by_role('button', name='同意当前版本人调整')).to_be_disabled()
        self.confirms().get_by_role('button', name='刷新本人确认', exact=True).click()
        expect(self.confirms()).to_contain_text('第 2 版')
        expect(self.confirms()).to_contain_text('本人意见：待确认 · 意见序号 0')
        self.assertEqual(self.database(MaintenanceDecision.objects.filter(decision='AGREE').count), 0)
        self.observations.append(response.value.json())

    def test_new_conflict_keeps_form_and_edited_draft_cannot_activate_saved_version(self):
        plan = self.create_plan(); self.agree(plan)
        self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[DUAL],
            start_at=self.at+timedelta(hours=4), end_at=self.at+timedelta(hours=5), min_memory_gb='8')
        self.expected_reservations = 2
        response = self.activate(plan)
        self.assertEqual(response.status, 409)
        expect(self.panel()).to_contain_text('RESERVATION_OVERLAP')
        expect(self.panel()).to_contain_text('19:00:00')
        expect(self.panel().get_by_label('维护原因')).to_have_value('更换风扇')
        self.panel().get_by_label('维护原因').fill('仍未保存的新草稿')
        expect(self.panel().get_by_role('button', name='最新复检并整批生效')).to_be_disabled()
        expect(self.panel()).to_contain_text('草稿尚未保存')
        current = self.database(Reservation.objects.get, pk=self.original.pk)
        self.assertEqual(current.start_at, self.original.start_at)

    def test_save_commits_then_loses_response_original_request_retries_once(self):
        plan = self.create_plan()
        self.panel().get_by_label('维护原因').fill('新版本真实已提交但丢失响应')
        committed = []
        def lost(route):
            reply = route.fetch(); committed.append({'request': route.request.post_data_json, 'body': reply.json()}); route.abort('failed')
        self.page.route(f'**/api/maintenance/plans/{plan}/versions/', lost, times=1)
        self.panel().get_by_role('button', name='保存新版并重新确认').click()
        expect(self.panel().get_by_role('alert')).to_contain_text('写入结果尚未确认')
        expect(self.panel().get_by_label('维护原因')).to_have_value('新版本真实已提交但丢失响应')
        expect(self.panel().get_by_role('button', name='最新复检并整批生效')).to_have_count(0)
        self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count), 2)
        with self.page.expect_response(f'**/api/maintenance/plans/{plan}/versions/') as retry:
            self.panel().get_by_role('button', name='按原请求编号核对写入').click()
        self.assertEqual(retry.value.status, 200)
        self.assertEqual(retry.value.request.post_data_json, committed[0]['request'])
        expect(self.panel()).to_contain_text('第 2 版')
        self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count), 2)
        self.observations.extend(committed)

    def test_activation_commits_then_loses_response_original_receipt_is_reused(self):
        plan = self.create_plan(); self.agree(plan); self.change_account(ADMIN); self.open_plan(plan)
        committed = []
        def lost(route):
            reply=route.fetch(); committed.append({'request': route.request.post_data_json, 'body': reply.json()}); route.abort('failed')
        self.page.route(f'**/api/maintenance/plans/{plan}/activate/', lost, times=1)
        self.panel().get_by_role('button', name='最新复检并整批生效').click()
        expect(self.panel().get_by_role('alert')).to_contain_text('写入结果尚未确认')
        self.assertEqual(self.database(DeviceIssue.objects.filter(kind='MAINTENANCE').count), 1)
        with self.page.expect_response(f'**/api/maintenance/plans/{plan}/activate/') as retry:
            self.panel().get_by_role('button', name='按原请求编号核对写入').click()
        self.assertEqual(retry.value.status, 200)
        self.assertEqual(retry.value.request.post_data_json, committed[0]['request'])
        expect(self.panel().get_by_text('已生效', exact=True)).to_be_visible()
        self.assertEqual(self.database(DeviceIssue.objects.filter(kind='MAINTENANCE').count), 1)
        current = self.database(Reservation.objects.get, pk=self.original.pk); self.assertEqual(current.version, 2)
        self.observations.extend(committed)

    def test_member_gate_other_member_privacy_and_opinion_withdrawal(self):
        plan = self.create_plan(); self.agree(plan)
        self.assertEqual(self.panel().count(), 0)
        self.confirms().get_by_role('button', name='不同意', exact=True).click()
        expect(self.confirms()).to_contain_text('本人意见：不同意 · 意见序号 2')
        self.confirms().get_by_role('button', name='撤回意见，恢复待确认', exact=True).click()
        expect(self.confirms()).to_contain_text('本人意见：待确认 · 意见序号 3')
        self.change_account(DUAL)
        expect(self.confirms()).to_contain_text('当前无本人待核对的拟调整')
        self.assertEqual(self.confirms().get_by_text(f'本人预约 {self.original.pk}', exact=False).count(), 0)

    def test_visibility_recheck_keeps_committed_write_unknown_until_original_receipt_reconciles(self):
        plan = self.create_plan()
        self.panel().get_by_label('维护原因').fill('可见性核对期间已提交')
        held = []
        def hold(route):
            reply = route.fetch(); held.append((route, reply, route.request.post_data_json))
        self.page.route(f'**/api/maintenance/plans/{plan}/versions/', hold, times=1)
        self.panel().get_by_role('button', name='保存新版并重新确认').click()
        for _ in range(100):
            if held: break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count), 2)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.panel().get_by_role('button', name='按原请求编号核对写入')).to_be_enabled()
        expect(self.panel()).to_contain_text('写入结果尚未确认')
        expect(self.panel().get_by_role('button', name='新建维护方案')).to_be_disabled()
        expect(self.panel().get_by_label('维护原因')).to_have_value('可见性核对期间已提交')
        try: held[0][0].fulfill(response=held[0][1])
        except Exception: pass  # Browser cancelled this already-committed response during identity verification.
        with self.page.expect_response(f'**/api/maintenance/plans/{plan}/versions/') as retry:
            self.panel().get_by_role('button', name='按原请求编号核对写入').click()
        self.assertEqual(retry.value.request.post_data_json, held[0][2])
        expect(self.panel().get_by_role('button', name=f'方案 {plan} · 第 2 版 · 挂起 · 待确认')).to_be_visible()
        self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count), 2)
        self.observations.append({'committed_before_visibility_recheck': held[0][1].json(), 'reconciled': retry.value.json()})

    def test_committed_malformed_envelopes_null_rows_and_minimum_keep_original_save_receipts(self):
        plan = self.create_plan()
        mutations = [
            ('wrong-list-envelope', lambda body: {'plans': []}),
            ('null-adjustments', lambda body: self.mutate_body(body, 'adjustments', [None])),
            ('null-decisions', lambda body: self.mutate_body(body, 'decisions', [None])),
            ('missing-minimum', lambda body: self.mutate_minimum(body, None, remove=True)),
            ('invalid-minimum', lambda body: self.mutate_minimum(body, '0')),
            ('duplicate-adjustment', lambda body: self.mutate_body(body, 'adjustments', body['current']['adjustments'] * 2)),
            ('duplicate-decision', lambda body: self.mutate_body(body, 'decisions', body['current']['decisions'] * 2)),
        ]
        for index, (name, mutate) in enumerate(mutations, start=2):
            self.panel().get_by_label('维护原因').fill(name)
            committed = []
            def corrupt(route):
                reply=route.fetch(); body=reply.json(); committed.append((route.request.post_data_json, body))
                route.fulfill(status=200, json=mutate(deepcopy(body)))
            self.page.route(f'**/api/maintenance/plans/{plan}/versions/', corrupt, times=1)
            self.panel().get_by_role('button', name='保存新版并重新确认').click()
            expect(self.panel().get_by_role('alert')).to_contain_text('写入结果尚未确认')
            expect(self.panel().get_by_label('维护原因')).to_have_value(name)
            self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count), index)
            with self.page.expect_response(f'**/api/maintenance/plans/{plan}/versions/') as retry:
                self.panel().get_by_role('button', name='按原请求编号核对写入').click()
            self.assertEqual(retry.value.request.post_data_json, committed[0][0])
            expect(self.panel().get_by_role('button', name=f'方案 {plan} · 第 {index} 版 · 挂起 · 待确认')).to_be_visible()
            expect(self.panel().get_by_role('button', name=f'方案 {plan} · 第 {index - 1} 版 · 挂起 · 待确认')).to_have_count(0)
            self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count), index)
            self.observations.append({'malformed_case': name, 'actual_commit': committed[0][1], 'same_request_retry': retry.value.json()})
        self.page.route(f'**/api/maintenance/plans/{plan}/', lambda route: route.fulfill(status=200, json={'plans': []}), times=1)
        self.panel().get_by_role('button', name='查看当前版（替换表单）').click()
        expect(self.panel().get_by_role('alert')).to_contain_text('维护结果尚未核对')

    @staticmethod
    def mutate_body(body, key, value):
        body['current'][key] = value
        return body

    @staticmethod
    def mutate_minimum(body, value, remove=False):
        if remove: body['current']['adjustments'][0]['after'].pop('min_memory_gb')
        else: body['current']['adjustments'][0]['after']['min_memory_gb'] = value
        return body

    def test_member_missing_or_malformed_decisions_require_valid_refresh_before_submit(self):
        plan = self.create_plan(); self.change_account(MEMBER)
        expect(self.confirms().get_by_role('button', name='同意当前版本人调整')).to_be_enabled()
        for mutation in ([], [None], 'wrong', [{'member_id': self.accounts[DUAL], 'decision': 'AGREE', 'decision_revision': 0}]):
            def corrupt(route):
                response=route.fetch(); body=response.json(); body['plans'][0]['current']['decisions'] = mutation
                route.fulfill(status=200, json=body)
            self.page.route('**/api/maintenance/confirmations/', corrupt, times=1)
            self.confirms().get_by_role('button', name='刷新本人确认').click()
            expect(self.confirms().get_by_role('alert')).to_contain_text('意见结果尚未确认')
            expect(self.confirms().get_by_role('button', name='同意当前版本人调整')).to_be_disabled()
            self.confirms().get_by_role('button', name='刷新本人确认').click()
            expect(self.confirms().get_by_role('button', name='同意当前版本人调整')).to_be_enabled()
        self.assertEqual(self.database(MaintenanceDecision.objects.filter(decision='AGREE').count), 0)

    def test_unrelated_activation_receipt_and_wrong_version_cannot_confirm_target(self):
        plan = self.create_plan(); self.agree(plan); self.change_account(ADMIN); self.open_plan(plan)
        def unrelated():
            other = maintenance.save_plan({'request_id': str(uuid4()), 'device_id': self.card.pk,
                'start_at': (self.at+timedelta(hours=5)).isoformat(), 'end_at': (self.at+timedelta(hours=6)).isoformat(),
                'reason': '另一个真实方案', 'adjustments': []}, self.accounts[ADMIN])
            return maintenance.activate(other, {'request_id': str(uuid4()), 'expected_version': 1}, self.accounts[ADMIN], self.at)
        foreign = self.database(unrelated)
        submitted = []
        def substitute(route):
            submitted.append(route.request.post_data_json); route.fulfill(status=200, json=foreign)
        self.page.route(f'**/api/maintenance/plans/{plan}/activate/', substitute, times=1)
        self.panel().get_by_role('button', name='最新复检并整批生效').click()
        expect(self.panel().get_by_role('alert')).to_contain_text('写入结果尚未确认')
        self.assertIsNone(self.database(MaintenancePlan.objects.get, pk=plan).issue_id)
        def wrong_version(route):
            body={**foreign, 'request_id': route.request.post_data_json['request_id'], 'version': 2}
            route.fulfill(status=200, json=body)
        self.page.route(f'**/api/maintenance/plans/{plan}/activate/', wrong_version, times=1)
        self.panel().get_by_role('button', name='按原请求编号核对写入').click()
        expect(self.panel().get_by_role('alert')).to_contain_text('写入结果尚未确认')
        self.assertIsNone(self.database(MaintenancePlan.objects.get, pk=plan).issue_id)
        with self.page.expect_response(f'**/api/maintenance/plans/{plan}/activate/') as retry:
            self.panel().get_by_role('button', name='按原请求编号核对写入').click()
        self.assertEqual(retry.value.request.post_data_json, submitted[0])
        expect(self.panel().get_by_text('已生效', exact=True)).to_be_visible()
        self.assertEqual(self.database(DeviceIssue.objects.filter(kind='MAINTENANCE').count), 2)
        current=self.database(Reservation.objects.get, pk=self.original.pk); self.assertEqual(current.version, 2)
        self.observations.append({'foreign_receipt_rejected': foreign, 'current_request': submitted[0], 'true_activation': retry.value.json()})

    def test_refresh_updates_two_member_opinions_and_preserves_draft_across_new_version(self):
        plan = self.create_plan()
        second = self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[DUAL],
            start_at=self.at+timedelta(hours=4), end_at=self.at+timedelta(hours=5), min_memory_gb='8')
        self.expected_reservations=2
        def add_second():
            old=MaintenanceVersion.objects.get(plan_id=plan, number=1).original_payload
            return maintenance.save_plan({**old, 'request_id': str(uuid4()), 'expected_version': 1,
                'adjustments': [*old['adjustments'], {'reservation_id': second.pk, 'start_at': (self.at+timedelta(hours=5)).isoformat(),
                    'end_at': (self.at+timedelta(hours=6)).isoformat()}]}, self.accounts[ADMIN], plan)
        self.database(add_second)
        self.panel().get_by_role('button', name='查看当前版（替换表单）').click()
        expect(self.panel()).to_contain_text('第 2 版')
        self.panel().get_by_label('维护原因').fill('保留本人未保存草稿')
        self.database(maintenance.decide, plan, {'expected_version': 2, 'decision_revision': 0, 'decision': 'AGREE'}, self.accounts[MEMBER])
        self.panel().get_by_role('button', name='刷新方案列表').click()
        expect(self.panel()).to_contain_text(f"成员 {self.accounts[MEMBER]}：同意 · 意见序号 1")
        expect(self.panel()).to_contain_text(f"成员 {self.accounts[DUAL]}：待确认 · 意见序号 0")
        expect(self.panel().get_by_label('维护原因')).to_have_value('保留本人未保存草稿')
        self.database(maintenance.decide, plan, {'expected_version': 2, 'decision_revision': 0, 'decision': 'DISAGREE'}, self.accounts[DUAL])
        self.panel().get_by_role('button', name='刷新方案列表').click()
        expect(self.panel()).to_contain_text(f"成员 {self.accounts[DUAL]}：不同意 · 意见序号 1")
        def revise():
            old=MaintenanceVersion.objects.get(plan_id=plan, number=2).original_payload
            return maintenance.save_plan({**old, 'request_id': str(uuid4()), 'expected_version': 2, 'reason': '第三版新原因'}, self.accounts[ADMIN], plan)
        self.database(revise)
        self.panel().get_by_role('button', name='刷新方案列表').click()
        expect(self.panel()).to_contain_text('第 3 版')
        expect(self.panel().get_by_label('维护原因')).to_have_value('保留本人未保存草稿')
        expect(self.panel()).to_contain_text('输入已保留')
        expect(self.panel().get_by_role('button', name='最新复检并整批生效')).to_be_disabled()
        self.panel().get_by_role('button', name='查看当前版（替换表单）').click()
        expect(self.panel().get_by_label('维护原因')).to_have_value('第三版新原因')

    def test_persisted_conflict_intersection_is_visible_after_reload_without_new_activation(self):
        plan=self.create_plan(); self.agree(plan)
        self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[DUAL],
            start_at=self.at+timedelta(hours=4), end_at=self.at+timedelta(hours=5), min_memory_gb='8')
        self.expected_reservations=2
        self.assertEqual(self.activate(plan).status, 409)
        activations=[]
        self.page.on('request', lambda req: activations.append(req.url) if req.url.endswith('/activate/') else None)
        self.page.reload(); self.open_plan(plan)
        expect(self.panel()).to_contain_text('RESERVATION_OVERLAP')
        expect(self.panel()).to_contain_text('19:00:00')
        expect(self.panel()).to_contain_text('20:00:00')
        self.assertEqual(activations, [])

    def test_committed_opinion_read_503_requires_refresh_before_explicit_resubmit(self):
        plan=self.create_plan(); self.change_account(MEMBER)
        expect(self.confirms().get_by_role('button', name='同意当前版本人调整')).to_be_enabled()
        with patch('devices.maintenance_views.read_plan', side_effect=DatabaseError('read failed after opinion commit')):
            with self.page.expect_response(f'**/api/maintenance/confirmations/{plan}/decision/') as received:
                self.confirms().get_by_role('button', name='同意当前版本人调整').click()
            self.assertEqual(received.value.status, 503)
            expect(self.confirms().get_by_role('alert')).to_contain_text('意见结果尚未确认')
            expect(self.confirms().get_by_role('button', name='同意当前版本人调整')).to_be_disabled()
        self.confirms().get_by_role('button', name='刷新本人确认').click()
        expect(self.confirms()).to_contain_text('本人意见：同意 · 意见序号 1')
        expect(self.confirms().get_by_role('button', name='不同意')).to_be_enabled()


    def test_visibility_unknown_survives_malformed_device_read_and_failed_original_recheck(self):
        plan = self.create_plan()
        self.panel().get_by_label('维护原因').fill('未知结果必须保留原编号')
        held = []
        def hold(route):
            reply=route.fetch(); held.append((route, reply, route.request.post_data_json))
        version_url=f'**/api/maintenance/plans/{plan}/versions/'
        self.page.route(version_url, hold, times=1)
        self.panel().get_by_role('button', name='保存新版并重新确认').click()
        for _ in range(100):
            if held: break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count), 2)
        self.page.route('**/api/devices/', lambda route: route.fulfill(status=200, json={'plans': []}))
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.panel().get_by_role('button', name='按原请求编号核对写入')).to_be_enabled()
        expect(self.panel().get_by_role('button', name='新建维护方案')).to_be_disabled()
        expect(self.panel().get_by_role('alert')).to_contain_text('写入结果尚未确认')
        try: held[0][0].fulfill(response=held[0][1])
        except Exception: pass
        self.page.unroute('**/api/devices/')
        retried = []
        def unavailable(route):
            reply = route.fetch(); retried.append(route.request.post_data_json)
            route.fulfill(status=503, json={'code': 'COORDINATION_UNAVAILABLE', 'message': '结果尚未确认，请核对原请求'})
        self.page.route(version_url, unavailable, times=1)
        self.panel().get_by_role('button', name='按原请求编号核对写入').click()
        expect(self.panel().get_by_role('alert')).to_contain_text('写入结果尚未确认')
        expect(self.panel().get_by_role('button', name='按原请求编号核对写入')).to_be_enabled()
        expect(self.panel().get_by_role('button', name='新建维护方案')).to_be_disabled()
        self.assertEqual(retried, [held[0][2]])
        with self.page.expect_response(version_url) as final:
            self.panel().get_by_role('button', name='按原请求编号核对写入').click()
        self.assertEqual(final.value.request.post_data_json, held[0][2])
        expect(self.panel().get_by_role('button', name=f'方案 {plan} · 第 2 版 · 挂起 · 待确认')).to_be_enabled()
        self.assertEqual(self.database(MaintenanceVersion.objects.filter(plan_id=plan).count), 2)
        self.observations.append({'original_committed_request': held[0][2], 'failed_recheck': retried, 'final_reconciliation': final.value.json()})


if __name__ == '__main__':
    run_browser_tests(BrowserMaintenanceCoordinationTests)
