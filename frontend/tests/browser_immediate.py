"""使用隔离 PostgreSQL、提交后的夹具和真实 Chromium 验收故事 2.3。"""

from datetime import timedelta
from threading import Event
from unittest.mock import patch

from playwright.sync_api import expect

from browser_application import APPLICATION_URL, DUAL, MEMBER, QUERY_TIME, BrowserApplicationHarness, run_browser_tests
from browser_search import search_form, set_filters, submit_search
from devices import reservations
from devices.models import ClaimHold, DeviceUse, DeviceWait, GroupContact, Reservation, ScheduledApplication


AT_10 = QUERY_TIME.replace(hour=2)
AT_1006 = AT_10 + timedelta(minutes=6)
AT_15 = QUERY_TIME.replace(hour=7)
AT_1505 = AT_15 + timedelta(minutes=5)
AT_16 = AT_15 + timedelta(hours=1)


class BrowserImmediateTests(BrowserApplicationHarness):
    def setUp(self):
        super().setUp()
        self.clock.return_value = AT_10
        self.receive_clock = self.enterContext(patch("devices.views.now", return_value=AT_1006))
        self.check_clock = self.enterContext(patch("devices.reservations.now", return_value=AT_1006))
        self.login(MEMBER)

    def immediate_form(self, duration="120", *, risk=False):
        set_filters(self.page, "16.5", duration)
        result = submit_search(self.page).json()
        self.assertEqual(result["queried_at"], self.clock.return_value.isoformat())
        return self.open_application("立即使用", risk=risk)

    def observe_original_request(self):
        self.page.evaluate("""() => {
          const fetchNative = window.fetch
          window.applicationPosts = []
          window.fetch = (url, options) => {
            if (url === '/api/applications/') {
              const payload = JSON.parse(options.body)
              const account = options.headers['X-Application-Account']
              const key = `gpu:immediate-application:${account}:${payload.request_id}`
              window.applicationPosts.push({payload, key, stored: JSON.parse(localStorage.getItem(key))})
            }
            return fetchNative(url, options)
          }
        }""")

    def test_success_uses_request_time_and_displays_full_beijing_window(self):
        form = self.immediate_form()
        self.observe_original_request()
        result = self.submit_application(form).json()
        self.expected_usages = 1
        self.assertEqual(result["code"], "USE_CONFIRMED")
        status = form.get_by_role("status")
        expect(status).to_contain_text("已登记开始")
        expect(status).to_contain_text("服务器 A · GPU-A")
        expect(status.locator("time").nth(0)).to_have_text("2026/12/31 10:06:00")
        expect(status.locator("time").nth(1)).to_have_text("2026/12/31 12:06:00")
        post, = self.page.evaluate("window.applicationPosts")
        self.assertEqual(post["payload"], post["stored"])
        self.assertNotIn("start_at", post["payload"])
        self.assertIsNone(self.page.evaluate("key => localStorage.getItem(key)", post["key"]))
        receipt = self.database(ScheduledApplication.objects.get, request_id=result["request_id"])
        self.assertEqual(receipt.usage_id, result["usage"]["id"])
        self.assertEqual(receipt.result, result)
        usages = self.page.get_by_role("region", name="我的用卡")
        expect(usages.get_by_text(f"用卡 #{receipt.usage_id} · 使用中")).to_be_visible()
        usages.get_by_role("button", name="登记释放", exact=True).click()
        with patch("devices.uses.now", return_value=AT_1006 + timedelta(minutes=15)):
            with self.page.expect_response(f"**/api/uses/{receipt.usage_id}/release/") as release:
                usages.get_by_role("button", name="确认释放").click()
        self.assertEqual(release.value.status, 200, release.value.text())
        self.assertEqual(release.value.json()["usage"]["reservation_id"], None)
        expect(usages.get_by_text(f"用卡 #{receipt.usage_id} · 已结束")).to_be_visible()

    def test_hold_rejection_shows_exact_overlap_and_waiting_option_creates_nothing(self):
        form = self.immediate_form(duration="30")
        self.receive_clock.return_value = self.check_clock.return_value = AT_1505
        self.database(
            ClaimHold.objects.create,
            device=self.card, user_id=self.accounts[DUAL], start_at=AT_15, end_at=AT_16,
            visible_at=AT_15, expires_at=AT_15 + timedelta(minutes=10),
        )
        self.expected_holds = 1
        result = self.submit_application(form, status=409).json()
        self.assertEqual(result["reason_code"], "HOLD_OVERLAP")
        expect(form.get_by_role("alert")).to_contain_text("待领取预留")
        expect(form.get_by_role("list", name="重叠时段（北京时间）")).to_contain_text(
            "2026/12/31 15:05:00 – 2026/12/31 15:35:00",
        )
        self.assert_values(form, duration="30")
        form.get_by_role("button", name="查看等待选项").click()
        summary = form.get_by_role("region", name="核对等待申请")
        expect(summary).to_contain_text("服务器 A · GPU-A · 30 分钟")
        self.assertFalse(self.database(DeviceWait.objects.exists))

    def test_handoff_displays_public_value_or_pending_confirmation(self):
        self.database(
            DeviceUse.objects.create,
            device=self.card, user_id=self.accounts[DUAL], start_at=AT_10 - timedelta(hours=1),
            end_at=AT_10 + timedelta(hours=1), released_at=AT_10, release_pending_verification=True,
        )
        self.expected_usages = 1
        contact = self.database(GroupContact.objects.create, user_id=self.accounts[DUAL], value="公开的交接方式")
        for visible in (False, True):
            contact.visible_to_group = visible
            self.database(contact.save, update_fields=["visible_to_group"])
            form = self.immediate_form(risk=True)
            card = self.page.locator(f'[data-device-id="{self.card.pk}"]')
            expect(card.locator(".availability-status")).to_have_text("信息需确认")
            expect(card.locator('[data-reason="USE_OVERLAP"]')).to_have_count(0)
            card.locator(".availability-details summary").click()
            expected_contact = "公开的交接方式" if visible else "待确认"
            expect(card.locator('[data-reason="RELEASE_PENDING_VERIFICATION"]')).to_contain_text(expected_contact)
            self.assertEqual(self.submit_application(form, status=409).json()["reason_code"],
                             "RELEASE_PENDING_VERIFICATION")
            expect(form.get_by_role("alert")).to_contain_text("释放待核实")
            expect(form.get_by_text("交接联系人", exact=False)).to_contain_text(expected_contact)
        self.assertFalse(self.database(DeviceWait.objects.exists))

    def test_missing_optional_handoff_contact_shows_fallback(self):
        form = self.immediate_form()
        self.database(
            DeviceUse.objects.create,
            device=self.card, user_id=self.accounts[DUAL], start_at=AT_10 - timedelta(hours=2), end_at=AT_10,
        )
        self.expected_usages = 1

        def omit_contact(route):
            response = route.fetch()
            payload = response.json()
            del payload["contact"]
            route.fulfill(response=response, json=payload)

        self.page.route(APPLICATION_URL, omit_contact, times=1)
        self.submit_application(form, status=409)
        expect(form.get_by_text("交接联系人", exact=False)).to_contain_text("待确认")

    def test_200_without_usage_status_preserves_request_and_unknown_feedback(self):
        form = self.immediate_form()
        self.observe_original_request()

        def omit_usage_status(route):
            response = route.fetch()
            payload = response.json()
            del payload["usage"]["status"]
            route.fulfill(response=response, json=payload)

        self.page.route(APPLICATION_URL, omit_usage_status, times=1)
        result = self.submit_application(form).json()
        self.expected_usages = 1
        self.assertEqual(result["code"], "USE_CONFIRMED")
        expect(form.get_by_role("alert")).to_have_text("结果还没确认")
        expect(form.get_by_role("status")).to_have_count(0)
        expect(form.get_by_role("button", name="提交申请")).to_be_disabled()
        post, = self.page.evaluate("window.applicationPosts")
        self.assertEqual(result["request_id"], post["payload"]["request_id"])
        self.assertEqual(self.page.evaluate("key => JSON.parse(localStorage.getItem(key))", post["key"]), post["payload"])
        receipt = self.database(ScheduledApplication.objects.get, request_id=result["request_id"])
        self.assertEqual(receipt.result["usage"]["status"], "IN_USE")

    def test_queue_priority_waiting_option_keeps_original_queue_untouched(self):
        form = self.immediate_form(duration="90")
        booking = AT_1006 + timedelta(hours=1)
        self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[DUAL],
                      start_at=booking, end_at=booking + timedelta(hours=1))
        self.expected_reservations = 1
        self.database(
            DeviceWait.objects.create,
            device=self.card, user_id=self.accounts[DUAL], registered_at=AT_10, sequence=1, duration_minutes=50,
        )
        result = self.submit_application(form, status=409).json()
        self.assertEqual(result["reason_code"], "WAITING_PRIORITY")
        expect(form.get_by_role("alert")).to_contain_text("在先等待者")
        expect(form.get_by_role("list", name="重叠时段（北京时间）")).to_contain_text(
            "2026/12/31 11:06:00 – 2026/12/31 11:36:00",
        )
        form.get_by_role("button", name="查看等待选项").click()
        expect(form.get_by_role("region", name="核对等待申请")).to_be_visible()
        self.assertEqual(self.database(DeviceWait.objects.count), 1)
        self.assertEqual(self.database(ClaimHold.objects.count), 0)

    def test_original_post_stays_processing_and_timeout_preserves_uuid_without_replay(self):
        form = self.immediate_form()
        self.observe_original_request()
        entered, release, settled = Event(), Event(), Event()
        settle = reservations.settle

        def pause_confirmation(receipt, memory):
            entered.set()
            if not release.wait(20):
                raise TimeoutError("浏览器超时用例未解除屏障")
            result = settle(receipt, memory)
            settled.set()
            return result

        with patch("devices.reservations.settle", side_effect=pause_confirmation):
            form.get_by_role("button", name="提交申请").click()
            try:
                self.assertTrue(entered.wait(5))
                expect(form.get_by_role("status")).to_have_text("处理中")
                expect(search_form(self.page).get_by_role("button", name="查卡")).to_be_disabled()
                expect(form.get_by_role("alert")).to_have_text("结果还没确认", timeout=15_000)
                self.assert_values(form)
                post, = self.page.evaluate("window.applicationPosts")
                self.assertEqual(post["payload"], post["stored"])
                receipt = self.database(ScheduledApplication.objects.get, request_id=post["payload"]["request_id"])
                self.assertEqual(receipt.status, ScheduledApplication.Status.PROCESSING)
                self.assertFalse(self.database(DeviceUse.objects.exists))
            finally:
                release.set()
            self.assertTrue(settled.wait(5))
        self.expected_usages = 1
        self.database(receipt.refresh_from_db)
        self.assertEqual(receipt.result["code"], "USE_CONFIRMED")
        self.assertEqual(receipt.original_payload, post["payload"])
        self.assertEqual(self.page.evaluate("key => JSON.parse(localStorage.getItem(key))", post["key"]), post["payload"])
        expect(form.get_by_role("alert")).to_have_text("结果还没确认")
        expect(form.get_by_role("button", name="提交申请")).to_be_disabled()
        self.assertEqual(len(self.page.evaluate("window.applicationPosts")), 1)


if __name__ == "__main__":
    run_browser_tests(BrowserImmediateTests)
