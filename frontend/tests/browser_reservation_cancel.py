"""以真实会话、Chromium 和独立 PostgreSQL 验收预约取消。"""

from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from playwright.sync_api import expect

from browser_application import DUAL, MEMBER, RECEIVED_TIME, BrowserApplicationHarness, run_browser_tests
from browser_search import set_filters, submit_search
from devices.models import Device, Reservation, ReservationCancellationMatch, ScheduledApplication


class BrowserReservationCancelTests(BrowserApplicationHarness):
    def setUp(self):
        super().setUp()
        self.start = RECEIVED_TIME.replace(hour=6, minute=0)
        self.view_clock = self.enterContext(patch("devices.views.now", return_value=RECEIVED_TIME))
        self.cancel_clock = self.enterContext(patch("devices.cancellations.now", return_value=RECEIVED_TIME))
        self.enterContext(patch("devices.reservations.now", return_value=RECEIVED_TIME))

    def reserve(self, user=MEMBER, *, device=None, start=None):
        start = start or self.start
        self.expected_reservations += 1
        return self.database(
            Reservation.objects.create, user_id=self.accounts[user], device=device or self.card,
            start_at=start, end_at=start + timedelta(hours=2), min_memory_gb="16.5",
        )

    def panel(self):
        return self.page.get_by_role("region", name="我的预约")

    def open_cancel(self):
        self.panel().get_by_role("button", name="取消预约", exact=True).click()
        return self.panel().locator(".reservation-cancellation")

    def submit_cancel(self, form, reservation, *, status=200):
        with self.page.expect_response(f"**/api/reservations/{reservation.pk}/cancel/") as result:
            form.get_by_role("button", name="确认取消", exact=True).click()
        response = result.value
        self.assertEqual(response.status, status, response.text())
        self.assertEqual(response.request.method, "POST")
        self.assertEqual(response.request.headers["x-application-account"], str(self.accounts[MEMBER]))
        self.assertIn("x-csrftoken", response.request.headers)
        return response

    def queried_reservation_codes(self):
        response = submit_search(self.page).json()
        target = next(item for item in response["matches"] if item["id"] == self.card.pk)
        return [reason["code"] for reason in target["availability"]["reasons"]]

    def test_cancel_after_start_releases_occupancy_and_keeps_receipt(self):
        self.login(MEMBER)
        set_filters(self.page, "16.5", "120", "2026-12-31T14:00")
        submit_search(self.page)
        original = self.submit_application(self.open_application("提前预约")).json()
        self.expected_reservations = 1
        record = self.database(Reservation.objects.get, pk=original["reservation"]["id"])
        after_start = self.start + timedelta(minutes=5)
        self.view_clock.return_value = after_start
        self.cancel_clock.return_value = after_start
        self.clock.return_value = after_start
        set_filters(self.page, "16.5", "110", "2026-12-31T14:10")
        self.assertIn("RESERVATION_OVERLAP", self.queried_reservation_codes())
        with self.page.expect_response("**/api/reservations/"):
            self.panel().get_by_role("button", name="刷新预约").click()
        expect(self.panel().get_by_role("button", name="修改预约", exact=True)).to_have_count(0)
        form = self.open_cancel()
        self.page.wait_for_function("!!document.activeElement.closest('.reservation-cancellation')")
        form.get_by_role("button", name="关闭取消", exact=True).click()
        expect(self.panel().get_by_role("button", name="取消预约", exact=True)).to_be_focused()
        form = self.open_cancel()
        result = self.submit_cancel(form, record).json()
        cancelled = result["reservation"]
        self.assertEqual((cancelled["id"], cancelled["status"], cancelled["cancelled_at"]),
                         (record.pk, "CANCELLED", after_start.isoformat()))
        self.assertEqual((cancelled["start_at"], cancelled["end_at"]),
                         (record.start_at.isoformat(), record.end_at.isoformat()))
        expect(self.panel().get_by_text(f"预约 #{record.pk} · 已取消")).to_be_visible()
        self.assertNotIn("RESERVATION_OVERLAP", self.queried_reservation_codes())
        saved = self.database(ScheduledApplication.objects.get, request_id=original["request_id"])
        self.assertEqual(saved.result, original)
        self.assertEqual(self.database(ReservationCancellationMatch.objects.filter(reservation=record).count), 1)

    def test_old_cancel_confirmation_rejects_moved_reservation_and_refresh_requires_confirmation(self):
        record = self.reserve()
        new_card = self.database(
            Device.objects.create, server_id=self.card.server_id, gpu_identifier="GPU-D", memory_gb=24,
        )
        self.login(MEMBER)
        old_form = self.open_cancel()
        session = self.page.context.request
        csrf = session.get(f"{self.live_server_url}/api/auth/csrf/").json()["csrf_token"]
        changed = session.patch(
            f"{self.live_server_url}/api/reservations/{record.pk}/",
            headers={"X-CSRFToken": csrf, "X-Application-Account": str(self.accounts[MEMBER])},
            data={
                "device_id": new_card.pk, "version": record.version, "request_id": str(uuid4()),
                "start_at": "2026-12-31T16:00:00+08:00", "duration_minutes": "60",
            },
        )
        self.assertEqual(changed.status, 200, changed.text())
        stale = self.submit_cancel(old_form, record, status=409).json()
        self.assertEqual(stale["code"], "STALE_RESERVATION")
        expect(self.panel().get_by_role("alert")).to_contain_text("刷新")
        saved = self.database(Reservation.objects.get, pk=record.pk)
        self.assertEqual((saved.status, saved.device_id), ("CONFIRMED", new_card.pk))
        with self.page.expect_response("**/api/reservations/"):
            self.panel().get_by_role("button", name="刷新预约").click()
        expect(self.panel().get_by_text("服务器 A · GPU-D", exact=True)).to_be_visible()
        expect(self.panel().get_by_role("button", name="确认取消")).to_have_count(0)
        sent = self.submit_cancel(self.open_cancel(), saved).request.post_data_json
        self.assertEqual(sent["version"], saved.version)

    def test_lost_response_refreshes_without_resubmitting_cancellation(self):
        record = self.reserve()
        self.reserve(user=DUAL, start=self.start + timedelta(hours=3))
        self.login(MEMBER)
        form = self.open_cancel()
        completed = []
        packets = []
        self.page.on("request", lambda request: packets.append(request)
                     if request.method == "POST" and request.url.endswith(f"/{record.pk}/cancel/") else None)

        def lose_response(route):
            upstream = route.fetch()
            completed.append(upstream.status)
            route.abort("timedout")

        self.page.route(f"**/api/reservations/{record.pk}/cancel/", lose_response, times=1)
        form.get_by_role("button", name="确认取消", exact=True).click()
        expect(self.panel().get_by_role("alert")).to_contain_text("还没确认")
        with self.page.expect_response("**/api/reservations/"):
            self.panel().get_by_role("button", name="刷新预约").click()
        expect(self.panel().get_by_text(f"预约 #{record.pk} · 已取消")).to_be_visible()
        expect(self.panel().get_by_role("button", name="取消预约", exact=True)).to_have_count(0)
        self.assertEqual(completed, [200])
        self.assertEqual(len(packets), 1)
        self.assertEqual(self.database(ReservationCancellationMatch.objects.filter(reservation=record).count), 1)

    def test_contradictory_receipt_requires_refresh_and_fresh_confirmation(self):
        record = self.reserve()
        self.login(MEMBER)
        own = self.page.context.request.get(f"{self.live_server_url}/api/reservations/").json()["reservations"][0]
        cancelled = {
            **own, "status": "CANCELLED", "version": record.version + 1, "can_edit": False,
            "can_cancel": False, "cancelled_at": RECEIVED_TIME.isoformat(),
        }
        attempts = []
        path = f"/api/reservations/{record.pk}/cancel/"
        self.page.on("request", lambda request: attempts.append(request)
                     if request.method == "POST" and request.url.endswith(path) else None)
        for count, errors in enumerate((
            {"id": record.pk + 1},
            {"end_at": (record.end_at + timedelta(minutes=1)).isoformat()},
        ), start=1):
            with self.subTest(errors=errors):
                self.page.route(f"**{path}", lambda route: route.fulfill(json={
                    "code": "RESERVATION_CANCELLED", "message": "预约已取消",
                    "reservation": {**cancelled, **errors},
                }), times=1)
                form = self.open_cancel()
                self.submit_cancel(form, record)
                expect(self.panel().get_by_role("alert")).to_contain_text("还没确认")
                expect(self.panel().get_by_role("button", name="修改预约")).to_be_disabled()
                expect(self.panel().get_by_role("button", name="取消预约", exact=True)).to_be_disabled()
                with self.page.expect_response("**/api/reservations/"):
                    self.panel().get_by_role("button", name="刷新预约").click()
                expect(self.panel().get_by_text(f"预约 #{record.pk} · 已确认")).to_be_visible()
                expect(self.panel().get_by_role("button", name="取消预约", exact=True)).to_be_enabled()
                expect(form).to_have_count(0)
                self.assertEqual(len(attempts), count)
        self.submit_cancel(self.open_cancel(), record)
        expect(self.panel().get_by_text(f"预约 #{record.pk} · 已取消")).to_be_visible()
        self.assertEqual(len(attempts), 3)

    def test_rotated_csrf_does_not_cancel_and_hides_the_previous_account(self):
        original = self.reserve()
        own = self.reserve(user=DUAL, start=self.start + timedelta(hours=3))
        self.login(MEMBER)
        form = self.open_cancel()
        self.page.evaluate("""() => {
          const fetchNative = window.fetch
          window.fetch = (url, options) => {
            if (!url.endsWith('/cancel/')) return fetchNative(url, options)
            return new Promise(resolve => { window.releaseCancel = resolve })
              .then(() => fetchNative(url, options))
          }
        }""")
        form.get_by_role("button", name="确认取消", exact=True).click()
        self.page.wait_for_function("typeof window.releaseCancel === 'function'")
        self.switch_account(DUAL)
        with self.page.expect_response(f"**/api/reservations/{original.pk}/cancel/") as rejected:
            self.page.evaluate("window.releaseCancel()")
        self.assertEqual((rejected.value.status, rejected.value.json()["code"]), (403, "CSRF_FAILED"))
        expect(self.panel().get_by_text(f"预约 #{own.pk} · 已确认")).to_be_visible()
        expect(self.panel().get_by_text(f"预约 #{original.pk} · 已确认")).to_have_count(0)
        expect(form).to_have_count(0)
        saved = self.database(Reservation.objects.get, pk=original.pk)
        self.assertEqual((saved.status, saved.version, saved.cancelled_at), ("CONFIRMED", original.version, None))


if __name__ == "__main__":
    run_browser_tests(BrowserReservationCancelTests)
