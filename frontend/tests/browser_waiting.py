"""3.1: built Vue pages, Chromium, actual HTTP and isolated committed PostgreSQL."""
import json
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from playwright.sync_api import expect
from browser_application import (APPLICATION_URL, DUAL, MEMBER, QUERY_TIME, RECEIVED_TIME,
                                 BrowserApplicationHarness, run_browser_tests)
from browser_search import set_filters, submit_search
from django.test import override_settings
from devices.models import DeviceIssue, DeviceUse, DeviceWait, Notification, ScheduledApplication, WaitRequest


WAIT_URL = "**/api/waits/"


class BrowserWaitingTests(BrowserApplicationHarness):
    port = 43132

    def setUp(self):
        super().setUp()
        self.enterContext(patch("devices.views.now", return_value=RECEIVED_TIME))
        self.enterContext(patch("devices.reservations.now", return_value=RECEIVED_TIME))
        self.enterContext(patch("devices.waiting.now", return_value=RECEIVED_TIME))
        self.database(DeviceUse.objects.create, device=self.card, user_id=self.accounts[DUAL],
            start_at=QUERY_TIME - timedelta(hours=1), end_at=QUERY_TIME + timedelta(hours=1))
        self.expected_usages = 1

    def route_next_wait_write(self, handler):
        # 自动列表GET不能消费模拟“下一笔POST丢响应/损坏”的一次性故障。
        used = False
        def dispatch(route):
            nonlocal used
            if route.request.method != "POST" or used:
                route.fallback()
                return
            used = True
            handler(route)
        self.page.route(WAIT_URL, dispatch)

    def panel(self, page=None):
        return (page or self.page).get_by_role("region", name="我的等待", exact=True)

    def cache(self, page=None):
        return (page or self.page).evaluate("Object.entries(localStorage).filter(([key]) => key.startsWith('gpu:wait-request:'))")

    def open_wait(self, account=MEMBER, recovered=False):
        self.login(account)
        set_filters(self.page, "16", "90")
        submit_search(self.page)
        form = self.open_application("立即使用", risk=True)
        if recovered:
            def drop(route):
                route.fetch()
                route.abort("failed")
            self.page.route(APPLICATION_URL, drop, times=1)
            form.get_by_role("button", name="提交申请", exact=True).click()
            expect(form.get_by_text("结果还没确认", exact=True)).to_be_visible()
            recovery = self.page.get_by_role("region", name="原申请查询与重试")
            recovery.get_by_role("button", name="查询原申请", exact=True).click()
            expect(recovery.get_by_text("原结果：", exact=False)).to_be_visible()
            surface = recovery
        else:
            self.submit_application(form, status=409)
            surface = form
        surface.get_by_role("button", name="查看等待选项", exact=True).click()
        waiting = surface.get_by_role("region", name="确认加入等待", exact=True)
        expect(waiting.get_by_role("button", name="确认加入等待", exact=True)).to_be_enabled()
        return waiting

    def confirm(self, form, status=201):
        with self.page.expect_response(lambda response: response.request.method == 'POST' and response.url.endswith('/api/waits/')) as response:
            form.get_by_role("button", name="确认加入等待", exact=True).click()
        self.assertEqual(response.value.status, status, response.value.text())
        return response.value.json()

    def lose_response(self):
        form = self.open_wait()
        saved = {}
        def drop(route):
            saved["payload"] = route.request.post_data_json
            reply = route.fetch()
            saved["result"] = reply.json()
            route.abort("failed")
        self.route_next_wait_write(drop)
        form.get_by_role("button", name="确认加入等待", exact=True).click()
        expect(form.get_by_role("alert")).to_contain_text("等待结果还没确认")
        self.assertEqual(len(self.cache()), 1)
        return form, saved

    def evidence(self, **extra):
        snapshot = self.database(lambda: {"waits": list(DeviceWait.objects.values()), "receipts": list(WaitRequest.objects.values()),
            "uses": list(DeviceUse.objects.values()), "notifications": list(Notification.objects.values())})
        snapshot.update(extra, cache=self.cache(), chromium=self.page.context.browser.version)
        destination = Path(os.environ["STORY31_EVIDENCE_DIR"])
        destination.mkdir(parents=True, exist_ok=True)
        (destination / f"{self._testMethodName}.json").write_text(json.dumps(snapshot, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
        self.page.screenshot(path=str(destination / f"{self._testMethodName}.png"), full_page=True)
        print("STORY31_BROWSER " + json.dumps({"case": self._testMethodName, **extra}, default=str), flush=True)

    def test_open_is_readonly_confirm_updates_list_and_card_count(self):
        """AC01/02/10/11: both page intent and persistent state."""
        posts = []
        self.page.on("request", lambda request: posts.append(request.post_data_json)
                     if request.url.endswith("/api/waits/") and request.method == "POST" else None)
        form = self.open_wait()
        expect(form.get_by_label("等待使用时长（分钟，1–480）")).to_have_value("90")
        self.assertEqual(posts, [])
        self.assertEqual(self.database(DeviceWait.objects.count), 0)
        result = self.confirm(form)
        expect(form.get_by_role("status")).to_have_text("已加入等待")
        expect(self.panel().get_by_text(f"等待 #{result['wait']['id']} · 等待中", exact=True)).to_be_visible()
        expect(self.page.locator(f'[data-device-id="{self.card.pk}"]').get_by_text("1 人", exact=True)).to_be_visible()
        self.assertEqual(len(posts), 1)
        self.assertEqual(self.cache(), [])
        self.assertEqual(result["wait"]["duration_minutes"], 90)
        self.assertEqual(self.database(Notification.objects.count), 0)
        self.evidence(ac=[1, 2, 10, 11], result=result)

    def test_invalid_boundaries_preserve_input_then_accept_one_minute(self):
        """AC03/13/14: invalid first input stays editable without caching or dispatch."""
        form = self.open_wait()
        for duration in ("0", "481"):
            form.get_by_label("等待使用时长（分钟，1–480）").fill(duration)
            form.get_by_role("button", name="确认加入等待", exact=True).click()
            expect(form.get_by_role("alert")).to_contain_text("1–480")
            expect(form.get_by_label("等待使用时长（分钟，1–480）")).to_have_value(duration)
            error_id = form.get_by_role("alert").get_attribute("id")
            self.assertTrue(error_id)
            expect(form.get_by_label("等待使用时长（分钟，1–480）")).to_have_attribute("aria-describedby", error_id)
            self.assertEqual(self.database(DeviceWait.objects.count), 0)
            self.assertEqual(self.cache(), [])
        form.get_by_label("等待使用时长（分钟，1–480）").fill("1")
        result = self.confirm(form)
        expect(form.get_by_role("status")).to_have_text("已加入等待")
        self.assertEqual(result["wait"]["duration_minutes"], 1)
        self.evidence(ac=[3, 13, 14], result=result)

    def test_dual_account_can_change_duration_to_480(self):
        """AC12 and member+administrator role."""
        form = self.open_wait(account=DUAL)
        form.get_by_label("等待使用时长（分钟，1–480）").fill("480")
        result = self.confirm(form)
        self.assertEqual(result["wait"]["duration_minutes"], 480)
        self.evidence(ac=[12], result=result)

    def test_late_maintenance_and_fault_preserve_90_and_new_attempt_gets_new_uuid(self):
        """AC06/07/15: active issue is committed after form opens."""
        form = self.open_wait()
        results = []
        for kind, text in (("MAINTENANCE", "维护"), ("FAULT", "设备故障")):
            self.database(DeviceIssue.objects.create, device=self.card, kind=kind, start_at=RECEIVED_TIME,
                end_at=RECEIVED_TIME + timedelta(hours=1) if kind == "MAINTENANCE" else None, detail="新提交设备原因")
            with self.page.expect_response(lambda response: response.request.method == 'POST' and response.url.endswith('/api/waits/')) as response:
                form.get_by_role("button", name="确认加入等待" if not results else "重新确认加入等待（新申请）", exact=True).click()
            result = response.value.json()
            self.assertEqual((response.value.status, result["reason_code"]), (409, kind))
            expect(form.get_by_role("status")).to_contain_text(text)
            expect(form.get_by_label("等待使用时长（分钟，1–480）")).to_have_value("90")
            expect(form.get_by_text("登记原因：新提交设备原因", exact=True)).to_be_visible()
            self.assertEqual(self.database(DeviceWait.objects.count), 0)
            self.database(DeviceIssue.objects.filter(device=self.card).delete)
            results.append(result)
        self.assertNotEqual(results[0]["request_id"], results[1]["request_id"])
        self.evidence(ac=[6, 7, 15], results=results)

    def test_recovered_application_rejection_allows_explicit_wait(self):
        form = self.open_wait(recovered=True)
        self.assertEqual(self.database(DeviceWait.objects.count), 0)
        result = self.confirm(form)
        expect(self.panel().get_by_text(f"等待 #{result['wait']['id']} · 等待中", exact=True)).to_be_visible()
        self.evidence(recovered_result=result)

    def test_lost_success_refresh_retry_uses_original_receipt_and_current_list(self):
        form, saved = self.lose_response()
        self.database(DeviceWait.objects.filter(pk=saved["result"]["wait"]["id"]).update, status="CANCELLED")
        self.page.reload()
        panel = self.panel()
        panel.get_by_role("button", name="原编号重试等待", exact=True).click()
        expect(panel.get_by_text("原结果：已加入等待", exact=True)).to_be_visible()
        expect(panel.get_by_text(f"等待 #{saved['result']['wait']['id']} · 已取消", exact=True)).to_be_visible()
        expect(panel.get_by_text(f"原登记确认：等待 #{saved['result']['wait']['id']} · 顺序 {saved['result']['wait']['sequence']}", exact=True)).to_be_visible()
        self.assertEqual(self.cache(), [])
        self.assertEqual(self.database(DeviceWait.objects.count), 1)
        self.assertEqual(self.database(WaitRequest.objects.get, request_id=saved["payload"]["request_id"]).result, saved["result"])
        self.evidence(original=saved)

    def test_unsent_drop_404_keeps_number_then_original_post_creates_once(self):
        form = self.open_wait()
        saved = {}
        def drop(route):
            saved["payload"] = route.request.post_data_json
            route.abort("failed")
        self.route_next_wait_write(drop)
        form.get_by_role("button", name="确认加入等待", exact=True).click()
        expect(form.get_by_role("alert")).to_contain_text("等待结果还没确认")
        panel = self.panel()
        panel.get_by_role("button", name="查询原等待请求", exact=True).click()
        expect(panel.get_by_role("alert")).to_contain_text("未找到原等待回执")
        self.assertEqual(json.loads(self.cache()[0][1]), saved["payload"])
        with self.page.expect_response(lambda response: response.request.method == 'POST' and response.url.endswith('/api/waits/')) as response:
            panel.get_by_role("button", name="原编号重试等待", exact=True).click()
        self.assertEqual(response.value.request.post_data_json, saved["payload"])
        expect(form.get_by_role("status")).to_have_text("已加入等待")
        self.assertEqual(self.database(DeviceWait.objects.count), 1)
        self.evidence(original=saved, result=response.value.json())

    def test_corrupted_query_and_retry_time_sequence_keep_original_cache(self):
        form, saved = self.lose_response()
        query_url = f"**/api/wait-requests/{saved['payload']['request_id']}/"
        def bad_query(route):
            reply = route.fetch()
            body = reply.json()
            body["original_payload"]["duration_minutes"] = "91"
            route.fulfill(response=reply, json=body)
        self.page.route(query_url, bad_query, times=1)
        self.panel().get_by_role("button", name="查询原等待请求", exact=True).click()
        expect(self.panel().get_by_role("alert")).to_contain_text("原等待回执尚未核对")
        self.assertEqual(len(self.cache()), 1)
        for field, value in (("sequence", saved["result"]["wait"]["sequence"] + 1),
                             ("registered_at", (RECEIVED_TIME + timedelta(seconds=1)).isoformat())):
            def bad_retry(route):
                reply = route.fetch()
                body = reply.json()
                body["wait"][field] = value
                route.fulfill(response=reply, json=body)
            self.route_next_wait_write(bad_retry)
            self.panel().get_by_role("button", name="原编号重试等待", exact=True).click()
            expect(self.panel().get_by_role("alert")).to_contain_text("等待结果还没确认")
            self.assertEqual(len(self.cache()), 1)
        self.panel().get_by_role("button", name="查询原等待请求", exact=True).click()
        expect(form.get_by_role("status")).to_have_text("已加入等待")
        self.assertEqual(self.cache(), [])
        self.evidence(original=saved)

    def test_storage_failure_keeps_editable_input_and_sends_zero_posts(self):
        form = self.open_wait()
        posts = []
        self.page.on("request", lambda request: posts.append(request)
                     if request.url.endswith("/api/waits/") and request.method == "POST" else None)
        self.page.evaluate("""() => {
          window.nativeWaitSet = Storage.prototype.setItem
          Storage.prototype.setItem = function(key, value) {
            if (key.startsWith('gpu:wait-request:')) throw new Error('storage unavailable')
            return window.nativeWaitSet.call(this, key, value)
          }
        }""")
        form.get_by_role("button", name="确认加入等待", exact=True).click()
        expect(form.get_by_role("alert")).to_contain_text("无法保存等待请求编号")
        expect(form.get_by_label("等待使用时长（分钟，1–480）")).to_be_enabled()
        self.assertEqual(posts, [])
        self.assertEqual(self.cache(), [])
        self.page.evaluate("() => { Storage.prototype.setItem = window.nativeWaitSet }")
        form.get_by_label("等待使用时长（分钟，1–480）").fill("100")
        result = self.confirm(form)
        self.assertEqual(result["wait"]["duration_minutes"], 100)
        self.evidence(result=result, posts=len(posts))

    def test_other_tab_settles_compact_unknown_and_refreshes_current_fact(self):
        form, saved = self.lose_response()
        self.database(DeviceWait.objects.filter(pk=saved["result"]["wait"]["id"]).update, status="CANCELLED")
        second = self.page.context.new_page()
        second.goto(self.live_server_url)
        self.panel(second).get_by_role("button", name="查询原等待请求", exact=True).click()
        expect(form.get_by_role("status")).to_have_text("已加入等待")
        expect(form.get_by_role("alert")).to_have_count(0)
        expect(self.panel().get_by_text(f"等待 #{saved['result']['wait']['id']} · 已取消", exact=True)).to_be_visible()
        self.assertEqual(self.cache(), [])
        self.evidence(original=saved)
        second.close()

    def test_other_tab_settlement_while_original_query_busy_reconciles(self):
        form, saved = self.lose_response()
        held = []
        url = f"**/api/wait-requests/{saved['payload']['request_id']}/"
        self.page.route(url, lambda route: held.append((route, route.fetch())), times=1)
        self.panel().get_by_role("button", name="查询原等待请求", exact=True).click()
        for _ in range(100):
            if held: break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        second = self.page.context.new_page()
        second.goto(self.live_server_url)
        self.panel(second).get_by_role("button", name="查询原等待请求", exact=True).click()
        expect(self.panel(second).get_by_text("原结果：已加入等待", exact=True)).to_be_visible()
        held[0][0].fulfill(response=held[0][1])
        expect(form.get_by_role("status")).to_have_text("已加入等待")
        expect(self.panel().get_by_text("原结果：已加入等待", exact=True)).to_be_visible()
        self.assertEqual(self.cache(), [])
        self.evidence(original=saved)
        second.close()

    def test_failed_auto_card_refresh_withdraws_stale_result_and_allows_retry(self):
        form = self.open_wait()
        self.page.route("**/api/devices/search/**", lambda route: route.abort("failed"), times=1)
        result = self.confirm(form)
        search = self.page.get_by_role("form", name="按时段和显存查卡", exact=True)
        expect(search.get_by_role("alert")).to_contain_text("网络连接失败")
        expect(self.page.locator('.search-panel [data-device-id]')).to_have_count(0)
        expect(search.get_by_label("预计使用时长（分钟）", exact=True)).to_have_value("90")
        expect(self.panel().get_by_text(f"等待 #{result['wait']['id']} · 等待中", exact=True)).to_be_visible()
        search.get_by_role("button", name="重试查卡", exact=True).click()
        expect(self.page.locator(f'[data-device-id="{self.card.pk}"]').get_by_text("1 人", exact=True)).to_be_visible()
        self.evidence(result=result)

    def test_other_tab_settlement_during_identity_pending_is_reconciled(self):
        form, saved = self.lose_response()
        held = []
        self.page.route("**/api/auth/me/", lambda route: held.append((route, route.fetch())), times=1)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        for _ in range(100):
            if held: break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        expect(self.panel()).to_be_hidden()
        second = self.page.context.new_page()
        second.goto(self.live_server_url)
        self.panel(second).get_by_role("button", name="查询原等待请求", exact=True).click()
        expect(self.panel(second).get_by_text("原结果：已加入等待", exact=True)).to_be_visible()
        held[0][0].fulfill(response=held[0][1])
        expect(form.get_by_role("status")).to_have_text("已加入等待")
        expect(self.panel().get_by_text("原结果：已加入等待", exact=True)).to_be_visible()
        self.evidence(original=saved)
        second.close()

    def test_account_switch_ignores_late_success_and_preserves_owner_cache(self):
        form = self.open_wait()
        held = []
        self.route_next_wait_write(lambda route: held.append((route, route.fetch())))
        form.get_by_role("button", name="确认加入等待", exact=True).click()
        for _ in range(100):
            if held: break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        payload = held[0][0].request.post_data_json
        self.switch_account(DUAL)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        held[0][0].fulfill(response=held[0][1])
        expect(self.panel().get_by_text("暂无等待记录", exact=True)).to_be_visible()
        expect(self.panel().get_by_text(payload["request_id"], exact=False)).to_have_count(0)
        self.assertEqual(len(self.cache()), 1)
        self.switch_account(MEMBER)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.get_by_text(MEMBER, exact=True)).to_be_visible()
        self.panel().get_by_role("button", name="查询原等待请求", exact=True).click()
        expect(self.panel().get_by_text("原结果：已加入等待", exact=True)).to_be_visible()
        self.assertEqual(self.cache(), [])
        self.evidence(payload=payload)

    def test_review_enter_in_wait_duration_cannot_submit_available_gpu_application(self):
        """B1: clear the original blocker so accidental ancestor submission would create a use."""
        form = self.open_wait()
        self.database(DeviceUse.objects.filter(device=self.card).update, released_at=RECEIVED_TIME)
        before = self.database(lambda: {"applications": ScheduledApplication.objects.count(),
                                       "uses": DeviceUse.objects.count(), "waits": DeviceWait.objects.count()})
        posts = []
        self.page.on("request", lambda request: posts.append(request.url)
                     if request.method == "POST" and any(request.url.endswith(path) for path in ("/api/applications/", "/api/waits/")) else None)
        form.get_by_label("等待使用时长（分钟，1–480）").press("Enter")
        self.page.wait_for_timeout(100)
        self.assertEqual(posts, [])
        self.assertEqual(self.database(lambda: {"applications": ScheduledApplication.objects.count(),
            "uses": DeviceUse.objects.count(), "waits": DeviceWait.objects.count()}), before)
        button = form.get_by_role("button", name="确认加入等待", exact=True)
        button.focus()
        with self.page.expect_response(lambda response: response.request.method == 'POST' and response.url.endswith('/api/waits/')) as response:
            button.press("Enter")
        self.assertEqual(response.value.status, 201)
        expect(form.get_by_role("status")).to_have_text("已加入等待")
        self.assertEqual(len(posts), 1)
        self.assertTrue(posts[0].endswith("/api/waits/"))
        self.assertEqual(self.database(ScheduledApplication.objects.count), before["applications"])
        self.assertEqual(self.database(DeviceUse.objects.count), before["uses"])
        self.evidence(review=["B1"], before=before, posts=posts, result=response.value.json())

    def test_review_slow_initial_wait_list_and_failed_refresh_never_assert_unverified_quota(self):
        """B2/B3: only a completed current read can assert quota or an empty list."""
        held = []
        self.page.route(WAIT_URL, lambda route: held.append((route, route.fetch())), times=1)
        self.login(MEMBER)
        for _ in range(100):
            if held: break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        panel = self.panel()
        expect(panel.get_by_text("正在核对等待记录…", exact=True)).to_be_visible()
        for text in ("本人当前未占等待名额。", "本人已有等待占用名额。", "暂无等待记录"):
            expect(panel.get_by_text(text, exact=True)).to_have_count(0)
        held[0][0].fulfill(response=held[0][1])
        expect(panel.get_by_text("暂无等待记录", exact=True)).to_be_visible()
        record = self.database(DeviceWait.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            status="WAITING", registered_at=RECEIVED_TIME, sequence=1, duration_minutes=90)
        panel.get_by_role("button", name="刷新等待记录", exact=True).click()
        expect(panel.get_by_text(f"等待 #{record.pk} · 等待中", exact=True)).to_be_visible()
        expect(panel.get_by_text("本人已有等待占用名额。", exact=True)).to_be_visible()
        self.page.route(WAIT_URL, lambda route: route.abort("failed"), times=1)
        panel.get_by_role("button", name="刷新等待记录", exact=True).click()
        expect(panel.get_by_text("等待记录尚未核对，上次记录已隐藏，请重新刷新。", exact=True)).to_be_visible()
        expect(panel.locator('.wait-record')).to_have_count(0)
        for text in ("本人当前未占等待名额。", "本人已有等待占用名额。", "暂无等待记录"):
            expect(panel.get_by_text(text, exact=True)).to_have_count(0)
        self.evidence(review=["B2", "B3"], retained_record=record.pk)
        panel.get_by_role("button", name="刷新等待记录", exact=True).click()
        expect(panel.get_by_text(f"等待 #{record.pk} · 等待中", exact=True)).to_be_visible()

    def test_review_damaged_duration_cache_is_preserved_but_not_actionable(self):
        """B4: impossible cached input has a warning; valid unknown input remains recoverable."""
        form, saved = self.lose_response()
        damaged = []
        for duration in ("", "0", 0, "1.5", 1.5, "-1", None):
            data = {"request_id": str(uuid4()), "device_id": self.card.pk, "duration_minutes": duration}
            key = f"gpu:wait-request:{self.accounts[MEMBER]}:{data['request_id']}"
            self.page.evaluate("([key,data]) => localStorage.setItem(key,JSON.stringify(data))", [key, data])
            damaged.append([key, json.dumps(data, separators=(',', ':'))])
        self.page.reload()
        panel = self.panel()
        expect(panel.get_by_role("alert")).to_contain_text("部分等待原请求记录已损坏")
        expect(panel.get_by_role("button", name="查询原等待请求", exact=True)).to_have_count(1)
        expect(panel.get_by_role("button", name="原编号重试等待", exact=True)).to_have_count(1)
        panel.get_by_role("button", name="查询原等待请求", exact=True).click()
        expect(panel.get_by_text("原结果：已加入等待", exact=True)).to_be_visible()
        self.assertEqual(sorted(self.cache()), sorted(damaged))
        self.assertEqual(self.database(DeviceWait.objects.count), 1)
        self.evidence(review=["B4"], original=saved, damaged=damaged)

    def test_review_invalid_initial_cleanup_in_second_tab_creates_no_phantom_requests(self):
        """B5: first400 deletes invalid local input, never creates a recoverable phantom404."""
        form = self.open_wait()
        second = self.page.context.new_page()
        second.goto(self.live_server_url)
        panel = self.panel(second)
        expect(panel.get_by_text("暂无未确认等待请求", exact=True)).to_be_visible()
        queries = []
        second.on("request", lambda request: queries.append(request.url) if "/api/wait-requests/" in request.url else None)
        for duration in ("0", "481"):
            form.get_by_label("等待使用时长（分钟，1–480）").fill(duration)
            form.get_by_role("button", name="确认加入等待", exact=True).click()
            expect(form.get_by_role("alert")).to_contain_text("1–480")
            expect(panel.get_by_text("暂无未确认等待请求", exact=True)).to_be_visible()
            expect(panel.locator('.wait-request')).to_have_count(0)
            self.assertEqual(self.cache(), [])
            self.assertEqual(queries, [])
        # Valid accepted deletion still reconciles through the original UUID.
        form.get_by_label("等待使用时长（分钟，1–480）").fill("1")
        result = self.confirm(form)
        expect(panel.get_by_text("原结果：已加入等待", exact=True)).to_be_visible()
        self.assertTrue(queries)
        self.assertEqual(self.database(DeviceWait.objects.count), 1)
        self.evidence(review=["B5"], valid_result=result, second_tab_queries=queries)
        second.close()

    def test_review_overlapping_auto_refresh_latest_response_and_late_old_failure(self):
        """E1: older completion cannot suppress a later response or erase a newer result."""
        form = self.open_wait()
        result = self.confirm(form)
        card = self.page.locator(f'[data-device-id="{self.card.pk}"]')
        expect(card.get_by_text("1 人", exact=True)).to_be_visible()
        receipt = self.database(WaitRequest.objects.get, request_id=result["request_id"])
        detail = {"accountId": self.accounts[MEMBER], "data": receipt.original_payload, "result": receipt.result}
        self.page.evaluate("""() => {
          const nativeFetch = window.fetch
          window.searchSettlements = 0
          window.fetch = (url, options) => nativeFetch(url, options).finally(() => {
            if (url.startsWith('/api/devices/search/')) window.searchSettlements++
          })
        }""")
        held = []
        self.page.route("**/api/devices/search/**", lambda route: held.append((route, route.fetch())))
        def refresh(index):
            self.page.evaluate("detail => window.dispatchEvent(new CustomEvent('gpu-waits-settled',{detail}))", detail)
            for _ in range(100):
                if len(held) >= index: return
                self.page.wait_for_timeout(20)
            self.fail("Auto refresh did not reach controlled HTTP route")
        def fulfill(index, count, available=False):
            route, response = held[index]
            body = response.json()
            target = next(row for row in body["matches"] if row["id"] == self.card.pk)
            target["availability"]["waiting_count"] = count
            if available:
                target["availability"].update(status="NO_KNOWN_CONFLICT", label="未发现已登记冲突", reasons=[])
            route.fulfill(response=response, json=body)
        refresh(1)
        refresh(2)
        fulfill(0, 11)
        self.page.wait_for_function("window.searchSettlements >= 1")
        expect(card.get_by_text("1 人", exact=True)).to_be_visible()
        fulfill(1, 22, available=True)
        expect(card.get_by_text("22 人", exact=True)).to_be_visible()
        expect(card.locator('.availability-status')).to_have_text("未发现已登记冲突")
        refresh(3)
        refresh(4)
        fulfill(3, 33)
        expect(card.get_by_text("33 人", exact=True)).to_be_visible()
        held[2][0].abort("failed")
        self.page.wait_for_function("window.searchSettlements >= 4")
        expect(card.get_by_text("33 人", exact=True)).to_be_visible()
        expect(self.page.get_by_role("form", name="按时段和显存查卡").get_by_role("alert")).to_have_count(0)
        self.evidence(review=["E1"], controlled_counts=[11, 22, 33], original=result)

    def test_review_uncertain_clock_keeps_uuid_then_restored_original_retry_succeeds(self):
        """E3:503 creates no terminal receipt and never discards the original cached UUID."""
        self.database(DeviceWait.objects.create, device=self.card, user_id=self.accounts[DUAL], status="CANCELLED",
            registered_at=RECEIVED_TIME, sequence=7, duration_minutes=30)
        form = self.open_wait()
        with self.page.expect_response(lambda response: response.request.method == 'POST' and response.url.endswith('/api/waits/')) as response:
            form.get_by_role("button", name="确认加入等待", exact=True).click()
        self.assertEqual(response.value.status, 503)
        original = response.value.request.post_data_json
        expect(form.get_by_role("alert")).to_contain_text("服务器时间暂不能确认排队顺序")
        self.assertEqual(json.loads(self.cache()[0][1]), original)
        self.assertEqual(self.database(WaitRequest.objects.count), 0)
        self.assertEqual(self.database(DeviceWait.objects.count), 1)
        with patch("devices.waiting.now", return_value=RECEIVED_TIME - timedelta(seconds=1)):
            with self.page.expect_response(lambda response: response.request.method == 'POST' and response.url.endswith('/api/waits/')) as backwards:
                self.panel().get_by_role("button", name="原编号重试等待", exact=True).click()
            self.assertEqual(backwards.value.status, 503)
            expect(self.panel().get_by_role("alert")).to_contain_text("服务器时间暂不能确认排队顺序")
        self.assertEqual(backwards.value.request.post_data_json, original)
        self.assertEqual(self.database(WaitRequest.objects.count), 0)
        self.assertEqual(json.loads(self.cache()[0][1]), original)
        with patch("devices.waiting.now", return_value=RECEIVED_TIME + timedelta(microseconds=1)):
            with self.page.expect_response(lambda response: response.request.method == 'POST' and response.url.endswith('/api/waits/')) as restored:
                self.panel().get_by_role("button", name="原编号重试等待", exact=True).click()
            self.assertEqual(restored.value.status, 201)
            expect(form.get_by_role("status")).to_have_text("已加入等待")
        self.assertEqual(restored.value.request.post_data_json, original)
        self.assertEqual(self.cache(), [])
        with patch("devices.waiting.now", return_value=RECEIVED_TIME - timedelta(days=1)):
            csrf = self.page.context.request.get(f"{self.live_server_url}/api/auth/csrf/").json()["csrf_token"]
            replay = self.page.context.request.post(f"{self.live_server_url}/api/waits/", data=original,
                headers={"X-CSRFToken": csrf, "X-Application-Account": str(self.accounts[MEMBER])})
        self.assertEqual((replay.status, replay.json()), (201, restored.value.json()))
        self.assertEqual(self.database(DeviceWait.objects.count), 2)
        self.assertEqual(self.database(WaitRequest.objects.count), 1)
        self.evidence(review=["E3"], original=original, equal=response.value.json(), backwards=backwards.value.json(),
                      restored=restored.value.json(), replay=replay.json())

    def test_final_other_tab_verified_terminal_wins_over_held_original_abort(self):
        form = self.open_wait()
        held = []
        self.route_next_wait_write(lambda route: held.append((route, route.fetch())))
        form.get_by_role("button", name="确认加入等待", exact=True).click()
        for _ in range(100):
            if held: break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        result = held[0][1].json()
        second = self.page.context.new_page()
        second.goto(self.live_server_url)
        self.panel(second).get_by_role("button", name="查询原等待请求", exact=True).click()
        expect(form.get_by_role("status")).to_have_text("已加入等待")
        with self.page.expect_event('requestfailed', predicate=lambda request: request.url.endswith('/api/waits/')):
            held[0][0].abort("failed")
        expect(form.get_by_role("button", name="确认加入等待", exact=True)).to_be_disabled()
        expect(form.get_by_role("status")).to_have_text("已加入等待")
        expect(form.get_by_role("alert")).to_have_count(0)
        expect(form.get_by_text("请在「我的等待」核对原等待请求", exact=False)).to_have_count(0)
        self.assertEqual(self.cache(), [])
        self.assertEqual(self.database(DeviceWait.objects.count), 1)
        self.evidence(review=["CR1"], result=result)
        second.close()

    def test_final_late_identity_rejection_still_rechecks_after_verified_terminal(self):
        form = self.open_wait()
        held = []
        self.route_next_wait_write(lambda route: held.append((route, route.fetch())))
        form.get_by_role("button", name="确认加入等待", exact=True).click()
        for _ in range(100):
            if held: break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        self.panel().get_by_role("button", name="查询原等待请求", exact=True).click()
        expect(form.get_by_role("status")).to_have_text("已加入等待")
        self.switch_account(DUAL)
        held[0][0].fulfill(status=409, json={"code": "SESSION_CHANGED", "message": "登录账号已变更"})
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        expect(form).to_have_count(0)
        expect(self.panel().get_by_text("暂无等待记录", exact=True)).to_be_visible()
        self.evidence(review=["CR1-identity"], committed=held[0][1].json())

    def test_final_invalid_first_input_never_caches_or_reaches_lost_csrf_preparation(self):
        form = self.open_wait()
        observed = []
        self.page.on("request", lambda request: observed.append(request.url)
                     if request.url.endswith(('/api/waits/', '/api/auth/csrf/')) else None)
        self.page.route("**/api/auth/csrf/", lambda route: route.abort("failed"), times=1)
        for value in ("0", "481"):
            field = form.get_by_label("等待使用时长（分钟，1–480）")
            field.fill(value)
            form.get_by_role("button", name="确认加入等待", exact=True).click()
            expect(field).to_be_enabled()
            expect(field).to_have_value(value)
            expect(form.get_by_role("alert")).to_contain_text("1–480")
            expect(field).to_have_attribute("aria-describedby", form.get_by_role("alert").get_attribute("id"))
            self.assertEqual(observed, [])
            self.assertEqual(self.cache(), [])
        self.page.unroute("**/api/auth/csrf/")
        form.get_by_label("等待使用时长（分钟，1–480）").fill("1")
        result = self.confirm(form)
        self.assertEqual(self.database(DeviceWait.objects.count), 1)
        self.evidence(review=["CR2", "CR9"], result=result, after_correction_requests=observed)

    def test_final_uppercase_uuid_lost_commit_queries_canonical_path_retries_raw_payload(self):
        form = self.open_wait()
        request_id = str(uuid4()).upper()
        self.page.evaluate("id => Object.defineProperty(crypto,'randomUUID',{value:() => id,configurable:true})", request_id)
        saved = {}
        def drop(route):
            saved["payload"] = route.request.post_data_json
            saved["result"] = route.fetch().json()
            route.abort("failed")
        self.route_next_wait_write(drop)
        form.get_by_role("button", name="确认加入等待", exact=True).click()
        expect(form.get_by_role("alert")).to_contain_text("等待结果还没确认")
        self.assertEqual(saved["payload"]["request_id"], request_id)
        self.assertEqual(saved["result"]["request_id"], request_id.lower())
        self.page.reload()
        queried = []
        self.page.on("request", lambda request: queried.append(request.url) if '/api/wait-requests/' in request.url else None)
        with self.page.expect_response(lambda response: response.request.method == 'POST' and response.url.endswith('/api/waits/')) as retried:
            self.panel().get_by_role("button", name="原编号重试等待", exact=True).click()
        expect(self.panel().get_by_text("原结果：已加入等待", exact=True)).to_be_visible()
        self.assertEqual(retried.value.request.post_data_json, saved["payload"])
        self.assertTrue(queried and all(request_id.lower() in url for url in queried))
        self.assertEqual(self.cache(), [])
        self.assertEqual(self.database(DeviceWait.objects.count), 1)
        self.evidence(review=["CR3"], original=saved, query_urls=queried, retry=retried.value.json())

    def test_final_configured_limits_and_historical_receipt_after_reduction(self):
        with override_settings(APPLICATION_MAX_DURATION_MINUTES=600):
            form = self.open_wait()
            form.get_by_label("等待使用时长（分钟，1–600）").fill("600")
            saved = {}
            def drop(route):
                saved["payload"] = route.request.post_data_json
                saved["result"] = route.fetch().json()
                route.abort("failed")
            self.route_next_wait_write(drop)
            form.get_by_role("button", name="确认加入等待", exact=True).click()
            expect(form.get_by_role("alert")).to_contain_text("等待结果还没确认")
        with override_settings(APPLICATION_MAX_DURATION_MINUTES=120):
            self.page.reload()
            panel = self.panel()
            expect(panel.get_by_text("服务器 A · GPU-A · 600 分钟", exact=True)).to_be_visible()
            with self.page.expect_response(lambda response: response.request.method == 'POST' and response.url.endswith('/api/waits/')) as replay:
                panel.get_by_role("button", name="原编号重试等待", exact=True).click()
            expect(panel.get_by_text("原结果：已加入等待", exact=True)).to_be_visible()
            self.assertEqual(replay.value.json(), saved["result"])
            self.assertEqual(self.cache(), [])
            self.database(DeviceWait.objects.filter(user_id=self.accounts[MEMBER]).update, status="CANCELLED")
            set_filters(self.page, "16", "90")
            submit_search(self.page)
            original_form = self.open_application("立即使用", risk=True)
            self.submit_application(original_form, status=409)
            original_form.get_by_role("button", name="查看等待选项", exact=True).click()
            waiting = original_form.get_by_role("region", name="确认加入等待", exact=True)
            field = waiting.get_by_label("等待使用时长（分钟，1–120）")
            field.fill("121")
            waiting.get_by_role("button", name="确认加入等待", exact=True).click()
            expect(waiting.get_by_role("alert")).to_contain_text("1–120")
            expect(field).to_be_enabled()
            self.assertEqual(self.cache(), [])
            field.fill("120")
            with patch("devices.waiting.now", return_value=RECEIVED_TIME + timedelta(microseconds=1)):
                current = self.confirm(waiting)
            expect(waiting.get_by_role("status")).to_have_text("已加入等待")
        self.evidence(review=["CR4"], old=saved, current=current)

    def test_final_lost_fault_refusal_recovery_preserves_unknown_recovery_message(self):
        form = self.open_wait()
        self.database(DeviceIssue.objects.create, device=self.card, kind="FAULT", start_at=RECEIVED_TIME, detail="原故障原因")
        saved = {}
        def drop(route):
            saved["payload"] = route.request.post_data_json
            saved["result"] = route.fetch().json()
            route.abort("failed")
        self.route_next_wait_write(drop)
        form.get_by_role("button", name="确认加入等待", exact=True).click()
        expect(form.get_by_role("alert")).to_contain_text("等待结果还没确认")
        self.page.reload()
        queried = []
        self.page.on("request", lambda request: queried.append(request.url) if '/api/wait-requests/' in request.url else None)
        with self.page.expect_response(lambda response: response.request.method == 'POST' and response.url.endswith('/api/waits/')) as response:
            self.panel().get_by_role("button", name="原编号重试等待", exact=True).click()
        expect(self.panel().get_by_text("原结果：设备故障，不能加入等待", exact=True)).to_be_visible()
        expect(self.panel().get_by_text("恢复时间待确认", exact=True)).to_be_visible()
        expect(self.panel().get_by_text("登记原因：原故障原因", exact=True)).to_be_visible()
        self.assertEqual(response.value.json(), saved["result"])
        self.assertTrue(queried)
        self.assertEqual(self.cache(), [])
        self.assertEqual(self.database(DeviceWait.objects.count), 0)
        self.evidence(review=["CR10"], original=saved, queries=queried, retry=response.value.json())

    def test_final_null_legacy_wait_renders_pending_metadata_and_occupied_quota(self):
        record = self.database(DeviceWait.objects.create, device=self.card, user_id=self.accounts[MEMBER], status="WAITING")
        before = self.database(lambda: list(DeviceWait.objects.values()))
        self.login(MEMBER)
        panel = self.panel()
        expect(panel.get_by_text(f"等待 #{record.pk} · 等待中", exact=True)).to_be_visible()
        expect(panel.get_by_text("本人已有等待占用名额。", exact=True)).to_be_visible()
        expect(panel.get_by_text("服务器 A · GPU-A · 待确认 分钟", exact=True)).to_be_visible()
        expect(panel.get_by_text("登记时刻（北京时间）待确认 · 顺序 待确认", exact=True)).to_be_visible()
        expect(panel.get_by_role("alert")).to_have_count(0)
        expect(panel.get_by_text("暂无等待记录", exact=True)).to_have_count(0)
        self.assertEqual(self.database(lambda: list(DeviceWait.objects.values())), before)
        self.evidence(review=["CR11"], initial=before)


if __name__ == "__main__":
    run_browser_tests(BrowserWaitingTests)
