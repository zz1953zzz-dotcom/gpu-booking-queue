"""3.5 production Vue in Chromium, real HTTP and committed isolated PostgreSQL."""
import json
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from playwright.sync_api import expect
from browser_application import BrowserApplicationHarness, MEMBER, DUAL, RECEIVED_TIME, run_browser_tests
from browser_search import search_form, set_filters, submit_search
from devices import claims, matching, waiting
from devices.models import (ClaimAllocation, ClaimHold, ClaimNotification, DeviceIssue, DeviceUse,
                           DeviceWait, Reservation, WaitCancellation, WaitCancelRequest)


class BrowserWaitCancellationTests(BrowserApplicationHarness):
    port = 43137

    def setUp(self):
        super().setUp()
        self.at = RECEIVED_TIME
        for module in ("claims", "matching", "waiting", "wait_cancellations", "views", "reservations", "uses"):
            self.enterContext(patch(f"devices.{module}.now", side_effect=lambda: self.at))
        ingress = claims.lock_ingress
        self.enterContext(patch("devices.claims.lock_ingress", side_effect=lambda allocation_id, **kwargs:
            ingress(allocation_id, received_at=self.at)))
        self.waiting = self.database(DeviceWait.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            registered_at=self.at-timedelta(minutes=2), sequence=1, duration_minutes=30)
        self.allocation = None
        self.login(MEMBER)
        self.panel = self.page.get_by_role("region", name="我的等待", exact=True)
        expect(self.panel.get_by_text(f"等待 #{self.waiting.pk} · 等待中", exact=True)).to_be_visible()
        self.url = f"**/api/waits/{self.waiting.pk}/cancel/"

    def evidence(self, **extra):
        destination = Path(os.environ["STORY35_EVIDENCE_DIR"])
        destination.mkdir(parents=True, exist_ok=True)
        snapshot = self.database(lambda: {model.__name__: list(model.objects.order_by("pk").values()) for model in (
            DeviceWait, ClaimAllocation, ClaimHold, ClaimNotification, DeviceUse, WaitCancellation, WaitCancelRequest)})
        snapshot.update(extra, chromium=self.page.context.browser.version)
        (destination/f"{self._testMethodName}.json").write_text(json.dumps(snapshot, ensure_ascii=False,
            default=str, indent=2), encoding="utf-8")
        self.page.screenshot(path=str(destination/f"{self._testMethodName}.png"), full_page=True)

    def refresh(self):
        with self.page.expect_response("**/api/waits/"):
            self.panel.get_by_role("button", name="刷新等待记录", exact=True).click()

    def publish(self, processing=False):
        self.database(claims._rematch, self.card.pk)
        self.allocation = self.database(ClaimAllocation.objects.get, wait=self.waiting, active=True)
        self.expected_holds += 1
        if processing:
            self.database(claims.receive_claim, self.allocation.pk, account_id=self.accounts[MEMBER])
        self.refresh()
        expect(self.panel.get_by_text(f"等待 #{self.waiting.pk} · {'领取处理中' if processing else '待领取'}", exact=True)).to_be_visible()

    def prepare(self):
        self.panel.get_by_role("button", name=f"取消等待 #{self.waiting.pk}", exact=True).click()
        return self.page.get_by_role("region", name="确认取消等待", exact=True)

    def confirm_cancel(self):
        confirmation = self.prepare()
        with self.page.expect_response(self.url) as response:
            confirmation.get_by_role("button", name="确认取消等待", exact=True).click()
        return response.value

    def cancelled(self):
        expect(self.panel.get_by_text(f"等待 #{self.waiting.pk} · 已取消", exact=True)).to_be_visible()
        self.assertEqual(self.database(DeviceWait.objects.get, pk=self.waiting.pk).status, "CANCELLED")
        self.assertEqual(self.database(WaitCancellation.objects.filter(wait=self.waiting).count), 1)
        self.assertEqual(self.database(DeviceUse.objects.count), 0)

    def test_waiting_explicit_confirm_or_keep_and_success_refreshes_search_inputs(self):
        self.clock.return_value = self.at
        set_filters(self.page, "19", "35")
        submit_search(self.page)
        confirmation = self.prepare()
        self.assertEqual(self.database(WaitCancelRequest.objects.count), 0)
        confirmation.get_by_role("button", name="保留等待", exact=True).click()
        self.assertEqual(self.database(WaitCancellation.objects.count), 0)
        with self.page.expect_response("**/api/devices/search/**"):
            reply = self.confirm_cancel()
        self.assertEqual(reply.status, 200, reply.text())
        self.cancelled()
        expect(search_form(self.page).get_by_label("最低总显存（GB）", exact=True)).to_have_value("19")
        expect(search_form(self.page).get_by_label("预计使用时长（分钟）", exact=True)).to_have_value("35")
        self.evidence(result=reply.json(), explicit_confirmation=True)

    def test_affected_without_metadata_can_cancel(self):
        self.database(DeviceWait.objects.filter(pk=self.waiting.pk).update, status="AFFECTED",
            registered_at=None, sequence=None, duration_minutes=None)
        self.refresh()
        expect(self.panel.get_by_text(f"等待 #{self.waiting.pk} · 受影响", exact=True)).to_be_visible()
        reply = self.confirm_cancel()
        self.assertEqual(reply.status, 200, reply.text())
        self.cancelled()
        self.evidence(result=reply.json(), metadata=None)

    def test_ready_cancel_preserves_join_and_claim_recovery_caches(self):
        self.publish()
        snapshot = self.database(lambda: waiting.allocation_data(ClaimAllocation.objects.select_related(
            "wait__device__server", "hold", "notification").get(pk=self.allocation.pk)))
        join_id = str(uuid4())
        join_key = f'gpu:wait-request:{self.accounts[MEMBER]}:{join_id}'
        claim_key = f'gpu:claim-allocation:{self.accounts[MEMBER]}:{self.allocation.pk}'
        data = {join_key: json.dumps({"request_id": join_id, "device_id": self.card.pk, "duration_minutes": "30"}),
                claim_key: json.dumps({"account_id": self.accounts[MEMBER], "allocation": snapshot})}
        self.page.evaluate("data => Object.entries(data).forEach(([key,value]) => localStorage.setItem(key,value))", data)
        reply = self.confirm_cancel()
        self.assertEqual(reply.status, 200, reply.text())
        self.cancelled()
        self.assertEqual(self.page.evaluate("keys => Object.fromEntries(keys.map(key => [key,localStorage.getItem(key)]))", list(data)), data)
        self.evidence(result=reply.json(), independent_recovery_caches_preserved=True)

    def test_processing_cancel_closes_original_hold_and_no_use(self):
        self.publish(processing=True)
        reply = self.confirm_cancel()
        self.assertEqual(reply.status, 200, reply.text())
        self.cancelled()
        self.assertEqual(self.database(ClaimHold.objects.get, pk=self.allocation.hold_id).status, "CLOSED")
        self.assertEqual(self.database(claims.settle_claim, self.allocation.pk)[1]["outcome"], "CANCELLED")
        self.evidence(result=reply.json())

    def test_ready_missing_duration_can_cancel_without_enabling_claim(self):
        self.publish()
        self.database(DeviceWait.objects.filter(pk=self.waiting.pk).update,
            registered_at=None, sequence=None, duration_minutes=None)
        self.refresh()
        expect(self.panel.get_by_text(f"等待 #{self.waiting.pk} · 待领取", exact=True)).to_be_visible()
        self.panel.get_by_role("link", name=f"核对领取信息 · 分配 #{self.allocation.pk}", exact=True).click()
        expect(self.panel.get_by_role("alert")).to_contain_text("领取信息尚未核对")
        expect(self.panel.get_by_role("button", name="确认领取并登记开始", exact=True)).to_have_count(0)
        reply = self.confirm_cancel()
        self.assertEqual(reply.status, 200, reply.text())
        self.cancelled()
        self.evidence(result=reply.json(), missing_metadata_cancellable=True, claim_not_enabled=True)

    def lose_response(self):
        saved = {}
        def lost(route):
            response = route.fetch()
            saved["result"] = response.json()
            saved["payload"] = route.request.post_data_json
            route.abort()
        self.page.route(self.url, lost, times=1)
        self.prepare().get_by_role("button", name="确认取消等待", exact=True).click()
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        expect(recovery.get_by_role("alert")).to_contain_text("取消结果未知")
        self.assertEqual(self.database(WaitCancellation.objects.count), 1)
        return saved

    def test_lost_response_reload_queries_same_original_result(self):
        saved = self.lose_response()
        self.page.reload()
        self.panel = self.page.get_by_role("region", name="我的等待", exact=True)
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        recovery.get_by_role("button", name="查询原取消结果", exact=True).click()
        expect(recovery.get_by_role("status")).to_have_text(saved["result"]["message"])
        self.cancelled()
        self.assertIsNone(self.page.evaluate("key => localStorage.getItem(key)", f'gpu:wait-cancel:{self.accounts[MEMBER]}:{saved["payload"]["request_id"]}'))
        self.evidence(original=saved, reload_original_query=True)

    def test_lost_response_same_number_retry_preserves_original_time(self):
        saved = self.lose_response()
        self.at += timedelta(minutes=1)
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        with self.page.expect_response(self.url) as response:
            recovery.get_by_role("button", name="同号重试取消", exact=True).click()
        self.assertEqual(response.value.json(), saved["result"])
        self.cancelled()
        self.evidence(original=saved, same_number_retry=True)

    def test_unknown_not_found_keeps_original_number_for_same_target_retry(self):
        sent = []
        def unavailable(route):
            sent.append(route.request.post_data_json)
            route.fulfill(status=503, json={"code": "TEMPORARY_FAILURE", "message": "暂未确认"})
        self.page.route(self.url, unavailable, times=1)
        self.confirm_cancel()
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        expect(recovery.get_by_role("alert")).to_contain_text("取消结果未知")
        recovery.get_by_role("button", name="查询原取消结果", exact=True).click()
        expect(recovery.get_by_role("alert")).to_contain_text("未找到原取消请求，结果仍未知")
        self.assertEqual(self.database(WaitCancelRequest.objects.count), 0)
        with self.page.expect_response(self.url) as response:
            recovery.get_by_role("button", name="同号重试取消", exact=True).click()
        self.assertEqual(response.value.request.post_data_json, sent[0])
        self.cancelled()
        self.evidence(first_unknown_payload=sent[0], retried=response.value.json())

    def test_damaged_other_account_cache_is_hidden_and_own_damaged_cache_retained(self):
        own_key = f'gpu:wait-cancel:{self.accounts[MEMBER]}:{uuid4()}'
        other_key = f'gpu:wait-cancel:{self.accounts[DUAL]}:{uuid4()}'
        self.page.evaluate("keys => keys.forEach(key => localStorage.setItem(key,'damaged-original'))", [own_key, other_key])
        self.page.reload()
        self.panel = self.page.get_by_role("region", name="我的等待", exact=True)
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        expect(recovery.get_by_role("alert")).to_have_text("部分原取消记录已损坏，原内容已保留；请核对原编号。")
        self.assertEqual(self.page.evaluate("keys => keys.map(key => localStorage.getItem(key))", [own_key, other_key]), ["damaged-original"]*2)
        expect(recovery.get_by_role("button", name="同号重试取消", exact=True)).to_have_count(0)
        self.evidence(damaged_cache_retained=True, cross_account_hidden=True)

    def test_damaged_cancel_receipt_stays_unknown_until_original_query(self):
        saved = {}
        def damaged(route):
            response = route.fetch()
            saved["result"] = response.json()
            payload = response.json()
            payload["wait_id"] += 1
            route.fulfill(status=200, json=payload)
        self.page.route(self.url, damaged, times=1)
        self.confirm_cancel()
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        expect(recovery.get_by_role("alert")).to_contain_text("取消结果未知")
        expect(recovery.get_by_role("status")).to_have_count(0)
        recovery.get_by_role("button", name="查询原取消结果", exact=True).click()
        expect(recovery.get_by_role("status")).to_have_text("已取消等待")
        self.cancelled()
        self.evidence(original=saved, damaged_response_rejected=True)

    def test_storage_failure_prevents_cancel_post_and_preserves_target(self):
        observed = []
        self.page.on("request", lambda request: observed.append(request) if request.url.endswith(f"/api/waits/{self.waiting.pk}/cancel/") else None)
        self.page.evaluate("""() => { const original=Storage.prototype.setItem; Storage.prototype.setItem=function(k,v) {
            if(k.startsWith('gpu:wait-cancel:')) throw new Error('storage unavailable'); return original.call(this,k,v) } }""")
        confirmation = self.prepare()
        confirmation.get_by_role("button", name="确认取消等待", exact=True).click()
        expect(self.panel.get_by_role("alert")).to_contain_text("无法保存原取消编号和目标")
        self.assertEqual(observed, [])
        self.assertEqual(self.database(WaitCancellation.objects.count), 0)
        expect(confirmation).to_be_visible()
        self.evidence(storage_failure_no_post=True)

    def test_stale_no_allocation_confirmation_cannot_cancel_new_offer(self):
        confirmation = self.prepare()
        self.database(claims._rematch, self.card.pk)
        self.expected_holds = 1
        allocation = self.database(ClaimAllocation.objects.get, wait=self.waiting)
        with self.page.expect_response(self.url) as response:
            confirmation.get_by_role("button", name="确认取消等待", exact=True).click()
        self.assertEqual(response.value.status, 409)
        self.assertEqual(response.value.json()["code"], "WAIT_CANCEL_STALE")
        expect(self.panel.get_by_text("等待或分配快照已变化", exact=False)).to_be_visible()
        self.assertTrue(self.database(ClaimAllocation.objects.get, pk=allocation.pk).active)
        self.evidence(result=response.value.json(), new_allocation_unchanged=True)

    def test_claim_wins_cancel_feedback_refreshes_current_use_release(self):
        self.publish()
        confirmation = self.prepare()
        self.database(claims.submit_claim, self.allocation.pk, account_id=self.accounts[MEMBER])
        self.expected_usages = 1
        with self.page.expect_response(self.url) as response:
            confirmation.get_by_role("button", name="确认取消等待", exact=True).click()
        self.assertEqual(response.value.status, 409)
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        expect(recovery.get_by_role("status")).to_contain_text("通过『结束使用』登记释放")
        expect(self.page.get_by_role("region", name="我的用卡", exact=True).get_by_role("button", name="登记释放", exact=True)).to_be_visible()
        self.evidence(result=response.value.json(), current_usage_refreshed=True)

    def test_expiry_and_processing_timeout_show_different_quota_outcomes(self):
        self.publish()
        self.at = self.allocation.expires_at
        self.database(matching.scan_matching)
        self.refresh()
        expect(self.panel.get_by_text("领取超时，等待已结束，名额已释放；需要时请重新加入等待。", exact=True)).to_be_visible()
        expect(self.panel.get_by_text("本人当前未占等待名额。", exact=True)).to_be_visible()
        self.evidence(expiry_quota_released=True)

    def test_processing_timeout_preserves_original_order_and_shows_requeue(self):
        self.publish(processing=True)
        self.expected_reservations = 1
        self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[DUAL],
            start_at=self.at+timedelta(minutes=39), end_at=self.at+timedelta(hours=2))
        self.at += timedelta(seconds=30)
        self.database(matching.scan_matching)
        self.refresh()
        expect(self.panel.get_by_text("处理超时，已按原顺序恢复排队并保留名额；当前资格请以最新分配为准。", exact=True)).to_be_visible()
        expect(self.panel.get_by_text("本人已有等待占用名额。", exact=True)).to_be_visible()
        self.assertEqual(self.database(DeviceWait.objects.get, pk=self.waiting.pk).sequence, 1)
        self.evidence(processing_timeout_original_order=True)

    def test_late_old_account_cancel_response_cannot_restore_old_surface(self):
        held = []
        self.page.route(self.url, lambda route: held.append((route, route.fetch())))
        self.prepare().get_by_role("button", name="确认取消等待", exact=True).click()
        for _ in range(100):
            if held:
                break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        self.switch_account(DUAL)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        held[0][0].fulfill(response=held[0][1])
        expect(self.page.get_by_role("region", name="确认取消等待", exact=True)).to_have_count(0)
        expect(self.page.get_by_role("region", name="原取消请求核对", exact=True)).to_have_count(0)
        self.assertIsNotNone(self.page.evaluate("key => localStorage.getItem(key)", f'gpu:wait-cancel:{self.accounts[MEMBER]}:{held[0][1].json()["request_id"]}'))
        self.evidence(identity=DUAL, stale_response_ignored=True)

    def test_cancel_error_and_busy_feedback_updates_with_wait_polling_suspended(self):
        held_lists = []
        self.page.route("**/api/waits/", lambda route: held_lists.append(route))
        self.page.route(self.url, lambda route: route.fulfill(status=503,
            json={"code": "TEMPORARY_FAILURE", "message": "暂未确认"}), times=1)
        self.confirm_cancel()
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        expect(recovery.get_by_role("alert")).to_contain_text("取消结果未知")
        expect(recovery.get_by_role("button", name="同号重试取消", exact=True)).to_be_enabled()
        recovery.get_by_role("button", name="查询原取消结果", exact=True).click()
        expect(recovery.get_by_role("alert")).to_contain_text("未找到原取消请求，结果仍未知")
        expect(recovery.get_by_role("button", name="查询原取消结果", exact=True)).to_be_enabled()
        recovery.get_by_role("button", name="同号重试取消", exact=True).click()
        expect(recovery.get_by_role("status")).to_have_text("已取消等待")
        expect(recovery.get_by_role("button", name="同号重试取消", exact=True)).to_have_count(0)
        self.evidence(poll_responses_released=0, reactive_error_result_and_busy=True)

    def test_processing_timeout_then_cancel_describes_history_and_current_released_quota(self):
        self.publish(processing=True)
        self.expected_reservations = 1
        self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[DUAL],
            start_at=self.at+timedelta(minutes=39), end_at=self.at+timedelta(hours=2))
        self.at += timedelta(seconds=30)
        self.database(matching.scan_matching)
        original = self.database(ClaimAllocation.objects.get, pk=self.allocation.pk).result
        self.refresh()
        expect(self.panel.get_by_text("处理超时，已按原顺序恢复排队并保留名额；当前资格请以最新分配为准。", exact=True)).to_be_visible()
        reply = self.confirm_cancel()
        self.assertEqual(reply.status, 200, reply.text())
        self.cancelled()
        expect(self.panel.get_by_text("处理超时，已按原顺序恢复排队并保留名额；当前资格请以最新分配为准。", exact=True)).to_have_count(0)
        expect(self.panel.get_by_text("原分配处理超时，曾按原顺序恢复排队；当前等待已结束，名额已释放。", exact=True)).to_be_visible()
        expect(self.panel.get_by_text("本人当前未占等待名额。", exact=True)).to_be_visible()
        self.assertEqual(self.database(ClaimAllocation.objects.get, pk=self.allocation.pk).result, original)
        self.evidence(original_timeout=original, cancelled=reply.json(), history_preserved=True)

    def test_late_original_cancel_query_across_account_switch_keeps_original_cache(self):
        saved = self.lose_response()
        query_url = f'**/api/wait-cancel-requests/{saved["payload"]["request_id"]}/'
        held = []
        self.page.route(query_url, lambda route: held.append((route, route.fetch())))
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        recovery.get_by_role("button", name="查询原取消结果", exact=True).click()
        for _ in range(150):
            if held:
                break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        self.switch_account(DUAL)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        held[0][0].fulfill(response=held[0][1])
        expect(self.page.get_by_role("region", name="原取消请求核对", exact=True)).to_have_count(0)
        expect(self.page.get_by_text(f"等待 #{self.waiting.pk} · 已取消", exact=True)).to_have_count(0)
        key = f'gpu:wait-cancel:{self.accounts[MEMBER]}:{saved["payload"]["request_id"]}'
        self.assertIsNotNone(self.page.evaluate("key => localStorage.getItem(key)", key))
        self.evidence(original=saved, late_query=held[0][1].json(), switched_to=DUAL, original_cache_retained=True)

    def test_recovery_csrf_rejection_hides_until_identity_recheck_and_keeps_cache(self):
        saved = self.lose_response()
        held_identity = []
        self.page.route("**/api/auth/me/", lambda route: held_identity.append((route, route.fetch())))
        self.page.route(self.url, lambda route: route.fulfill(status=403,
            json={"code": "CSRF_FAILED", "message": "请求校验失败，请核对登录身份"}), times=1)
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        recovery.get_by_role("button", name="同号重试取消", exact=True).click()
        for _ in range(150):
            if held_identity:
                break
            self.page.wait_for_timeout(20)
        self.assertTrue(held_identity)
        expect(self.panel).to_be_hidden()
        expect(recovery).to_have_count(0)
        key = f'gpu:wait-cancel:{self.accounts[MEMBER]}:{saved["payload"]["request_id"]}'
        self.assertIsNotNone(self.page.evaluate("key => localStorage.getItem(key)", key))
        held_identity[0][0].fulfill(response=held_identity[0][1])
        self.page.unroute("**/api/auth/me/")
        expect(self.panel).to_be_visible()
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        expect(recovery.get_by_role("button", name="查询原取消结果", exact=True)).to_be_enabled()
        self.assertIsNotNone(self.page.evaluate("key => localStorage.getItem(key)", key))
        self.evidence(original=saved, csrf_rejection_hidden=True, identity_rechecked=MEMBER, cache_retained=True)

    def assert_old_list_cannot_restore_cancelled_wait(self, ready=False):
        if ready:
            self.publish()
        held = []
        self.page.route("**/api/waits/", lambda route: held.append((route, route.fetch())))
        self.panel.get_by_role("button", name="刷新等待记录", exact=True).click()
        for _ in range(150):
            if held: break
            self.page.wait_for_timeout(20)
        self.assertTrue(held)
        self.assertEqual(held[0][1].json()["waits"][0]["status"], "READY" if ready else "WAITING")
        reply = self.confirm_cancel()
        self.assertEqual(reply.status, 200, reply.text())
        held[0][0].fulfill(response=held[0][1])
        for _ in range(150):
            if len(held) > 1: break
            self.page.wait_for_timeout(20)
        self.assertGreater(len(held), 1)
        expect(self.panel.get_by_text("本人已有等待占用名额。", exact=True)).to_have_count(0)
        expect(self.panel.get_by_role("button", name=f"取消等待 #{self.waiting.pk}", exact=True)).to_have_count(0)
        expect(self.panel.get_by_role("link", name="核对领取信息", exact=False)).to_have_count(0)
        self.assertEqual(held[1][1].json()["waits"][0]["status"], "CANCELLED")
        held[1][0].fulfill(response=held[1][1])
        self.cancelled()
        expect(self.panel.get_by_text("本人当前未占等待名额。", exact=True)).to_be_visible()
        self.evidence(original_snapshot=held[0][1].json(), fresh_snapshot=held[1][1].json(), stale_list_rejected=True)

    def test_old_waiting_list_across_cancel_cannot_restore_quota(self):
        self.assert_old_list_cannot_restore_cancelled_wait()

    def test_old_ready_list_across_cancel_cannot_restore_quota_or_claim(self):
        self.assert_old_list_cannot_restore_cancelled_wait(ready=True)

    def test_explicit_refusal_messages_keep_original_cancel_number_and_cache(self):
        for code, status, message in [
            ("INVALID_INPUT", 400, "原等待快照字段无效"),
            ("WAIT_NOT_FOUND", 404, "找不到此等待"),
            ("WAIT_CANCEL_REQUEST_ID_REUSED", 409, "原取消请求编号已绑定其他目标或参数"),
        ]:
            with self.subTest(code=code):
                sent = []
                def refused(route):
                    sent.append(route.request.post_data_json)
                    route.fulfill(status=status, json={"code": code, "message": message})
                self.page.route(self.url, refused, times=1)
                if code == "INVALID_INPUT":
                    self.confirm_cancel()
                else:
                    self.page.get_by_role("region", name="原取消请求核对", exact=True).get_by_role(
                        "button", name="同号重试取消", exact=True).click()
                recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
                expect(recovery.get_by_role("alert")).to_have_text(message)
                expect(recovery.get_by_role("status")).to_have_count(0)
                key = f'gpu:wait-cancel:{self.accounts[MEMBER]}:{sent[0]["request_id"]}'
                stored = self.page.evaluate("key => JSON.parse(localStorage.getItem(key))", key)
                self.assertEqual(stored["request_id"], sent[0]["request_id"])
                if code == "INVALID_INPUT":
                    original_id = sent[0]["request_id"]
                self.assertEqual(sent[0]["request_id"], original_id)
                self.assertEqual(self.database(WaitCancellation.objects.count), 0)
        self.evidence(original_request_id=original_id, refusals_preserved=True, cancellation_confirmed=False)

    def test_keyboard_confirmation_focus_return_and_original_decision_time(self):
        button = self.panel.get_by_role("button", name=f"取消等待 #{self.waiting.pk}", exact=True)
        button.focus()
        self.page.keyboard.press("Enter")
        confirmation = self.page.get_by_role("region", name="确认取消等待", exact=True)
        expect(confirmation.get_by_role("heading", name=f"确认取消等待 #{self.waiting.pk}", exact=True)).to_be_focused()
        self.page.keyboard.press("Escape")
        expect(button).to_be_focused()
        self.page.keyboard.press("Enter")
        self.page.keyboard.press("Tab")
        expect(confirmation.get_by_role("button", name="确认取消等待", exact=True)).to_be_focused()
        with self.page.expect_response(self.url) as response:
            self.page.keyboard.press("Enter")
        expect(self.panel.get_by_role("button", name="刷新等待记录", exact=True)).to_be_focused()
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        expect(recovery.get_by_text("原取消决定时刻（北京时间）：", exact=False)).to_be_visible()
        self.assertEqual(response.value.json()["decided_at"], self.at.isoformat())
        self.cancelled()
        original_time = response.value.json()["decided_at"]
        self.at += timedelta(minutes=2)
        self.refresh()
        displayed_time = self.page.evaluate("iso => new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', "
            "dateStyle:'medium',timeStyle:'medium'}).format(new Date(iso))", original_time)
        expect(recovery.get_by_text(f"原取消决定时刻（北京时间）：{displayed_time}", exact=True)).to_be_visible()
        self.evidence(result=response.value.json(), keyboard_focus_returned=True)

    def test_original_cancel_query_unknown_decision_time_remains_explicit(self):
        saved = self.lose_response()
        def unknown_original(route):
            record = route.fetch().json()
            record["result"]["decided_at"] = None
            record["result"]["message"] = "历史等待已取消，原取消时刻未知"
            route.fulfill(status=200, json=record)
        self.page.route(f'**/api/wait-cancel-requests/{saved["payload"]["request_id"]}/', unknown_original, times=1)
        recovery = self.page.get_by_role("region", name="原取消请求核对", exact=True)
        recovery.get_by_role("button", name="查询原取消结果", exact=True).click()
        expect(recovery.get_by_text("原取消决定时刻（北京时间）：原时刻未知，待确认", exact=True)).to_be_visible()
        self.evidence(original_clock_unknown=True, invented_timestamp=False)


if __name__ == "__main__":
    run_browser_tests(BrowserWaitCancellationTests)
