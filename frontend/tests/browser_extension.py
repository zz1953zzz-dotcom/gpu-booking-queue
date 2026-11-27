"""Story 2.8 Chromium acceptance with real HTTP and isolated PostgreSQL."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from urllib.request import Request, urlopen
from uuid import uuid4

from playwright.sync_api import expect

from browser_application import DUAL, MEMBER, RECEIVED_TIME, BrowserApplicationHarness, run_browser_tests
from browser_usage import BrowserUsageTests
from browser_login import open_account
from browser_search import set_filters, submit_search
from devices.models import DeviceUse, DeviceUseExtension


class BrowserExtensionTests(BrowserApplicationHarness):
    at = BrowserUsageTests.at
    uses_panel = BrowserUsageTests.uses_panel
    reserve = BrowserUsageTests.reserve
    seed_use = BrowserUsageTests.seed_use

    def setUp(self):
        super().setUp()
        self.start = RECEIVED_TIME.replace(hour=6, minute=0)
        self.end = self.start + timedelta(hours=2)
        self.use_clock = self.enterContext(patch("devices.uses.now"))
        self.at(self.start + timedelta(minutes=70))
        self.enterContext(patch("devices.views.now", side_effect=lambda: self.use_clock.return_value))

    def evidence(self, **values):
        rows = self.database(lambda: list(DeviceUse.objects.values()))
        receipts = self.database(lambda: list(DeviceUseExtension.objects.values()))
        print("STORY28_BROWSER " + json.dumps({"case": self._testMethodName, "uses": rows, "receipts": receipts,
                                               **values}, ensure_ascii=False, default=str), flush=True)

    def open_extension(self):
        panel = self.uses_panel()
        panel.get_by_role("button", name="申请续用", exact=True).click()
        return panel, panel.get_by_role("form"), panel.get_by_label("续用时长（分钟）")

    def test_success_retains_estimate_and_updates_linked_panel_then_release(self):
        reservation = self.reserve(start=self.start, end=self.end, status="STARTED", started_at=self.start)
        use = self.seed_use(reservation=reservation, estimated_end_at=self.end + timedelta(minutes=20),
                            estimate_updated_at=self.start)
        self.login(MEMBER)
        panel, form, minutes = self.open_extension()
        expect(minutes).to_have_value("30")
        with self.page.expect_response(f"**/api/uses/{use.pk}/extend/") as extended:
            form.get_by_role("button", name="提交续用申请").click()
        self.assertEqual(extended.value.status, 200, extended.value.text())
        reply = extended.value.json()
        self.assertEqual(reply["usage"]["end_at"], (self.end + timedelta(minutes=30)).isoformat())
        expect(panel.get_by_role("status").filter(has_text="已确认续用 30 分钟")).to_be_visible()
        expect(panel.get_by_text("16:20:00", exact=False)).to_be_visible()
        reservations = self.page.get_by_role("region", name="我的预约")
        expect(reservations.get_by_text("16:30:00", exact=False)).to_be_visible()
        group_context = self.page.context.browser.new_context(timezone_id="America/Los_Angeles")
        self.addCleanup(group_context.close)
        group_page = group_context.new_page()
        open_account(group_page, self.live_server_url, DUAL, self.password)
        set_filters(group_page, "16", "30", "2026-12-31T16:00")
        queried = submit_search(group_page).json()
        group_card = next(card for card in queried["matches"] if card["id"] == use.device_id)
        reason = next(reason for reason in group_card["availability"]["reasons"] if reason["code"] == "USE_OVERLAP")
        self.assertEqual(reason["period"]["end_at"], reply["usage"]["end_at"])
        self.assertEqual(reason["estimated_end_at"], reply["usage"]["estimated_end_at"])
        self.assertEqual(reason["overlap"], {
            "start_at": self.end.isoformat(), "end_at": (self.end + timedelta(minutes=30)).isoformat(),
        })
        tile = group_page.locator(f'[data-device-id="{use.device_id}"]')
        tile.get_by_text("查看原因与时段", exact=False).click()
        detail = tile.locator('[data-reason="USE_OVERLAP"]')
        confirm = detail.locator("div").filter(has=group_page.get_by_text("确认用卡至", exact=True))
        expect(confirm.locator("dd")).to_contain_text("16:30:00")
        panel.get_by_role("button", name="更新预计结束", exact=True).click()
        panel.get_by_label("预计结束（可选，北京时间）").fill("2026-12-31T16:35")
        panel.get_by_role("button", name="保存预计结束").click()
        expect(panel.get_by_role("status")).to_contain_text("预计结束已更新")
        panel.get_by_role("button", name="登记释放", exact=True).click()
        panel.get_by_role("button", name="确认释放").click()
        expect(panel.get_by_text(f"用卡 #{use.pk} · 已结束")).to_be_visible()
        self.evidence(response=reply, group_search=group_card)

    def test_conflict_preserves_input_then_modified_new_request_succeeds(self):
        use = self.seed_use()
        self.reserve(start=self.end + timedelta(minutes=15), end=self.end + timedelta(hours=1), user=DUAL)
        self.login(MEMBER)
        panel, form, minutes = self.open_extension()
        with self.page.expect_response(f"**/api/uses/{use.pk}/extend/") as rejected:
            form.get_by_role("button", name="提交续用申请").click()
        self.assertEqual(rejected.value.status, 409, rejected.value.text())
        expect(minutes).to_have_value("30")
        expect(panel.get_by_label("续用冲突")).to_contain_text("16:15:00")
        expect(panel.get_by_label("续用冲突")).to_contain_text("16:30:00")
        minutes.fill("15")
        with self.page.expect_response(f"**/api/uses/{use.pk}/extend/") as success:
            form.get_by_role("button", name="提交续用申请").click()
        self.assertEqual(success.value.status, 200, success.value.text())
        self.assertNotEqual(success.value.json()["request_id"], rejected.value.json()["request_id"])
        self.evidence(rejection=rejected.value.json(), success=success.value.json())

    def test_lost_response_retry_reuses_uuid_and_persisted_original(self):
        use = self.seed_use()
        self.login(MEMBER)
        panel, form, minutes = self.open_extension()
        lost = []
        path = f"**/api/uses/{use.pk}/extend/"
        def discard(route):
            response = route.fetch()
            lost.append(response.json())
            route.abort("timedout")
        self.page.route(path, discard, times=1)
        form.get_by_role("button", name="提交续用申请").click()
        expect(panel.get_by_role("alert")).to_contain_text("续用结果还没确认")
        expect(minutes).to_have_value("30")
        self.page.reload()
        panel, form, minutes = self.open_extension()
        expect(panel.get_by_role("alert")).to_contain_text("已恢复原编号和参数")
        expect(form.get_by_text("核对原申请", exact=False)).to_contain_text("16:00:00")
        self.at(self.end + timedelta(hours=1))
        with self.page.expect_response(path) as replay:
            form.get_by_role("button", name="重试原续用申请").click()
        self.assertEqual(replay.value.status, 200, replay.value.text())
        self.assertEqual(replay.value.json(), lost[0])
        self.assertEqual(self.database(DeviceUseExtension.objects.count), 1)
        self.evidence(original=lost[0], retry=replay.value.json())

    def test_stale_form_refresh_preserves_minutes_and_rebinds_end(self):
        use = self.seed_use()
        self.login(MEMBER)
        panel, form, minutes = self.open_extension()
        minutes.fill("45")
        request = self.page.context.request
        csrf = request.get(f"{self.live_server_url}/api/auth/csrf/").json()["csrf_token"]
        changed = request.post(f"{self.live_server_url}/api/uses/{use.pk}/extend/", data={
            "request_id": str(uuid4()), "expected_end_at": self.end.isoformat(), "duration_minutes": 30,
        }, headers={"X-CSRFToken": csrf, "X-Application-Account": str(self.accounts[MEMBER])})
        self.assertEqual(changed.status, 200, changed.text())
        form.get_by_role("button", name="提交续用申请").click()
        expect(panel.get_by_role("alert")).to_contain_text("确认结束已变更")
        expect(minutes).to_have_value("45")
        panel.get_by_role("button", name="刷新用卡").click()
        expect(form.get_by_text("16:30:00", exact=False)).to_be_visible()
        expect(minutes).to_have_value("45")
        with self.page.expect_response(f"**/api/uses/{use.pk}/extend/") as extended:
            form.get_by_role("button", name="提交续用申请").click()
        self.assertEqual(extended.value.status, 200, extended.value.text())
        self.assertEqual(extended.value.json()["usage"]["end_at"], (self.end + timedelta(minutes=75)).isoformat())
        self.evidence(response=extended.value.json())

    def test_concurrent_http_retries_return_one_original_result(self):
        use = self.seed_use()
        self.login(MEMBER)
        token = self.page.context.request.get(f"{self.live_server_url}/api/auth/csrf/").json()["csrf_token"]
        cookies = "; ".join(f"{cookie['name']}={cookie['value']}" for cookie in self.page.context.cookies())
        payload = json.dumps({"request_id": str(uuid4()), "expected_end_at": self.end.isoformat(),
                              "duration_minutes": 30}).encode()
        barrier = Barrier(2)
        def submit():
            barrier.wait(timeout=5)
            request = Request(f"{self.live_server_url}/api/uses/{use.pk}/extend/", data=payload, method="POST",
                              headers={"Cookie": cookies, "X-CSRFToken": token, "Content-Type": "application/json",
                                       "X-Application-Account": str(self.accounts[MEMBER])})
            with urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(submit), pool.submit(submit)
            results = [first.result(timeout=15), second.result(timeout=15)]
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0][0], 200)
        self.assertEqual(self.database(DeviceUseExtension.objects.count), 1)
        self.evidence(responses=results)

    def saved_requests(self, use):
        prefix = f"gpu-use-extension:{self.accounts[MEMBER]}:{use.pk}:"
        return self.page.evaluate("""prefix => Object.keys(localStorage)
            .filter(key => key.startsWith(prefix)).map(key => JSON.parse(localStorage.getItem(key)))""", prefix)

    def lose_next_reply(self, use, page=None):
        replies = []
        def lose(route):
            upstream = route.fetch()
            replies.append(upstream.json())
            route.abort("timedout")
        (page or self.page).route(f"**/api/uses/{use.pk}/extend/", lose, times=1)
        return replies

    def owner_write(self, path, payload, method="post"):
        request = self.page.context.request
        token = request.get(f"{self.live_server_url}/api/auth/csrf/").json()["csrf_token"]
        return getattr(request, method)(f"{self.live_server_url}{path}", data=payload,
            headers={"X-CSRFToken": token, "X-Application-Account": str(self.accounts[MEMBER])})

    def test_unknown_request_survives_csrf_fetch_failure(self):
        use = self.seed_use()
        self.login(MEMBER)
        panel, form, _ = self.open_extension()
        original = self.lose_next_reply(use)
        form.get_by_role("button", name="提交续用申请").click()
        expect(panel.get_by_role("alert")).to_contain_text("续用结果还没确认")
        self.page.route("**/api/auth/csrf/", lambda route: route.abort("timedout"), times=1)
        form.get_by_role("button", name="重试原续用申请").click()
        expect(panel.get_by_role("alert")).to_contain_text("网络连接失败")
        self.assertEqual(self.saved_requests(use)[0]["request_id"], original[0]["request_id"])
        with self.page.expect_response(f"**/api/uses/{use.pk}/extend/") as retry:
            form.get_by_role("button", name="重试原续用申请").click()
        self.assertEqual(retry.value.json(), original[0])
        self.assertEqual(self.database(DeviceUseExtension.objects.count), 1)
        self.evidence(original=original[0], retry=retry.value.json(), csrf_failure_preserved_request=True)

    def test_mismatched_receipt_retains_original_request(self):
        use = self.seed_use()
        self.login(MEMBER)
        panel, form, _ = self.open_extension()
        original = []
        def wrong_id(route):
            upstream = route.fetch()
            reply = upstream.json()
            original.append(dict(reply))
            reply["request_id"] = str(uuid4())
            route.fulfill(status=upstream.status, json=reply)
        self.page.route(f"**/api/uses/{use.pk}/extend/", wrong_id, times=1)
        form.get_by_role("button", name="提交续用申请").click()
        expect(panel.get_by_role("alert")).to_contain_text("续用结果还没确认")
        expect(panel.get_by_role("status")).to_have_count(0)
        self.assertEqual(self.saved_requests(use)[0]["request_id"], original[0]["request_id"])
        with self.page.expect_response(f"**/api/uses/{use.pk}/extend/") as retry:
            form.get_by_role("button", name="重试原续用申请").click()
        self.assertEqual(retry.value.json(), original[0])
        self.assertEqual(self.database(DeviceUseExtension.objects.count), 1)
        self.evidence(original=original[0], retry=retry.value.json(), mismatched_reply_was_unconfirmed=True)

    def test_released_usage_can_recover_original_without_restoring_old_facts(self):
        use = self.seed_use()
        self.login(MEMBER)
        panel, form, _ = self.open_extension()
        original = self.lose_next_reply(use)
        form.get_by_role("button", name="提交续用申请").click()
        expect(panel.get_by_role("alert")).to_contain_text("续用结果还没确认")
        next_end = self.end + timedelta(minutes=45)
        second = self.owner_write(f"/api/uses/{use.pk}/extend/", {
            "request_id": str(uuid4()), "expected_end_at": (self.end + timedelta(minutes=30)).isoformat(),
            "duration_minutes": 15})
        self.assertEqual(second.status, 200, second.text())
        estimate = self.owner_write(f"/api/uses/{use.pk}/estimate/",
            {"estimated_end_at": (self.end + timedelta(minutes=50)).isoformat()}, "patch")
        self.assertEqual(estimate.status, 200, estimate.text())
        self.at(self.start + timedelta(minutes=95))
        released = self.owner_write(f"/api/uses/{use.pk}/release/", {})
        self.assertEqual(released.status, 200, released.text())
        self.page.reload()
        panel = self.uses_panel()
        expect(panel.get_by_text(f"用卡 #{use.pk} · 已结束")).to_be_visible()
        panel.get_by_role("button", name=f"核对续用申请 #{original[0]['request_id']}", exact=True).click()
        with self.page.expect_response(f"**/api/uses/{use.pk}/extend/") as replay:
            panel.get_by_role("button", name="重试原续用申请").click()
        self.assertEqual(replay.value.json(), original[0])
        row = panel.locator(".usage-list > li")
        expect(row.get_by_text(f"用卡 #{use.pk} · 已结束")).to_be_visible()
        expect(row.get_by_text("16:45:00", exact=False)).to_be_visible()
        expect(row.get_by_text("16:50:00", exact=False)).to_be_visible()
        expect(row.get_by_text("15:35:00", exact=False)).to_be_visible()
        self.assertEqual(self.saved_requests(use), [])
        self.evidence(original=original[0], replay=replay.value.json(),
                      current_released=released.json()["usage"], current_end=next_end.isoformat())

    def test_two_pages_keep_distinct_unknown_requests(self):
        use = self.seed_use()
        self.login(MEMBER)
        panel, form, _ = self.open_extension()
        original_a = self.lose_next_reply(use)
        form.get_by_role("button", name="提交续用申请").click()
        expect(panel.get_by_role("alert")).to_contain_text("续用结果还没确认")
        page_b = self.page.context.new_page()
        page_b.goto(self.live_server_url)
        panel_b = page_b.get_by_role("region", name="我的用卡")
        panel_b.get_by_role("button", name="申请续用", exact=True).click()
        panel_b.get_by_label("续用时长（分钟）").fill("45")
        original_b = self.lose_next_reply(use, page_b)
        panel_b.get_by_role("button", name="提交续用申请").click()
        expect(panel_b.get_by_role("alert")).to_contain_text("续用结果还没确认")
        self.assertEqual({row["request_id"] for row in self.saved_requests(use)},
                         {original_a[0]["request_id"], original_b[0]["request_id"]})
        with self.page.expect_response(f"**/api/uses/{use.pk}/extend/") as replay_a:
            form.get_by_role("button", name="重试原续用申请").click()
        self.assertEqual(replay_a.value.json(), original_a[0])
        self.assertEqual([row["request_id"] for row in self.saved_requests(use)], [original_b[0]["request_id"]])
        page_b.reload()
        panel_b = page_b.get_by_role("region", name="我的用卡")
        panel_b.get_by_role("button", name="申请续用", exact=True).click()
        with page_b.expect_response(f"**/api/uses/{use.pk}/extend/") as replay_b:
            panel_b.get_by_role("button", name="重试原续用申请").click()
        self.assertEqual(replay_b.value.json(), original_b[0])
        self.assertEqual(self.saved_requests(use), [])
        self.assertEqual(self.database(DeviceUseExtension.objects.count), 2)
        self.evidence(original_a=original_a[0], original_b=original_b[0], independent_recovery=True)

    def test_large_scientific_input_reports_validation_error(self):
        use = self.seed_use()
        self.login(MEMBER)
        panel, form, minutes = self.open_extension()
        minutes.fill("1e21")
        with self.page.expect_response(f"**/api/uses/{use.pk}/extend/") as rejected:
            form.get_by_role("button", name="提交续用申请").click()
        self.assertEqual((rejected.value.status, rejected.value.json()["code"]), (400, "INVALID_INPUT"))
        expect(panel.get_by_role("alert")).to_contain_text("续用时长须为正整数分钟")
        self.assertEqual(self.saved_requests(use), [])
        self.evidence(rejection=rejected.value.json(), input=minutes.input_value())

    def test_unrecognized_rejection_preserves_recovery(self):
        use = self.seed_use()
        self.reserve(start=self.end + timedelta(minutes=15), end=self.end + timedelta(hours=1), user=DUAL)
        self.login(MEMBER)
        panel, form, _ = self.open_extension()
        original = []
        def unknown_reason(route):
            upstream = route.fetch()
            reply = upstream.json()
            original.append(dict(reply))
            reply["reason_code"] = "UNKNOWN_REASON"
            route.fulfill(status=upstream.status, json=reply)
        self.page.route(f"**/api/uses/{use.pk}/extend/", unknown_reason, times=1)
        form.get_by_role("button", name="提交续用申请").click()
        expect(panel.get_by_role("alert")).to_contain_text("续用结果还没确认")
        self.assertEqual(self.saved_requests(use)[0]["request_id"], original[0]["request_id"])
        with self.page.expect_response(f"**/api/uses/{use.pk}/extend/") as replay:
            form.get_by_role("button", name="重试原续用申请").click()
        self.assertEqual(replay.value.json(), original[0])
        self.assertEqual(self.saved_requests(use), [])
        self.evidence(rejection=original[0], unexpected_reason_was_unconfirmed=True)

    def test_stale_estimate_and_release_forms_accept_new_confirmed_end(self):
        use = self.seed_use()
        self.login(MEMBER)
        panel = self.uses_panel()
        panel.get_by_role("button", name="更新预计结束", exact=True).click()
        extended = self.owner_write(f"/api/uses/{use.pk}/extend/", {
            "request_id": str(uuid4()), "expected_end_at": self.end.isoformat(), "duration_minutes": 30})
        self.assertEqual(extended.status, 200, extended.text())
        panel.get_by_label("预计结束（可选，北京时间）").fill("2026-12-31T16:45")
        with self.page.expect_response(f"**/api/uses/{use.pk}/estimate/") as estimated:
            panel.get_by_role("button", name="保存预计结束").click()
        self.assertEqual(estimated.value.status, 200, estimated.value.text())
        expect(panel.get_by_role("status")).to_contain_text("预计结束已更新")
        self.assertEqual(estimated.value.json()["usage"]["end_at"], extended.json()["usage"]["end_at"])
        panel.get_by_role("button", name="登记释放", exact=True).click()
        next_extension = self.owner_write(f"/api/uses/{use.pk}/extend/", {
            "request_id": str(uuid4()), "expected_end_at": extended.json()["usage"]["end_at"], "duration_minutes": 15})
        self.assertEqual(next_extension.status, 200, next_extension.text())
        with self.page.expect_response(f"**/api/uses/{use.pk}/release/") as released:
            panel.get_by_role("button", name="确认释放").click()
        self.assertEqual(released.value.status, 200, released.value.text())
        expect(panel.get_by_text(f"用卡 #{use.pk} · 已结束")).to_be_visible()
        expect(panel.get_by_role("alert")).to_have_count(0)
        self.assertEqual(released.value.json()["usage"]["end_at"], next_extension.json()["usage"]["end_at"])
        self.evidence(estimate=estimated.value.json(), release=released.value.json())

    def test_parameter_mismatch_removes_only_terminal_recovery(self):
        use = self.seed_use()
        self.login(MEMBER)
        request_id = str(uuid4())
        first = self.owner_write(f"/api/uses/{use.pk}/extend/", {
            "request_id": request_id, "expected_end_at": self.end.isoformat(), "duration_minutes": 30})
        self.assertEqual(first.status, 200, first.text())
        panel = self.uses_panel()
        panel.get_by_role("button", name="刷新用卡").click()
        expect(panel.get_by_text("16:30:00", exact=False)).to_be_visible()
        panel, form, _ = self.open_extension()
        self.page.evaluate("id => { crypto.randomUUID = () => id }", request_id)
        with self.page.expect_response(f"**/api/uses/{use.pk}/extend/") as rejected:
            form.get_by_role("button", name="提交续用申请").click()
        self.assertEqual((rejected.value.status, rejected.value.json()["code"]), (409, "REQUEST_ID_ALREADY_USED"))
        expect(panel.get_by_role("alert")).to_contain_text("请求编号已绑定其他参数")
        self.assertEqual(self.saved_requests(use), [])
        self.assertEqual(self.database(DeviceUseExtension.objects.count), 1)
        self.evidence(rejection=rejected.value.json(), original=first.json())

    def test_legacy_subminute_record_can_be_displayed_and_released(self):
        use = self.seed_use()
        self.database(DeviceUse.objects.filter(pk=use.pk).update, start_at=self.end - timedelta(seconds=30))
        self.at(self.end + timedelta(seconds=1))
        self.login(MEMBER)
        panel = self.uses_panel()
        duration = panel.locator("dl > div").filter(has=self.page.get_by_text("初始确认时长", exact=True))
        expect(duration.locator("dd")).to_have_text("0.5 分钟")
        panel.get_by_role("button", name="登记释放", exact=True).click()
        with self.page.expect_response(f"**/api/uses/{use.pk}/release/") as released:
            panel.get_by_role("button", name="确认释放").click()
        self.assertEqual(released.value.status, 200, released.value.text())
        expect(panel.get_by_text(f"用卡 #{use.pk} · 已结束")).to_be_visible()
        self.evidence(release=released.value.json())


if __name__ == "__main__":
    run_browser_tests(BrowserExtensionTests)
