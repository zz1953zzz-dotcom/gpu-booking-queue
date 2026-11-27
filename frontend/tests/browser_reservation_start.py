"""在 Chromium 和隔离 PostgreSQL 中验收登记开始流程。"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from playwright.sync_api import expect

from browser_application import DUAL, MEMBER, RECEIVED_TIME, BrowserApplicationHarness, run_browser_tests
from browser_search import set_filters, submit_search
from devices import starts
from devices.models import DeviceIssue, DeviceUse, Reservation, ReservationStartRequest


class BrowserReservationStartTests(BrowserApplicationHarness):
    def setUp(self):
        super().setUp()
        self.start = RECEIVED_TIME.replace(hour=6, minute=0)
        self.end = self.start + timedelta(hours=2)
        self.start_clock = self.enterContext(patch("devices.starts.now"))
        publish_ingress = starts.lock_ingress
        self.enterContext(patch.object(starts, "lock_ingress", side_effect=lambda pk: publish_ingress(
            pk, received_at=self.start_clock.return_value,
        )))
        self.view_clock = self.enterContext(patch("devices.views.now"))
        self.at(self.start + timedelta(minutes=10))

    def at(self, timestamp):
        self.start_clock.return_value = timestamp
        self.view_clock.return_value = timestamp
        self.clock.return_value = timestamp

    def reserve(self):
        self.expected_reservations += 1
        return self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[MEMBER],
                             start_at=self.start, end_at=self.end, min_memory_gb="16.5")

    def panel(self):
        return self.page.get_by_role("region", name="我的预约")

    def start_form(self):
        self.panel().get_by_role("button", name="开始使用", exact=True).click()
        return self.panel().get_by_role("region", name="登记开始", exact=False)

    def submit_start(self, form, record, status=200):
        with self.page.expect_response(f"**/api/reservations/{record.pk}/start/") as completed:
            form.get_by_role("button", name="确认开始").click()
        response = completed.value
        self.assertEqual(response.status, status, response.text())
        self.assertIn("x-csrftoken", response.request.headers)
        self.assertEqual(response.request.headers["x-application-account"], str(self.accounts[MEMBER]))
        return response

    def refresh_reservations(self):
        with self.page.expect_response("**/api/reservations/") as result:
            self.panel().get_by_role("button", name="刷新预约").click()
        return result.value.json()["reservations"]

    def test_register_start_displays_usage_end_and_keeps_original_period(self):
        record = self.reserve()
        self.login(MEMBER)
        form = self.start_form()
        form.get_by_label("预计结束", exact=False).fill("2026-12-31T15:45")
        result = self.submit_start(form, record).json()
        self.expected_usages = 1
        self.assertEqual(result["reservation"]["id"], record.pk)
        self.assertEqual((result["reservation"]["start_at"], result["reservation"]["end_at"]),
                         (record.start_at.isoformat(), record.end_at.isoformat()))
        usage = result["usage"]
        self.assertEqual((usage["reservation_id"], usage["start_at"], usage["end_at"]),
                         (record.pk, (self.start + timedelta(minutes=10)).isoformat(), self.end.isoformat()))
        expect(self.panel().get_by_text(f"预约 #{record.pk} · 使用中")).to_be_visible()
        usage_panel = self.page.get_by_role("region", name="我的用卡")
        expect(usage_panel.get_by_text(f"用卡 #{usage['id']} · 使用中")).to_be_visible()
        expect(self.panel().get_by_text("确认用卡至", exact=False)).to_contain_text("16:00:00")
        expect(self.panel().get_by_text("预计结束", exact=False)).to_contain_text("15:45:00")
        expect(form).to_have_count(0)
        expect(self.panel().get_by_role("button", name="取消预约", exact=True)).to_have_count(0)
        set_filters(self.page, "16.5", "30", "2026-12-31T14:20")
        data = submit_search(self.page).json()
        card = next(item for item in data["matches"] if item["id"] == self.card.pk)
        codes = [reason["code"] for reason in card["availability"]["reasons"]]
        self.assertIn("USE_OVERLAP", codes)
        self.assertNotIn("RESERVATION_OVERLAP", codes)

    def test_refresh_reports_last_blocker_recovery_and_allows_start(self):
        record = self.reserve()
        self.database(DeviceIssue.objects.create, device=self.card, kind=DeviceIssue.Kind.FAULT,
                      start_at=self.start + timedelta(minutes=5), end_at=self.start + timedelta(minutes=20))
        prior = self.database(
            DeviceUse.objects.create, device=self.card, user_id=self.accounts[DUAL],
            start_at=self.start - timedelta(hours=1), end_at=self.start,
            released_at=self.start + timedelta(minutes=19), release_pending_verification=True,
        )
        self.expected_usages = 1
        self.at(self.start + timedelta(minutes=21))
        self.login(MEMBER)
        expect(self.panel().get_by_text(f"预约 #{record.pk} · 交接受阻")).to_be_visible()
        expect(self.panel().get_by_role("button", name="开始使用", exact=True)).to_have_count(0)
        recovered = self.start + timedelta(minutes=25)
        self.database(DeviceUse.objects.filter(pk=prior.pk).update,
                      release_pending_verification=False, release_verified_at=recovered)
        self.at(recovered + timedelta(minutes=1))
        visible = self.refresh_reservations()[0]
        self.assertEqual(visible["recovery_at"], recovered.isoformat())
        self.assertEqual(visible["registration_deadline"], (recovered + timedelta(minutes=15)).isoformat())
        expect(self.panel().get_by_text("登记截止", exact=False)).to_contain_text("14:40:00")
        self.assertEqual(self.submit_start(self.start_form(), record).json()["code"], "RESERVATION_STARTED")
        self.expected_usages = 2

    def test_lost_start_response_is_read_back_without_automatic_submission(self):
        record = self.reserve()
        self.login(MEMBER)
        path = f"/api/reservations/{record.pk}/start/"
        requests = []
        upstream = []
        self.page.on("request", lambda request: requests.append(request)
                     if request.method == "POST" and request.url.endswith(path) else None)

        def discard_reply(route):
            upstream.append(route.fetch().status)
            route.abort("timedout")

        self.page.route(f"**{path}", discard_reply, times=1)
        self.start_form().get_by_role("button", name="确认开始").click()
        expect(self.panel().get_by_role("alert")).to_contain_text("还没确认")
        self.expected_usages = 1
        result = self.refresh_reservations()[0]
        self.assertEqual(result["status"], "STARTED")
        expect(self.panel().get_by_text(f"预约 #{record.pk} · 使用中")).to_be_visible()
        usage_panel = self.page.get_by_role("region", name="我的用卡")
        expect(usage_panel.get_by_text(f"用卡 #{result['usage']['id']} · 使用中")).to_be_visible()
        self.assertEqual((len(requests), upstream), (1, [200]))

    def test_open_panel_enables_start_when_server_window_opens(self):
        self.reserve()
        self.at(self.start - timedelta(seconds=1))
        self.login(MEMBER)
        start_button = self.panel().get_by_role("button", name="开始使用", exact=True)
        expect(self.panel().get_by_text("已确认", exact=False)).to_be_visible()
        expect(start_button).to_have_count(0)
        self.at(self.start)
        expect(start_button).to_be_enabled(timeout=8500)

    def test_cutoff_rejection_has_definitive_message_and_refreshes(self):
        record = self.reserve()
        self.login(MEMBER)
        form = self.start_form()
        self.at(self.start + timedelta(minutes=15))
        with self.page.expect_response("**/api/reservations/") as refreshed:
            rejected = self.submit_start(form, record, status=409).json()
        self.assertEqual(rejected["reason_code"], "REGISTRATION_DEADLINE_PASSED")
        self.assertFalse(refreshed.value.json()["reservations"][0]["can_start"])
        expect(self.panel().get_by_role("alert")).to_have_text("预约已过登记截止")
        expect(self.panel().get_by_role("button", name="开始使用", exact=True)).to_have_count(0)

    def test_unknown_result_with_no_visible_receipt_keeps_start_disabled(self):
        record = self.reserve()
        self.login(MEMBER)
        path = f"**/api/reservations/{record.pk}/start/"
        self.page.route(path, lambda route: route.abort("timedout"), times=1)
        self.start_form().get_by_role("button", name="确认开始").click()
        expect(self.panel().get_by_role("alert")).to_contain_text("还没确认")
        current = self.refresh_reservations()[0]
        self.assertTrue(current["can_start"])
        self.assertFalse(current["start_pending"])
        expect(self.panel().get_by_role("button", name="开始使用", exact=True)).to_be_disabled()

    def test_real_pending_response_is_shown_immediately_and_allows_retry_when_settled(self):
        self.assert_start_reopens_after_processing(deliver_pending=True)

    def test_uncertain_result_reopens_after_observed_processing_settles(self):
        self.assert_start_reopens_after_processing(deliver_pending=False)

    def assert_start_reopens_after_processing(self, *, deliver_pending):
        record = self.reserve()
        self.at(self.start + timedelta(minutes=14, seconds=50))
        self.page.clock.install(time=self.start)
        self.page.clock.pause_at(self.start + timedelta(seconds=1))
        self.login(MEMBER)
        entered, resume = Event(), Event()
        observed = {}

        def hold_recheck(_receipt):
            entered.set()
            self.assertTrue(resume.wait(12))
            return "RECHECK_FAILED", "本次复检失败，可重新提交"

        def send_original(url, payload, headers):
            try:
                response = urlopen(Request(url, data=payload, headers=headers), timeout=15)
            except HTTPError as failure:
                response = failure
            with response:
                return response.status, json.load(response)

        with patch.object(starts, "perform_start_recheck", side_effect=hold_recheck), ThreadPoolExecutor() as pool:
            def hold_or_replay(route):
                request = route.request
                headers = {key: value for key, value in request.all_headers().items()
                           if key in {"cookie", "content-type", "origin", "x-csrftoken", "x-application-account"}}
                observed["request_id"] = request.post_data_json["request_id"]
                observed["original"] = pool.submit(send_original, request.url, request.post_data_buffer, headers)
                self.assertTrue(entered.wait(6))
                if deliver_pending:
                    response = route.fetch()
                    route.fulfill(response=response)
                else:
                    route.abort("timedout")

            endpoint = f"**/api/reservations/{record.pk}/start/"
            self.page.route(endpoint, hold_or_replay, times=1)
            form = self.start_form()
            pending_row = self.panel().get_by_text(f"预约 #{record.pk} · 登记处理中")
            try:
                if deliver_pending:
                    pending = self.submit_start(form, record, status=202).json()
                    self.assertEqual(pending["request_id"], observed["request_id"])
                    self.assertEqual(pending["code"], "RESERVATION_START_PENDING")
                    expect(pending_row).to_be_visible()
                    expect(self.panel().get_by_role("alert")).to_have_count(0)
                else:
                    form.get_by_role("button", name="确认开始").click()
                    expect(self.panel().get_by_role("alert")).to_contain_text("还没确认")
                    self.assertTrue(self.refresh_reservations()[0]["start_pending"])
                    expect(pending_row).to_be_visible()
                receipt = self.database(ReservationStartRequest.objects.get, request_id=observed["request_id"])
                self.assertEqual(receipt.status, "PROCESSING")
            finally:
                resume.set()
            original_status, original_result = observed["original"].result(timeout=8)

        self.assertEqual((original_status, original_result["reason_code"]), (409, "RECHECK_FAILED"))
        settled = self.database(ReservationStartRequest.objects.get, request_id=observed["request_id"])
        self.assertEqual((settled.status, settled.result), ("REJECTED", original_result))
        self.at(self.start + timedelta(minutes=14, seconds=51))
        refreshed = self.refresh_reservations()[0]
        self.assertEqual((refreshed["start_pending"], refreshed["can_start"]), (False, True))
        expect(self.panel().get_by_role("button", name="开始使用", exact=True)).to_be_enabled()
        confirmed = self.submit_start(self.start_form(), record).json()
        self.expected_usages = 1
        self.assertNotEqual(confirmed["request_id"], observed["request_id"])
        self.assertEqual(confirmed["usage"]["reservation_id"], record.pk)
        expect(self.panel().get_by_text(f"预约 #{record.pk} · 使用中")).to_be_visible()
        if os.getenv("STORY26_EVIDENCE"):
            print("STORY26_BROWSER " + json.dumps({
                "initial_reply": pending if deliver_pending else "连接中断",
                "display_while_processing": "登记处理中",
                "original_rejection": original_result,
                "original_persisted_status": settled.status,
                "start_pending_after_settlement": refreshed["start_pending"],
                "can_start_after_settlement": refreshed["can_start"],
                "remaining_registration_seconds": 9,
                "retry_confirmation": confirmed,
                "usage_count": 1,
            }, ensure_ascii=False), flush=True)

    def test_specific_rejection_survives_refresh_after_handoff_recovers(self):
        record = self.reserve()
        self.login(MEMBER)
        form = self.start_form()

        def clear_before_reply(route):
            issue = self.database(DeviceIssue.objects.create, device=self.card, kind=DeviceIssue.Kind.FAULT,
                                  start_at=self.start + timedelta(minutes=4))
            response = route.fetch()
            recovered = self.start + timedelta(minutes=10, seconds=1)
            self.database(DeviceIssue.objects.filter(pk=issue.pk).update,
                          recovered_at=recovered, status=DeviceIssue.Status.INACTIVE)
            self.at(recovered)
            route.fulfill(response=response)

        self.page.route(f"**/api/reservations/{record.pk}/start/", clear_before_reply, times=1)
        with self.page.expect_response("**/api/reservations/") as refreshed:
            reply = self.submit_start(form, record, status=409).json()
        self.assertEqual(reply["reason_code"], "HANDOFF_BLOCKED")
        self.assertEqual([reason["code"] for reason in reply["blockers"]], ["FAULT"])
        self.assertEqual(refreshed.value.json()["reservations"][0]["start_blockers"], [])
        expect(self.panel().get_by_role("alert")).to_contain_text("设备故障")
        expect(self.panel().get_by_role("button", name="开始使用", exact=True)).to_be_enabled()


if __name__ == "__main__":
    run_browser_tests(BrowserReservationStartTests)
