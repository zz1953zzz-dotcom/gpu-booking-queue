"""2.10: actual Chromium, HTTP, PostgreSQL and durable per-account request caches."""
import json
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from threading import Event

from playwright.sync_api import expect
from browser_application import (APPLICATION_URL, CSRF_URL, DUAL, MEMBER, RECEIVED_TIME,
                                 BrowserApplicationHarness, run_browser_tests)
from browser_search import set_filters, submit_search
from devices.models import ApplicationRecoveryFence, DeviceUse, DeviceWait, GroupContact, Reservation, ScheduledApplication


class BrowserRecoveryTests(BrowserApplicationHarness):
    port = 43131

    def setUp(self):
        super().setUp()
        self.enterContext(patch("devices.views.now", return_value=RECEIVED_TIME))
        self.enterContext(patch("devices.reservations.now", return_value=RECEIVED_TIME))

    def panel(self, page=None):
        return (page or self.page).get_by_role("region", name="原申请查询与重试")

    def cache(self, page=None):
        return (page or self.page).evaluate("Object.entries(localStorage).filter(([key]) => /gpu:(scheduled|immediate)-application:/.test(key))")

    def wait_held(self, held):
        for _ in range(200):
            if held:
                return
            self.page.wait_for_timeout(25)
        self.fail("The held route did not arrive within five seconds")

    def evidence(self, **extra):
        snapshot = self.database(lambda: {"applications": list(ScheduledApplication.objects.values()),
                                          "reservations": list(Reservation.objects.values()),
                                          "uses": list(DeviceUse.objects.values())})
        snapshot.update(extra, cache=self.cache(), chromium=self.page.context.browser.version)
        destination = Path(os.environ["STORY210_EVIDENCE_DIR"])
        destination.mkdir(parents=True, exist_ok=True)
        (destination / f"{self._testMethodName}.json").write_text(
            json.dumps(snapshot, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
        self.page.screenshot(path=str(destination / f"{self._testMethodName}.png"), full_page=True)
        print("STORY210_BROWSER " + json.dumps({"case": self._testMethodName, **extra}, default=str), flush=True)

    def lose_confirmed_response(self, mode="scheduled", before_submit=None):
        self.login(MEMBER)
        set_filters(self.page, "16", "30", "2026-12-31T14:00" if mode == "scheduled" else None)
        submit_search(self.page)
        form = self.open_application("提前预约" if mode == "scheduled" else "立即使用")
        if before_submit:
            before_submit()
        saved = {}
        def drop(route):
            saved["payload"] = route.request.post_data_json
            reply = route.fetch()
            saved["receipt"] = reply.json()
            route.abort("failed")
        self.page.route(APPLICATION_URL, drop, times=1)
        form.get_by_role("button", name="提交申请", exact=True).click()
        expect(form.get_by_role("alert")).to_have_text("结果还没确认")
        self.assertEqual(len(self.cache()), 1)
        return saved

    def test_scheduled_recovery_keeps_original_receipt_and_refreshes_current_cancelled_list(self):
        saved = self.lose_confirmed_response()
        self.expected_reservations = 1
        current = self.page.get_by_role("region", name="我的预约")
        expect(current.get_by_text("暂无预约", exact=True)).to_be_visible()
        from devices.cancellations import cancel_reservation
        self.database(cancel_reservation, saved["receipt"]["reservation"]["id"],
                      account_id=self.accounts[MEMBER], version=1)
        panel = self.panel()
        expect(panel.get_by_text(f"原请求编号 {saved['payload']['request_id']}")).to_be_visible()
        panel.get_by_role("button", name="查询原申请", exact=True).click()
        expect(panel.get_by_text("原结果：预约已确认", exact=True)).to_be_visible()
        expect(panel.get_by_text(f"预约编号 {saved['receipt']['reservation']['id']}", exact=True)).to_be_visible()
        self.assertEqual(self.cache(), [])
        expect(current.get_by_text(f"预约 #{saved['receipt']['reservation']['id']} · 已取消", exact=True)).to_be_visible()
        expect(current.get_by_text("暂无预约", exact=True)).to_have_count(0)
        self.evidence(original=saved)

    def test_immediate_retry_keeps_original_period_and_clears_only_its_cache(self):
        saved = self.lose_confirmed_response("now")
        self.expected_usages = 1
        extra = {**saved["payload"], "request_id": str(uuid4()), "device_id": self.risky.pk}
        extra_key = f"gpu:immediate-application:{self.accounts[MEMBER]}:{extra['request_id']}"
        self.page.evaluate("([key,data]) => localStorage.setItem(key,JSON.stringify(data))", [extra_key, extra])
        self.page.reload()
        rows = self.panel().locator("article")
        expect(rows).to_have_count(2)
        row = rows.filter(has_text=saved["payload"]["request_id"])
        with patch("devices.views.now", return_value=RECEIVED_TIME + timedelta(minutes=5)):
            row.get_by_role("button", name="原编号重试", exact=True).click()
            expect(row.get_by_text("原结果：已登记开始", exact=True)).to_be_visible()
        self.assertEqual([key for key, _ in self.cache()], [extra_key])
        self.evidence(original=saved)

    def test_csrf_prepare_failure_keeps_uuid_and_input_before_first_dispatch(self):
        self.login(MEMBER)
        set_filters(self.page, "16", "30", "2026-12-31T14:00")
        submit_search(self.page)
        form = self.open_application("提前预约")
        self.page.route(CSRF_URL, lambda route: route.abort("failed"), times=1)
        form.get_by_role("button", name="提交申请", exact=True).click()
        expect(form.get_by_role("alert")).to_be_visible()
        before = self.cache()
        self.assertEqual(len(before), 1)
        self.assertEqual(self.database(ScheduledApplication.objects.count), 0)
        response = self.submit_application(form)
        self.expected_reservations = 1
        self.assertEqual(response.json()["request_id"], json.loads(before[0][1])["request_id"])
        self.assertEqual(self.cache(), [])
        self.evidence(before=before, receipt=response.json())

    def test_missing_record_multitab_resend_uses_same_cached_uuid(self):
        self.login(MEMBER)
        data = {"request_id": str(uuid4()), "device_id": self.card.pk, "start_mode": "scheduled",
                "min_memory_gb": "16", "duration_minutes": "30", "start_at": "2026-12-31T14:00+08:00"}
        key = f"gpu:scheduled-application:{self.accounts[MEMBER]}:{data['request_id']}"
        self.page.evaluate("([key,data]) => localStorage.setItem(key,JSON.stringify(data))", [key, data])
        second = self.page.context.new_page()
        second.goto(self.live_server_url)
        panel = self.panel(second)
        panel.get_by_role("button", name="查询原申请", exact=True).click()
        expect(panel.get_by_text("未找到服务器原记录，结果仍未知。可用原编号和原参数重新发送。")).to_be_visible()
        self.assertEqual(len(self.cache()), 1)
        with second.expect_response(APPLICATION_URL) as response:
            panel.get_by_role("button", name="用原编号重新发送", exact=True).click()
        self.assertEqual(response.value.request.post_data_json, data)
        self.expected_reservations = 1
        expect(panel.get_by_text("原结果：预约已确认", exact=True)).to_be_visible()
        expect(self.panel().get_by_text("暂无未确认申请", exact=True)).to_be_visible()
        self.assertEqual(self.cache(), [])
        self.evidence(original=data)
        second.close()

    def test_unreadable_query_retains_cache_and_account_switch_hides_old_request(self):
        saved = self.lose_confirmed_response()
        self.expected_reservations = 1
        data = saved["payload"]
        path = f"**/api/applications/{data['request_id']}/"
        def corrupt(route):
            response = route.fetch()
            body = response.json()
            body["result"]["request_id"] = str(uuid4())
            route.fulfill(response=response, json=body)
        self.page.route(path, corrupt, times=1)
        self.panel().get_by_role("button", name="查询原申请", exact=True).click()
        expect(self.panel().get_by_text("原请求回执尚未核对，请保留原编号重查")).to_be_visible()
        self.assertEqual(len(self.cache()), 1)
        held = []
        self.page.route(path, lambda route: held.append((route, route.fetch())), times=1)
        self.panel().get_by_role("button", name="查询原申请", exact=True).click()
        self.wait_held(held)
        self.switch_account(DUAL)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        if held:
            held[0][0].fulfill(response=held[0][1])
        expect(self.panel().get_by_text(data["request_id"], exact=False)).to_have_count(0)
        expect(self.panel().get_by_text("暂无未确认申请", exact=True)).to_be_visible()
        self.assertEqual(len(self.cache()), 1)
        self.evidence(original=saved)

    def test_pending_live_request_query_and_retry_keep_single_original_submission(self):
        from devices import reservations
        self.login(MEMBER)
        set_filters(self.page, "16", "30", "2026-12-31T14:00")
        submit_search(self.page)
        form = self.open_application("提前预约")
        release = Event()
        held = Event()
        original = reservations.settle
        def pause(intake, memory):
            held.set()
            if not release.wait(12):
                raise AssertionError("Pending browser probe timed out")
            return original(intake, memory)
        posts = []
        self.page.on("request", lambda request: posts.append(request.post_data_json)
                     if request.method == "POST" and request.url.endswith("/api/applications/") else None)
        with patch("devices.reservations.settle", side_effect=pause):
            try:
                form.get_by_role("button", name="提交申请", exact=True).click()
                self.page.wait_for_function("Object.keys(localStorage).some(key => key.startsWith('gpu:scheduled-application:'))")
                self.assertTrue(held.wait(4))
                self.expected_reservations = 1
                panel = self.panel()
                panel.get_by_role("button", name="查询原申请", exact=True).click()
                expect(panel.get_by_text("处理中，请查询原申请；不会另发新申请。", exact=True)).to_be_visible()
                with self.page.expect_response("**/retry/") as retry:
                    panel.get_by_role("button", name="原编号重试", exact=True).click()
                self.assertEqual(retry.value.status, 202)
                self.assertEqual(len(posts), 1)
                self.assertEqual(len(self.cache()), 1)
                self.evidence(pending=retry.value.json(), first_post=posts)
            finally:
                release.set()
            expect(form.get_by_role("status")).to_contain_text("预约已确认")
        self.expected_reservations = 1

    def test_recovery_updates_open_unknown_form_without_contradictory_feedback(self):
        saved = self.lose_confirmed_response()
        self.expected_reservations = 1
        form = self.page.get_by_role("form", name="提前预约")
        self.panel().get_by_role("button", name="查询原申请", exact=True).click()
        expect(form.get_by_text("结果还没确认", exact=True)).to_have_count(0)
        expect(form.get_by_role("status")).to_contain_text("预约已确认")
        expect(form.get_by_text("已核对原申请结果；当前状态请查看预约或用卡列表。", exact=True)).to_be_visible()
        self.evidence(original=saved)

    def test_identical_forms_in_two_tabs_keep_independent_explicit_request_ids(self):
        self.login(MEMBER)
        set_filters(self.page, "16", "30", "2026-12-31T14:00")
        submit_search(self.page)
        first = self.open_application("提前预约")
        self.page.route(CSRF_URL, lambda route: route.abort("failed"), times=1)
        first.get_by_role("button", name="提交申请", exact=True).click()
        expect(first.get_by_role("alert")).to_be_visible()
        first_id = json.loads(self.cache()[0][1])["request_id"]
        second = self.page.context.new_page()
        second.goto(self.live_server_url)
        set_filters(second, "16", "30", "2026-12-31T14:00")
        submit_search(second)
        second.locator(f'[data-device-id="{self.card.pk}"]').get_by_role("button", name="发起用卡申请", exact=True).click()
        other_form = second.get_by_role("form", name="提前预约")
        second.route(CSRF_URL, lambda route: route.abort("failed"), times=1)
        other_form.get_by_role("button", name="提交申请", exact=True).click()
        expect(other_form.get_by_role("alert")).to_be_visible()
        ids = {json.loads(data)["request_id"] for _, data in self.cache()}
        self.assertEqual(len(ids), 2)
        second_id = (ids - {first_id}).pop()
        first_reply = self.submit_application(first)
        self.expected_reservations = 1
        self.assertEqual(first_reply.request.post_data_json["request_id"], first_id)
        with second.expect_response(APPLICATION_URL) as reply:
            other_form.get_by_role("button", name="提交申请", exact=True).click()
        self.assertEqual(reply.value.status, 409)
        self.assertEqual(reply.value.request.post_data_json["request_id"], second_id)
        expect(other_form.get_by_role("alert")).to_be_visible()
        self.assertEqual(self.cache(), [])
        self.evidence(first_id=first_id, second_id=second_id)
        second.close()

    def test_unchanged_input_after_definite_rejection_creates_new_attempt(self):
        blocker = {}
        def block():
            blocker["row"] = self.database(Reservation.objects.create, device=self.card,
                user_id=self.accounts[DUAL], start_at=RECEIVED_TIME.replace(hour=6, minute=0),
                end_at=RECEIVED_TIME.replace(hour=6, minute=30))
        saved = self.lose_confirmed_response(before_submit=block)
        self.expected_reservations = 1
        self.panel().get_by_role("button", name="查询原申请", exact=True).click()
        form = self.page.get_by_role("form", name="提前预约")
        expect(form.get_by_role("list", name="重叠时段（北京时间）")).to_contain_text("14:00:00")
        expect(self.panel().get_by_role("list", name="重叠时段（北京时间）")).to_contain_text("14:00:00")
        self.database(Reservation.objects.filter(pk=blocker["row"].pk).update, status=Reservation.Status.CLOSED)
        request = self.page.context.request
        token = request.get(self.live_server_url + "/api/auth/csrf/").json()["csrf_token"]
        old = request.post(self.live_server_url + f"/api/applications/{saved['payload']['request_id']}/retry/",
            headers={"X-CSRFToken": token, "X-Application-Account": str(self.accounts[MEMBER])}, data=saved["payload"])
        self.assertEqual((old.status, old.json()), (409, saved["receipt"]))
        reply = self.submit_application(form)
        self.expected_reservations = 2
        self.assertNotEqual(reply.request.post_data_json["request_id"], saved["payload"]["request_id"])
        self.assertEqual(reply.request.post_data_json["duration_minutes"], saved["payload"]["duration_minutes"])
        expect(form.get_by_role("status")).to_contain_text("预约已确认")
        self.evidence(original=saved, new=reply.json())

    def test_normal_rejection_allows_unchanged_input_new_uuid_when_conflict_clears(self):
        self.login(MEMBER)
        set_filters(self.page, "16", "30", "2026-12-31T14:00")
        submit_search(self.page)
        form = self.open_application("提前预约")
        blocker = self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[DUAL],
            start_at=RECEIVED_TIME.replace(hour=6, minute=0), end_at=RECEIVED_TIME.replace(hour=6, minute=30))
        self.expected_reservations = 1
        first = self.submit_application(form, status=409)
        self.database(Reservation.objects.filter(pk=blocker.pk).update, status=Reservation.Status.CLOSED)
        second = self.submit_application(form)
        self.expected_reservations = 2
        self.assertNotEqual(first.request.post_data_json["request_id"], second.request.post_data_json["request_id"])
        for field in ("device_id", "duration_minutes", "start_at", "min_memory_gb"):
            self.assertEqual(first.request.post_data_json[field], second.request.post_data_json[field])
        self.evidence(first=first.json(), second=second.json())

    def held_original(self, fail):
        self.login(MEMBER)
        set_filters(self.page, "16", "30", "2026-12-31T14:00")
        submit_search(self.page)
        form = self.open_application("提前预约")
        held = []
        self.page.route(APPLICATION_URL, lambda route: held.append((route, route.fetch())), times=1)
        form.get_by_role("button", name="提交申请", exact=True).click()
        self.wait_held(held)
        self.expected_reservations = 1
        self.panel().get_by_role("button", name="查询原申请", exact=True).click()
        expect(form.get_by_text("已核对原申请结果；当前状态请查看预约或用卡列表。", exact=True)).to_be_visible()
        if fail:
            held[0][0].abort("failed")
        else:
            held[0][0].fulfill(response=held[0][1])
        expect(form.get_by_text("结果还没确认", exact=True)).to_have_count(0)
        expect(form.get_by_role("status")).to_contain_text("预约已确认")
        expect(form.get_by_role("button", name="关闭申请", exact=True)).to_be_enabled()
        self.assertEqual(self.cache(), [])
        self.evidence(original_failed=fail)

    def test_verified_terminal_wins_over_late_original_network_failure(self):
        self.held_original(True)

    def test_verified_terminal_wins_over_late_original_response(self):
        self.held_original(False)

    def cross_tab_current_fact(self, mode, close_form=False):
        saved = self.lose_confirmed_response(mode)
        if close_form:
            self.page.get_by_role("form", name="提前预约" if mode == "scheduled" else "立即使用").get_by_role(
                "button", name="关闭申请", exact=True).click()
        from devices.cancellations import cancel_reservation
        from devices.uses import release_use
        if mode == "scheduled":
            self.expected_reservations = 1
            current = self.page.get_by_role("region", name="我的预约")
            expect(current.get_by_text("暂无预约", exact=True)).to_be_visible()
            self.database(cancel_reservation, saved["receipt"]["reservation"]["id"],
                          account_id=self.accounts[MEMBER], version=1)
            expected = f"预约 #{saved['receipt']['reservation']['id']} · 已取消"
        else:
            self.expected_usages = 1
            current = self.page.get_by_role("region", name="我的用卡")
            expect(current.get_by_text("暂无用卡记录", exact=True)).to_be_visible()
            with patch("devices.uses.now", return_value=RECEIVED_TIME + timedelta(minutes=5)):
                self.database(release_use, saved["receipt"]["usage"]["id"], account_id=self.accounts[MEMBER])
            expected = f"用卡 #{saved['receipt']['usage']['id']} · 已结束"
        second = self.page.context.new_page()
        second.goto(self.live_server_url)
        self.panel(second).get_by_role("button", name="查询原申请", exact=True).click()
        expect(current.get_by_text(expected, exact=True)).to_be_visible()
        if not close_form:
            form = self.page.get_by_role("form", name="提前预约" if mode == "scheduled" else "立即使用")
            expect(form.get_by_text("结果还没确认", exact=True)).to_have_count(0)
            expect(form.get_by_role("status")).to_contain_text("预约已确认" if mode == "scheduled" else "已登记开始")
        self.evidence(original=saved, current_fact=expected)
        second.close()

    def test_other_tab_recovery_refreshes_current_cancelled_reservation(self):
        self.cross_tab_current_fact("scheduled")

    def test_other_tab_recovery_refreshes_current_released_use(self):
        self.cross_tab_current_fact("now")

    def test_other_tab_recovery_refreshes_list_without_an_open_application(self):
        self.cross_tab_current_fact("scheduled", close_form=True)

    def rejected_immediate(self):
        def block():
            self.database(DeviceUse.objects.create, device=self.card, user_id=self.accounts[DUAL],
                start_at=RECEIVED_TIME - timedelta(hours=1), end_at=RECEIVED_TIME + timedelta(hours=1))
            self.database(GroupContact.objects.create, user_id=self.accounts[DUAL], value="withdrawn-phone", visible_to_group=True)
        saved = self.lose_confirmed_response("now", before_submit=block)
        self.expected_usages = 1
        return saved

    def test_recovered_rejection_shows_current_contact_and_readonly_waiting_details(self):
        saved = self.rejected_immediate()
        self.database(GroupContact.objects.filter(user_id=self.accounts[DUAL]).update, visible_to_group=False)
        self.panel().get_by_role("button", name="查询原申请", exact=True).click()
        form = self.page.get_by_role("form", name="立即使用")
        for surface in (form, self.panel()):
            expect(surface.get_by_text("交接联系人", exact=False)).to_contain_text("待确认")
            expect(surface.get_by_text("withdrawn-phone", exact=False)).to_have_count(0)
            surface.get_by_role("button", name="查看等待选项", exact=True).click()
            expect(surface.get_by_role("region", name="核对等待申请", exact=True)).to_be_visible()
        self.assertEqual(self.database(DeviceWait.objects.count), 0)
        self.evidence(original=saved)

    def test_corrupted_immediate_rejection_period_stays_unknown_and_cached(self):
        saved = self.rejected_immediate()
        def corrupt(route):
            response = route.fetch()
            body = response.json()
            period = body["result"]["requested_period"]
            from datetime import datetime
            for key in ("start_at", "end_at"):
                period[key] = (datetime.fromisoformat(period[key]) + timedelta(hours=2)).isoformat()
            route.fulfill(response=response, json=body)
        self.page.route(f"**/api/applications/{saved['payload']['request_id']}/", corrupt, times=1)
        self.panel().get_by_role("button", name="查询原申请", exact=True).click()
        expect(self.panel().get_by_text("原请求回执尚未核对，请保留原编号重查", exact=True)).to_be_visible()
        self.assertEqual(len(self.cache()), 1)
        expect(self.panel().get_by_text("原结果：", exact=False)).to_have_count(0)
        self.evidence(original=saved)

    def test_retry_input_error_preserves_accepted_original_identity(self):
        saved = self.lose_confirmed_response()
        self.expected_reservations = 1
        self.page.route(f"**/api/applications/{saved['payload']['request_id']}/retry/", lambda route: route.fulfill(
            status=400, json={"code": "INVALID_INPUT", "message": "请检查申请条件", "field_errors": {"start_at": "请重新选择开始时间"}}
        ), times=1)
        self.panel().get_by_role("button", name="原编号重试", exact=True).click()
        expect(self.panel().get_by_text("请检查申请条件", exact=True)).to_be_visible()
        self.assertEqual(json.loads(self.cache()[0][1]), saved["payload"])
        self.panel().get_by_role("button", name="查询原申请", exact=True).click()
        expect(self.panel().get_by_text("原结果：预约已确认", exact=True)).to_be_visible()
        self.evidence(original=saved)

    def seeded_processing(self):
        from devices.application import normalize_application
        from devices import reservations
        self.login(MEMBER)
        data = {"request_id": str(uuid4()), "device_id": self.card.pk, "start_mode": "scheduled",
                "min_memory_gb": "16", "duration_minutes": "30", "start_at": "2026-12-31T14:00+08:00"}
        def seed():
            return reservations.record_intake(normalize_application(data, account_id=self.accounts[MEMBER],
                received_at=RECEIVED_TIME), data)
        intake = self.database(seed)
        self.addCleanup(intake._lease.close)
        key = f"gpu:scheduled-application:{self.accounts[MEMBER]}:{data['request_id']}"
        self.page.evaluate("([key,data]) => localStorage.setItem(key,JSON.stringify(data))", [key, data])
        self.page.reload()
        return data, intake

    def finish_seeded(self, intake):
        from devices import reservations
        self.database(reservations.settle, intake, 16)
        intake._lease.close()
        self.expected_reservations = 1

    def test_busy_processing_lookup_retains_other_tab_settlement_without_open_form(self):
        data, intake = self.seeded_processing()
        held = []
        self.page.route(f"**/api/applications/{data['request_id']}/", lambda route: held.append((route, route.fetch())), times=1)
        self.panel().get_by_role("button", name="查询原申请", exact=True).click()
        self.wait_held(held)
        self.assertEqual(held[0][1].json()["status"], "PROCESSING")
        self.finish_seeded(intake)
        second = self.page.context.new_page()
        second.goto(self.live_server_url)
        self.panel(second).get_by_role("button", name="查询原申请", exact=True).click()
        expect(self.panel(second).get_by_text("原结果：预约已确认", exact=True)).to_be_visible()
        held[0][0].fulfill(response=held[0][1])
        expect(self.panel().get_by_text("原结果：预约已确认", exact=True)).to_be_visible()
        expect(self.page.get_by_role("region", name="我的预约").get_by_text("预约 #", exact=False)).to_be_visible()
        self.evidence(captured_status="PROCESSING", original=data)
        second.close()

    def test_storage_settlement_queues_during_same_account_verification(self):
        data, intake = self.seeded_processing()
        self.finish_seeded(intake)
        second = self.page.context.new_page()
        second.goto(self.live_server_url)
        held = []
        self.page.route("**/api/auth/me/", lambda route: held.append((route, route.fetch())), times=1)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        self.wait_held(held)
        expect(self.panel()).to_be_hidden()
        self.panel(second).get_by_role("button", name="查询原申请", exact=True).click()
        expect(self.panel(second).get_by_text("原结果：预约已确认", exact=True)).to_be_visible()
        held[0][0].fulfill(response=held[0][1])
        expect(self.panel().get_by_text("原结果：预约已确认", exact=True)).to_be_visible()
        expect(self.page.get_by_role("region", name="我的预约").get_by_text("预约 #", exact=False)).to_be_visible()
        self.evidence(original=data)
        second.close()

    def delayed_retry_verification(self, switch_account):
        saved = self.lose_confirmed_response()
        self.expected_reservations = 1
        held_retry = []
        self.page.evaluate("""() => {
          const nativeFetch = window.fetch;
          window.fetch = async (url, options) => {
            const response = await nativeFetch(url, options);
            if (String(url).endsWith('/retry/')) window.retryResponseDelivered = true;
            if (url === '/api/auth/me/' && window.holdNextIdentity) {
              window.holdNextIdentity = false;
              window.identityResponseReady = true;
              await new Promise(resolve => { window.releaseIdentity = resolve });
            }
            return response;
          };
        }""")
        self.page.route(f"**/api/applications/{saved['payload']['request_id']}/retry/",
            lambda route: held_retry.append((route, route.fetch())), times=1)
        self.panel().get_by_role("button", name="原编号重试", exact=True).click()
        self.wait_held(held_retry)
        self.page.evaluate("() => { window.holdNextIdentity = true; document.dispatchEvent(new Event('visibilitychange')) }")
        self.page.wait_for_function("window.identityResponseReady === true")
        expect(self.panel()).to_be_hidden()
        if switch_account:
            self.switch_account(DUAL)
            self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        held_retry[0][0].fulfill(response=held_retry[0][1])
        self.page.wait_for_function("window.retryResponseDelivered === true")
        self.page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        self.assertEqual(json.loads(self.cache()[0][1]), saved["payload"])
        self.page.evaluate("window.releaseIdentity()")
        if switch_account:
            expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
            expect(self.panel().get_by_text(saved["payload"]["request_id"], exact=False)).to_have_count(0)
            self.assertEqual(json.loads(self.cache()[0][1]), saved["payload"])
        else:
            expect(self.panel().get_by_text("原结果：预约已确认", exact=True)).to_be_visible()
            self.assertEqual(self.cache(), [])
        self.evidence(switched_account=switch_account, original=saved)

    def test_delayed_retry_terminal_remains_cached_until_same_epoch_accepts(self):
        self.delayed_retry_verification(False)

    def test_delayed_retry_terminal_does_not_cross_changed_account(self):
        self.delayed_retry_verification(True)

    def test_storage_damage_and_read_failure_are_visible_and_preserve_independent_entries(self):
        data, intake = self.seeded_processing()
        damaged = f"gpu:scheduled-application:{self.accounts[MEMBER]}:{uuid4()}"
        self.page.evaluate("key => { localStorage.setItem(key,'{broken'); window.dispatchEvent(new Event('gpu-applications-changed')) }", damaged)
        expect(self.panel().get_by_text("部分原申请记录已损坏，原内容已保留；其他申请仍可查询。", exact=True)).to_be_visible()
        expect(self.panel().get_by_text(data["request_id"], exact=False)).to_be_visible()
        self.assertEqual(self.page.evaluate("key => localStorage.getItem(key)", damaged), "{broken")
        self.page.evaluate("""() => {
            window.savedStorageRead = Storage.prototype.getItem;
            Storage.prototype.getItem = function(key) { if (key.startsWith('gpu:')) throw new DOMException('denied','SecurityError'); return window.savedStorageRead.call(this,key) };
            window.dispatchEvent(new Event('gpu-applications-changed'));
        }""")
        expect(self.panel().get_by_text("无法完整读取浏览器原申请记录，内容已保留，请检查存储后重试。", exact=True)).to_be_visible()
        expect(self.panel().get_by_text("暂无未确认申请", exact=True)).to_have_count(0)
        self.page.evaluate("() => { Storage.prototype.getItem = window.savedStorageRead }")
        self.panel().get_by_role("button", name="重读原申请记录", exact=True).click()
        expect(self.panel().get_by_text(data["request_id"], exact=False)).to_be_visible()
        self.evidence(damaged_key=damaged)

    def timeout_terminal(self, query_first):
        from devices.application import normalize_application
        from devices import recovery, reservations
        self.login(MEMBER)
        set_filters(self.page, "16", "30", "2026-12-31T14:00")
        submit_search(self.page)
        form = self.open_application("提前预约")
        original = {}
        def timed_out(route):
            original["data"] = route.request.post_data_json
            def seed():
                intake = reservations.record_intake(normalize_application(original["data"],
                    account_id=self.accounts[MEMBER], received_at=RECEIVED_TIME), original["data"])
                intake._lease.close()
                ApplicationRecoveryFence.objects.create(application_id=intake.pk,
                    started_at=RECEIVED_TIME - timedelta(seconds=31), deadline=RECEIVED_TIME - timedelta(seconds=1))
                with patch("devices.recovery.now", return_value=RECEIVED_TIME):
                    recovery.expire_recoveries()
            self.database(seed)
            route.abort("failed")
        self.page.route(APPLICATION_URL, timed_out, times=1)
        form.get_by_role("button", name="提交申请", exact=True).click()
        expect(form.get_by_role("alert")).to_have_text("结果还没确认")
        extra = {**original["data"], "request_id": str(uuid4()), "device_id": self.risky.pk}
        extra_key = f"gpu:scheduled-application:{self.accounts[MEMBER]}:{extra['request_id']}"
        self.page.evaluate("([key,data]) => {localStorage.setItem(key,JSON.stringify(data)); window.dispatchEvent(new Event('gpu-applications-changed'))}", [extra_key, extra])
        row = self.panel().locator("article").filter(has_text=original["data"]["request_id"])
        row.get_by_role("button", name="查询原申请" if query_first else "原编号重试", exact=True).click()
        expect(row.get_by_text("原结果：处理超时", exact=True)).to_be_visible()
        expect(form.get_by_role("status")).to_contain_text("处理超时")
        self.assertEqual([key for key, _ in self.cache()], [extra_key])
        request = self.page.context.request
        token = request.get(self.live_server_url + "/api/auth/csrf/").json()["csrf_token"]
        replay = request.post(self.live_server_url + f"/api/applications/{original['data']['request_id']}/retry/",
            headers={"X-CSRFToken": token, "X-Application-Account": str(self.accounts[MEMBER])}, data=original["data"])
        self.assertEqual((replay.status, replay.json()["reason_code"]), (409, "APPLICATION_PROCESSING_TIMEOUT"))
        new = self.submit_application(form)
        self.expected_reservations = 1
        self.assertNotEqual(new.request.post_data_json["request_id"], original["data"]["request_id"])
        self.evidence(original=original["data"], replay=replay.json(), new=new.json())

    def test_timeout_get_reconciles_only_matching_cache_and_allows_explicit_new_attempt(self):
        self.timeout_terminal(True)

    def test_timeout_retry_reconciles_only_matching_cache_and_allows_explicit_new_attempt(self):
        self.timeout_terminal(False)


if __name__ == "__main__":
    run_browser_tests(BrowserRecoveryTests)
