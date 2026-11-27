"""以真实会话从已构建的查卡表单提交提前预约。"""

from datetime import datetime, timedelta
from threading import Event
from unittest.mock import patch

from playwright.sync_api import expect

from browser_application import (
    APPLICATION_URL,
    DUAL,
    MEMBER,
    RECEIVED_TIME,
    BrowserApplicationHarness,
    run_browser_tests,
)
from browser_search import search_form, set_filters, submit_search
from devices import reservations
from devices.models import ClaimHold, Reservation, ScheduledApplication


class BrowserReservationTests(BrowserApplicationHarness):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("devices.views.now", return_value=RECEIVED_TIME))
        self.enterContext(patch("devices.reservations.now", return_value=RECEIVED_TIME))
        self.login(MEMBER)

    def scheduled_form(self, start="2026-12-31T15:40", duration="30"):
        set_filters(self.page, "16.5", duration, start)
        submit_search(self.page)
        return self.open_application("提前预约")

    def saved_before_dispatch(self):
        self.page.evaluate("""() => {
          const fetchNative = window.fetch
          window.applicationPosts = []
          window.fetch = (url, options) => {
            if (url === '/api/applications/') {
              const payload = JSON.parse(options.body)
              const accountId = options.headers['X-Application-Account']
              const storageKey = `gpu:scheduled-application:${accountId}:${payload.request_id}`
              window.applicationPosts.push({payload, stored: JSON.parse(localStorage.getItem(storageKey))})
            }
            return fetchNative(url, options)
          }
        }""")

    def storage_key(self, request_id):
        return f"gpu:scheduled-application:{self.accounts[MEMBER]}:{request_id}"

    def saved_payload(self, request_id):
        return self.page.evaluate("key => JSON.parse(localStorage.getItem(key))", self.storage_key(request_id))

    def assert_feedback_on_revert(self, form, feedback, text):
        duration = form.get_by_label("预计使用时长（分钟）")
        submit = form.get_by_role("button", name="提交申请")
        expect(submit).to_be_disabled()
        duration.fill("31")
        expect(feedback).to_have_count(0)
        expect(submit).to_be_enabled()
        duration.fill("30")
        expect(feedback).to_contain_text(text)
        expect(submit).to_be_disabled()

    def test_success_shows_number_card_and_beijing_period_and_survives_refresh(self):
        form = self.scheduled_form()
        self.saved_before_dispatch()
        result = self.submit_application(form).json()
        self.expected_reservations = 1
        reservation = result["reservation"]
        status = form.get_by_role("status")
        expect(status).to_contain_text("预约已确认")
        expect(status).to_contain_text(f"预约编号 {reservation['id']} · 服务器 A · GPU-A")
        expect(status).to_contain_text("2026/12/31 15:40:00 – 2026/12/31 16:10:00")
        self.assert_feedback_on_revert(form, status, "预约已确认")
        self.assertIsNone(self.saved_payload(result["request_id"]))
        observed = self.page.evaluate("window.applicationPosts")
        self.assertEqual(observed, [{"payload": observed[0]["payload"], "stored": observed[0]["payload"]}])
        intake = self.database(ScheduledApplication.objects.get, request_id=result["request_id"])
        self.assertEqual(intake.original_payload, observed[0]["payload"])
        self.assertEqual(intake.result, result)
        self.assertEqual(intake.reservation_id, reservation["id"])
        self.page.reload()
        expect(self.page.get_by_text(MEMBER, exact=True)).to_be_visible()
        set_filters(self.page, "16.5", "30", "2026-12-31T15:40")
        refreshed = submit_search(self.page).json()
        self.assertEqual(refreshed["matches"][0]["availability"]["reasons"][0]["code"], "RESERVATION_OVERLAP")

    def test_submitting_after_new_hold_shows_only_actual_intersection_and_keeps_inputs(self):
        form = self.scheduled_form()
        start = RECEIVED_TIME.replace(hour=7, minute=0)
        self.database(
            ClaimHold.objects.create,
            device=self.card, user_id=self.accounts[DUAL], start_at=start, end_at=start + timedelta(hours=1),
            visible_at=RECEIVED_TIME, expires_at=RECEIVED_TIME + timedelta(minutes=10),
        )
        self.expected_holds = 1
        result = self.submit_application(form, status=409).json()
        self.assertEqual((result["reason_code"], result["conflicts"][0]["overlap"]), ("HOLD_OVERLAP", {
            "start_at": "2026-12-31T07:40:00+00:00", "end_at": "2026-12-31T08:00:00+00:00",
        }))
        expect(form.get_by_role("alert")).to_contain_text("待领取预留")
        expect(form.get_by_role("list", name="重叠时段（北京时间）")).to_contain_text(
            "2026/12/31 15:40:00 – 2026/12/31 16:00:00",
        )
        self.assert_values(form, duration="30")
        expect(form.get_by_label("开始时间", exact=False)).to_have_value("2026-12-31T15:40")
        self.assertEqual(self.database(ScheduledApplication.objects.get, request_id=result["request_id"]).result, result)
        self.assertIsNone(self.saved_payload(result["request_id"]))

    def test_newly_committed_reservation_conflict_keeps_draft_and_shows_intersection(self):
        form = self.scheduled_form()
        start = datetime.fromisoformat("2026-12-31T07:55:00+00:00")
        self.database(
            Reservation.objects.create,
            device=self.card, user_id=self.accounts[DUAL], start_at=start, end_at=start + timedelta(hours=1),
        )
        self.expected_reservations = 1
        result = self.submit_application(form, status=409).json()
        self.assertEqual((result["reason_code"], result["conflicts"][0]["overlap"]), ("RESERVATION_OVERLAP", {
            "start_at": "2026-12-31T07:55:00+00:00", "end_at": "2026-12-31T08:10:00+00:00",
        }))
        expect(form.get_by_role("alert")).to_have_text("与已确认预约重叠")
        expect(form.get_by_role("list", name="重叠时段（北京时间）")).to_contain_text(
            "2026/12/31 15:55:00 – 2026/12/31 16:10:00",
        )
        self.assert_values(form, duration="30")
        expect(form.get_by_label("开始时间", exact=False)).to_have_value("2026-12-31T15:40")

    def test_recheck_clock_rejects_past_start_as_field_error_and_keeps_draft(self):
        form = self.scheduled_form()
        checked_at = datetime.fromisoformat("2026-12-31T07:40:01+00:00")
        with patch("devices.reservations.now", return_value=checked_at):
            result = self.submit_application(form, status=409).json()
        self.assertEqual(result["reason_code"], "START_IN_PAST")
        start = form.get_by_label("开始时间", exact=False)
        expect(start).to_have_attribute("aria-invalid", "true")
        expect(start).to_have_value("2026-12-31T15:40")
        expect(form.locator("#application-start-error")).to_have_text("请重新选择开始时间")
        self.assert_values(form, duration="30")

    def test_inclusive_window_and_duration_boundaries_from_form(self):
        form = self.scheduled_form(start="2027-01-07T13:07", duration="481")
        response = self.submit_application(form, status=400)
        result = response.json()
        self.assertEqual(result["field_errors"], {
            "start_at": "开始时间超出提前预约窗口", "duration_minutes": "申请时长超限",
        })
        self.assert_values(form, duration="481")
        start = form.get_by_label("开始时间", exact=False)
        expect(start).to_have_value("2027-01-07T13:07")
        expect(start).to_have_attribute("aria-invalid", "true")
        self.assertIsNone(self.saved_payload(response.request.post_data_json["request_id"]))
        start.fill("2027-01-07T13:06")
        form.get_by_label("预计使用时长（分钟）").fill("480")
        result = self.submit_application(form).json()
        self.expected_reservations = 1
        self.assertEqual(result["reservation"]["end_at"], "2027-01-07T13:06:00+00:00")
        expect(form.get_by_role("status")).to_contain_text("预约已确认")

    def test_slow_intake_displays_processing_until_original_post_confirms(self):
        form = self.scheduled_form()
        entered, release = Event(), Event()
        original = reservations.record_intake

        def delayed_intake(application, payload):
            entered.set()
            if not release.wait(15):
                raise TimeoutError("slow intake test did not release")
            return original(application, payload)

        with patch("devices.reservations.record_intake", side_effect=delayed_intake):
            with self.page.expect_response(APPLICATION_URL) as response:
                form.get_by_role("button", name="提交申请").click()
                try:
                    self.assertTrue(entered.wait(5))
                    expect(form.get_by_role("status")).to_have_text("处理中")
                    expect(search_form(self.page).get_by_label("最低总显存（GB）")).to_be_disabled()
                    expect(form.get_by_role("button", name="关闭申请")).to_be_disabled()
                    self.assertFalse(self.database(ScheduledApplication.objects.exists))
                finally:
                    release.set()
        self.assertEqual(response.value.json()["code"], "RESERVATION_CONFIRMED")
        self.expected_reservations = 1
        expect(form.get_by_role("status")).to_contain_text("预约已确认")

    def test_scheduled_preflight_keeps_search_locked_while_waiting_for_csrf(self):
        form = self.scheduled_form()
        self.page.evaluate("""() => {
          const fetchNative = window.fetch
          window.fetch = (url, options) => {
            if (url !== '/api/auth/csrf/') return fetchNative(url, options)
            return new Promise(resolve => { window.releaseCsrf = resolve })
              .then(() => fetchNative(url, options))
          }
        }""")
        form.get_by_role("button", name="提交申请").click()
        self.page.wait_for_function("typeof window.releaseCsrf === 'function'")
        expect(search_form(self.page).get_by_role("button", name="查卡")).to_be_disabled()
        expect(form.get_by_role("status")).to_have_text("处理中")
        self.assertFalse(self.database(ScheduledApplication.objects.exists))
        with self.page.expect_response(APPLICATION_URL) as application:
            self.page.evaluate("window.releaseCsrf()")
        self.assertEqual(application.value.json()["code"], "RESERVATION_CONFIRMED")
        self.expected_reservations = 1
        expect(search_form(self.page).get_by_role("button", name="查卡")).to_be_enabled()

    def test_browser_timeout_preserves_original_request_and_does_not_replay(self):
        form = self.scheduled_form()
        self.saved_before_dispatch()
        entered, release, settled = Event(), Event(), Event()
        original = reservations.settle

        def delayed_settle(intake, memory):
            entered.set()
            if not release.wait(25):
                raise TimeoutError("timeout test did not release")
            result = original(intake, memory)
            settled.set()
            return result

        with patch("devices.reservations.settle", side_effect=delayed_settle):
            form.get_by_role("button", name="提交申请").click()
            try:
                self.assertTrue(entered.wait(5))
                expect(form.get_by_role("status")).to_have_text("处理中")
                expect(form.get_by_role("alert")).to_have_text("结果还没确认", timeout=15_000)
                self.assert_values(form, duration="30")
                expect(form.get_by_label("开始时间", exact=False)).to_have_value("2026-12-31T15:40")
                observed = self.page.evaluate("window.applicationPosts")
                self.assertEqual(observed, [{"payload": observed[0]["payload"], "stored": observed[0]["payload"]}])
                record = self.database(ScheduledApplication.objects.get, request_id=observed[0]["payload"]["request_id"])
                self.assertEqual(record.status, ScheduledApplication.Status.PROCESSING)
                self.assertFalse(self.database(Reservation.objects.exists))
            finally:
                release.set()
            self.assertTrue(settled.wait(5))
        self.expected_reservations = 1
        self.database(record.refresh_from_db)
        self.assertEqual(record.original_payload, observed[0]["payload"])
        self.assertEqual(record.status, ScheduledApplication.Status.CONFIRMED)
        expect(form.get_by_role("alert")).to_have_text("结果还没确认")
        self.assert_feedback_on_revert(form, form.get_by_role("alert"), "结果还没确认")
        self.assertEqual(self.saved_payload(observed[0]["payload"]["request_id"]), observed[0]["payload"])
        self.assertEqual(len(self.page.evaluate("window.applicationPosts")), 1)

    def test_confirmation_with_wrong_request_number_is_unknown(self):
        form = self.scheduled_form()

        def mislabel_response(route):
            response = route.fetch()
            payload = response.json()
            payload["request_id"] = "00000000-0000-0000-0000-000000000000"
            route.fulfill(response=response, json=payload)

        self.page.route(APPLICATION_URL, mislabel_response, times=1)
        form.get_by_role("button", name="提交申请").click()
        expect(form.get_by_role("alert")).to_have_text("结果还没确认")
        self.expected_reservations = 1
        self.assert_values(form, duration="30")
        self.assertEqual(self.database(ScheduledApplication.objects.get).status, ScheduledApplication.Status.CONFIRMED)

    def test_storage_failure_sends_no_post(self):
        form = self.scheduled_form()
        self.saved_before_dispatch()
        self.page.evaluate("""() => {
          const save = Storage.prototype.setItem
          Storage.prototype.setItem = function (key, value) {
            if (key.startsWith('gpu:scheduled-application:')) throw new DOMException('full', 'QuotaExceededError')
            return save.call(this, key, value)
          }
        }""")
        form.get_by_role("button", name="提交申请").click()
        expect(form.get_by_role("alert")).to_have_text("无法保存原申请编号，请检查浏览器存储后重试")
        self.assertEqual(self.page.evaluate("window.applicationPosts"), [])
        self.assertFalse(self.database(ScheduledApplication.objects.exists))
        self.assert_values(form, duration="30")

    def test_malformed_conflict_lists_are_unknown_and_preserve_original_payload(self):
        form = self.scheduled_form()
        valid = {
            "code": "RESERVATION_OVERLAP", "message": "与已确认预约重叠",
            "overlap": {"start_at": "2026-12-31T07:40:00+00:00", "end_at": "2026-12-31T08:00:00+00:00"},
        }
        for i, invalid in enumerate((
            [],
            [valid | {"overlap": {"start_at": "2026-12-31T08:00:00+00:00", "end_at": "2026-12-31T07:40:00+00:00"}}],
            [valid | {"overlap": {"start_at": "2026-12-31T07:39:59+00:00", "end_at": "2026-12-31T08:00:00+00:00"}}],
            [valid, valid | {"overlap": {"start_at": "invalid", "end_at": "2026-12-31T08:00:00+00:00"}}],
        )):
            def malformed(route):
                route.fulfill(status=409, json={
                    "code": "RESERVATION_REJECTED", "reason_code": "RESERVATION_OVERLAP", "sequence": 1,
                    "request_id": route.request.post_data_json["request_id"], "message": "与已确认预约重叠",
                    "conflicts": invalid,
                })

            form.get_by_label("预计使用时长（分钟）").fill(str(30 + i))
            self.page.route(APPLICATION_URL, malformed, times=1)
            with self.page.expect_response(APPLICATION_URL) as response:
                form.get_by_role("button", name="提交申请").click()
            expect(form.get_by_role("alert")).to_have_text("结果还没确认")
            expect(form.get_by_role("list", name="重叠时段（北京时间）")).to_have_count(0)
            payload = response.value.request.post_data_json
            self.assertEqual(self.saved_payload(payload["request_id"]), payload)

    def test_duplicate_response_preserves_saved_request(self):
        form = self.scheduled_form()
        original = self.submit_application(form).json()
        self.expected_reservations = 1
        expect(form.get_by_role("status")).to_contain_text("预约已确认")
        self.page.evaluate("id => { crypto.randomUUID = () => id }", original["request_id"])
        form.get_by_label("预计使用时长（分钟）").fill("31")
        response = self.submit_application(form, status=409)
        self.assertEqual(response.json()["code"], "REQUEST_ID_ALREADY_USED")
        expect(form.get_by_role("alert")).to_have_text("该请求编号已使用")
        self.assertEqual(self.saved_payload(original["request_id"]), response.request.post_data_json)
        self.assertEqual(self.database(ScheduledApplication.objects.count), 1)

    def test_csrf_denial_retains_original_identity_with_safe_recovery(self):
        form = self.scheduled_form()
        self.page.route(APPLICATION_URL, lambda route: route.fulfill(status=403, json={
            "code": "CSRF_FAILED", "message": "请求校验失败，请重试",
        }), times=1)
        response = self.submit_application(form, status=403)
        key = self.storage_key(response.request.post_data_json["request_id"])
        self.page.wait_for_function("key => localStorage.getItem(key) !== null", arg=key)
        self.assertFalse(self.database(ScheduledApplication.objects.exists))
        panel = self.page.get_by_role("region", name="原申请查询与重试")
        panel.get_by_role("button", name="查询原申请", exact=True).click()
        expect(panel.get_by_text("未找到服务器原记录，结果仍未知。可用原编号和原参数重新发送。")).to_be_visible()
        with self.page.expect_response(APPLICATION_URL) as resent:
            panel.get_by_role("button", name="用原编号重新发送", exact=True).click()
        self.assertEqual(resent.value.request.post_data_json, response.request.post_data_json)
        self.assertEqual(resent.value.status, 200)
        self.expected_reservations = 1


if __name__ == "__main__":
    run_browser_tests(BrowserReservationTests)
