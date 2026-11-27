"""在 Chromium 和隔离 PostgreSQL 中验收「我的预约」。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connection, connections, transaction
from playwright.sync_api import expect

from browser_application import ADMIN, DUAL, MEMBER, RECEIVED_TIME, BrowserApplicationHarness, run_browser_tests
from browser_search import set_filters, submit_search
from devices.models import Device, Reservation, ScheduledApplication


class BrowserReservationChangeTests(BrowserApplicationHarness):
    def setUp(self):
        super().setUp()
        self.start = RECEIVED_TIME.replace(hour=6, minute=0)
        self.target = self.database(
            Device.objects.create, server_id=self.card.server_id, gpu_identifier="GPU-D", memory_gb=24,
        )
        self.received_clock = self.enterContext(patch("devices.views.now", return_value=RECEIVED_TIME))
        self.decision_clock = self.enterContext(patch("devices.reservations.now", return_value=RECEIVED_TIME))

    def reserve(self, username=MEMBER, device=None, start=None, duration=120):
        start = start or self.start
        record = self.database(
            Reservation.objects.create,
            device=device or self.card,
            user_id=self.accounts[username],
            start_at=start,
            end_at=start + timedelta(minutes=duration),
        )
        self.expected_reservations += 1
        return record

    def patch_from_form(self, form, record, status=200):
        with self.page.expect_response(f"**/api/reservations/{record.pk}/") as outcome:
            form.get_by_role("button", name="提交修改", exact=True).click()
        response = outcome.value
        self.assertEqual(response.status, status, response.text())
        self.assertEqual(response.request.method, "PATCH")
        self.assertEqual(response.request.headers["x-application-account"], str(self.accounts[MEMBER]))
        self.assertIn("x-csrftoken", response.request.headers)
        return response

    def open_edit(self, *, refresh=True):
        panel = self.page.get_by_role("region", name="我的预约")
        expect(panel).to_be_visible()
        if refresh:
            with self.page.expect_response("**/api/reservations/"):
                panel.get_by_role("button", name="刷新预约").click()
        opener = panel.get_by_role("button", name="修改预约", exact=True)
        opener.click()
        return panel.get_by_role("region", name="修改预约", exact=False)

    def save_from_other_page(self, record, *, device, start, duration):
        session = self.page.context.request
        collection = f"{self.live_server_url}/api/reservations/"
        version = next(row["version"] for row in session.get(collection).json()["reservations"]
                       if row["id"] == record.pk)
        csrf = session.get(f"{self.live_server_url}/api/auth/csrf/").json()["csrf_token"]
        response = session.patch(
            f"{collection}{record.pk}/",
            headers={"X-CSRFToken": csrf, "X-Application-Account": str(self.accounts[MEMBER])},
            data={
                "device_id": device.pk, "version": version, "request_id": str(uuid4()),
                "start_at": start, "min_memory_gb": "16.5", "duration_minutes": duration,
            },
        )
        self.assertEqual(response.status, 200, response.text())
        return response.json()["reservation"]

    def test_member_moves_own_scheduled_reservation_with_original_confirmation_intact(self):
        self.login(MEMBER)
        set_filters(self.page, "16.5", "120", "2026-12-31T14:00")
        submit_search(self.page)
        initial = self.submit_application(self.open_application("提前预约")).json()
        self.expected_reservations = 1
        record = self.database(Reservation.objects.get, pk=initial["reservation"]["id"])
        self.reserve(username=DUAL, device=self.target, start=self.start + timedelta(hours=2))
        form = self.open_edit(refresh=False)
        expect(form.get_by_label("最低", exact=False)).to_have_value("16.5")
        expect(form.get_by_label("最低", exact=False)).to_have_attribute("readonly", "")
        form.get_by_label("目标 GPU", exact=False).select_option(str(self.target.pk))
        result = self.patch_from_form(form, record).json()
        self.assertEqual((result["reservation"]["id"], result["reservation"]["device_id"]),
                         (record.pk, self.target.pk))
        panel = self.page.get_by_role("region", name="我的预约")
        expect(panel.get_by_role("status")).to_contain_text("预约已修改")
        expect(panel.get_by_text("服务器 A · GPU-D", exact=True)).to_be_visible()
        expect(form).to_have_count(0)
        original = self.database(ScheduledApplication.objects.get, request_id=initial["request_id"])
        self.assertEqual(original.result, initial)
        self.assertEqual(original.device_id, self.card.pk)
        set_filters(self.page, "16.5", "120", "2026-12-31T14:00")
        refreshed = submit_search(self.page).json()
        matches = {card["id"]: card["availability"]["reasons"] for card in refreshed["matches"]}
        self.assertFalse(any(row["code"] == "RESERVATION_OVERLAP" for row in matches[self.card.pk]))
        self.assertTrue(any(row["code"] == "RESERVATION_OVERLAP" for row in matches[self.target.pk]))

    def test_new_conflict_leaves_edit_input_and_original_occupation(self):
        record = self.reserve()
        self.login(MEMBER)
        form = self.open_edit()
        form.get_by_label("最低", exact=False).fill("16.5")
        form.get_by_label("开始时间", exact=False).fill("2026-12-31T15:00")
        self.reserve(username=DUAL, start=self.start + timedelta(hours=2, minutes=30), duration=60)
        outcome = self.patch_from_form(form, record, status=409).json()
        self.assertEqual(outcome["reason_code"], "RESERVATION_OVERLAP")
        self.assertEqual(outcome["conflicts"][0]["overlap"], {
            "start_at": "2026-12-31T08:30:00+00:00", "end_at": "2026-12-31T09:00:00+00:00",
        })
        expect(form.get_by_text("16:30:00", exact=False)).to_be_visible()
        expect(form.get_by_label("开始时间", exact=False)).to_have_value("2026-12-31T15:00")
        expect(form.get_by_label("最低", exact=False)).to_have_value("16.5")
        self.assertEqual(self.database(Reservation.objects.get, pk=record.pk).start_at, self.start)

    def test_card_only_change_keeps_original_timestamp_precision(self):
        start = self.start.replace(second=17, microsecond=123456)
        record = self.reserve(start=start)
        self.login(MEMBER)
        form = self.open_edit()
        form.get_by_label("最低", exact=False).fill("16.5")
        time_input = form.get_by_label("开始时间", exact=False)
        displayed = time_input.input_value()
        time_input.fill("2026-12-31T15:00")
        time_input.fill(displayed)
        form.get_by_label("目标 GPU", exact=False).select_option(str(self.target.pk))
        response = self.patch_from_form(form, record)
        self.assertEqual(response.request.post_data_json["start_at"], start.isoformat())
        self.assertEqual(response.json()["reservation"]["start_at"], start.isoformat())
        self.assertEqual(self.database(Reservation.objects.get, pk=record.pk).device_id, self.target.pk)

    def test_admin_only_has_no_my_reservations_panel(self):
        self.reserve()
        self.login(ADMIN)
        expect(self.page.get_by_role("heading", name="我的预约")).to_have_count(0)
        response = self.page.context.request.get(f"{self.live_server_url}/api/reservations/")
        self.assertEqual(response.status, 403)

    def test_stale_edit_preserves_draft_and_keeps_newer_reservation(self):
        record = self.reserve()
        self.login(MEMBER)
        form = self.open_edit()
        form.get_by_label("最低", exact=False).fill("16.5")
        form.get_by_label("开始时间", exact=False).fill("2026-12-31T15:00")

        form.get_by_label("时长（分钟）").fill("060")
        winner = self.save_from_other_page(
            record, device=self.target, start="2026-12-31T14:00:00+08:00", duration="60",
        )
        stale = self.patch_from_form(form, record, status=409).json()
        self.assertEqual(stale["reason_code"], "STALE_RESERVATION")
        expect(form.get_by_role("alert")).to_contain_text("刷新")
        expect(form.get_by_label("开始时间", exact=False)).to_have_value("2026-12-31T15:00")
        expect(form.get_by_label("最低", exact=False)).to_have_value("16.5")
        saved = self.database(Reservation.objects.get, pk=record.pk)
        self.assertEqual((saved.device_id, saved.start_at), (self.target.pk, self.start))
        expect(form.get_by_role("button", name="提交修改")).to_be_disabled()
        with self.page.expect_response("**/api/reservations/"):
            self.page.get_by_role("button", name="刷新预约").click()
        expect(form.get_by_label("开始时间", exact=False)).to_have_value("2026-12-31T15:00")
        expect(form.get_by_label("目标 GPU", exact=False)).to_have_value(str(self.target.pk))
        expect(form.get_by_label("时长（分钟）")).to_have_value("60")
        response = self.patch_from_form(form, record)
        self.assertEqual(response.request.post_data_json["version"], winner["version"])
        saved = self.database(Reservation.objects.get, pk=record.pk)
        self.assertEqual((saved.device_id, saved.start_at), (self.target.pk, self.start + timedelta(hours=1)))

    def test_refresh_requires_a_choice_for_each_field_changed_differently(self):
        record = self.reserve()
        draft_target = self.database(
            Device.objects.create, server_id=self.card.server_id, gpu_identifier="GPU-E", memory_gb=24,
        )
        self.login(MEMBER)
        form = self.open_edit()
        form.get_by_label("最低", exact=False).fill("20")
        form.get_by_label("开始时间", exact=False).fill("2026-12-31T15:00")
        form.get_by_label("时长（分钟）").fill("90")
        form.get_by_label("目标 GPU").select_option(str(draft_target.pk))
        winner = self.save_from_other_page(
            record, device=self.target, start="2026-12-31T18:00:00+08:00", duration="60",
        )
        self.assertEqual(self.patch_from_form(form, record, status=409).json()["reason_code"], "STALE_RESERVATION")
        with self.page.expect_response("**/api/reservations/"):
            self.page.get_by_role("button", name="刷新预约").click()
        expect(form.get_by_role("button", name="提交修改")).to_be_disabled()
        self.assertEqual(self.database(Reservation.objects.get, pk=record.pk).version, winner["version"])

        newest = self.save_from_other_page(
            record, device=self.target, start="2026-12-31T19:00:17.123456+08:00", duration="60",
        )
        with self.page.expect_response("**/api/reservations/"):
            self.page.get_by_role("button", name="刷新预约").click()
        expect(form.get_by_role("button", name="提交修改")).to_be_disabled()
        self.assertEqual(self.database(Reservation.objects.get, pk=record.pk).version, newest["version"])

        start = form.get_by_role("group", name="开始时间（北京时间）有冲突")
        expect(start.get_by_role("button", name="使用我的输入 2026-12-31T15:00")).to_be_visible()
        start.get_by_role("button", name="使用当前预约值 2026-12-31T19:00:17.123456").click()
        expect(form.get_by_role("button", name="提交修改")).to_be_disabled()
        duration = form.get_by_role("group", name="时长（分钟）有冲突")
        expect(duration.get_by_role("button", name="使用当前预约值 60")).to_be_visible()
        duration.get_by_role("button", name="使用我的输入 90").click()
        expect(form.get_by_role("button", name="提交修改")).to_be_disabled()
        gpu = form.get_by_role("group", name="目标 GPU有冲突")
        expect(gpu.get_by_role("button", name="使用我的输入 服务器 A · GPU-E")).to_be_visible()
        gpu.get_by_role("button", name="使用当前预约值 服务器 A · GPU-D").click()
        expect(form.get_by_role("button", name="提交修改")).to_be_disabled()
        minimum = form.get_by_role("group", name="最低总显存（GB）有冲突")
        expect(minimum.get_by_text("我的输入 20 GB", exact=False)).to_be_visible()
        minimum.get_by_role("button", name="使用当前预约值 16.5").click()
        expect(form.get_by_role("button", name="提交修改")).to_be_enabled()
        sent = self.patch_from_form(form, record).request.post_data_json
        self.assertEqual(sent["version"], newest["version"])
        self.assertEqual(sent["start_at"], newest["start_at"])
        saved = self.database(Reservation.objects.get, pk=record.pk)
        precise_start = self.start.replace(hour=11, second=17, microsecond=123456)
        self.assertEqual((saved.device_id, saved.start_at, saved.end_at - saved.start_at),
                         (self.target.pk, precise_start, timedelta(minutes=90)))

    def test_forbidden_refresh_hides_old_panel_after_member_role_removed(self):
        self.reserve(username=DUAL)
        self.login(DUAL)
        self.open_edit()

        def remove_member_role():
            account = get_user_model().objects.get(pk=self.accounts[DUAL])
            account.groups.remove(account.groups.get(name="member"))

        self.database(remove_member_role)
        with self.page.expect_response("**/api/auth/me/") as verified, self.page.expect_response(
            "**/api/reservations/"
        ) as rejected:
            self.page.get_by_role("button", name="刷新预约").click()
        self.assertEqual((rejected.value.status, rejected.value.json()["code"]), (403, "FORBIDDEN"))
        self.assertEqual(verified.value.json()["roles"], ["admin"])
        expect(self.page.locator(".reservation-panel")).to_have_count(0)

    def test_csrf_recheck_preserves_draft_when_same_account_is_confirmed(self):
        record = self.reserve()
        self.login(MEMBER)
        form = self.open_edit()
        form.get_by_label("最低", exact=False).fill("16.5")
        form.get_by_label("开始时间", exact=False).fill("2026-12-31T15:00")
        self.page.route(
            f"**/api/reservations/{record.pk}/",
            lambda route: route.continue_(headers={**route.request.headers, "x-csrftoken": "invalid"}),
            times=1,
        )
        with self.page.expect_response("**/api/auth/me/") as verified:
            rejected = self.patch_from_form(form, record, status=403)
        self.assertEqual(rejected.json()["code"], "CSRF_FAILED")
        self.assertEqual(verified.value.json()["id"], self.accounts[MEMBER])
        expect(form).to_be_visible()
        expect(form.get_by_label("开始时间", exact=False)).to_have_value("2026-12-31T15:00")
        self.assertEqual(self.database(Reservation.objects.get, pk=record.pk).start_at, record.start_at)

    def test_rotated_csrf_hides_old_reservations_before_checking_new_account(self):
        original = self.reserve()
        current = self.reserve(username=DUAL, device=self.target)
        self.login(MEMBER)
        form = self.open_edit()
        form.get_by_label("最低", exact=False).fill("16.5")
        form.get_by_label("开始时间", exact=False).fill("2026-12-31T15:00")
        self.page.evaluate("""() => {
          const realFetch = window.fetch
          window.fetch = (url, options) => {
            if (options?.method === 'PATCH') {
              return new Promise(resolve => { window.releaseChange = resolve })
                .then(() => realFetch(url, options))
            }
            if (url === '/api/auth/me/' && window.releaseChange) {
              window.hiddenWhenIdentityRead = getComputedStyle(document.querySelector('.reservation-panel')).display === 'none'
              return new Promise(resolve => { window.releaseIdentity = resolve })
                .then(() => realFetch(url, options))
            }
            return realFetch(url, options)
          }
        }""")
        form.get_by_role("button", name="提交修改").click()
        self.page.wait_for_function("typeof window.releaseChange === 'function'")
        self.switch_account(DUAL)
        with self.page.expect_response(f"**/api/reservations/{original.pk}/") as rejected:
            self.page.evaluate("window.releaseChange()")
        self.assertEqual((rejected.value.status, rejected.value.json()["code"]), (403, "CSRF_FAILED"))
        self.page.wait_for_function("typeof window.releaseIdentity === 'function'")
        self.assertTrue(self.page.evaluate("window.hiddenWhenIdentityRead"))
        expect(self.page.locator(".reservation-list")).to_be_hidden()
        expect(self.page.locator(".reservation-change")).to_be_hidden()
        with self.page.expect_response("**/api/reservations/") as refreshed:
            self.page.evaluate("window.releaseIdentity()")
        listing = refreshed.value
        self.assertEqual(listing.request.headers["x-application-account"], str(self.accounts[DUAL]))
        self.assertEqual([row["id"] for row in listing.json()["reservations"]], [current.pk])
        panel = self.page.get_by_role("region", name="我的预约")
        expect(panel.get_by_text(f"预约 #{current.pk} · 已确认")).to_be_visible()
        expect(panel.get_by_text(f"预约 #{original.pk} · 已确认")).to_have_count(0)
        expect(self.page.locator(".reservation-change")).to_have_count(0)
        self.assertEqual(self.database(Reservation.objects.get, pk=original.pk).start_at, original.start_at)

    def test_lost_change_response_requires_refresh_before_another_submit(self):
        record = self.reserve()
        self.login(MEMBER)
        form = self.open_edit()
        form.get_by_label("最低", exact=False).fill("16.5")
        form.get_by_label("目标 GPU", exact=False).select_option(str(self.target.pk))
        responses = []

        def drop_response(route):
            response = route.fetch()
            responses.append(response.status)
            route.abort("timedout")

        self.page.route(f"**/api/reservations/{record.pk}/", drop_response)
        form.get_by_role("button", name="提交修改").click()
        expect(form.get_by_role("alert")).to_contain_text("结果还没确认")
        expect(form.get_by_role("button", name="提交修改")).to_be_disabled()
        expect(form.get_by_label("目标 GPU", exact=False)).to_have_value(str(self.target.pk))
        with self.page.expect_response("**/api/reservations/"):
            self.page.get_by_role("button", name="刷新预约").click()
        panel = self.page.get_by_role("region", name="我的预约")
        expect(panel.get_by_text("服务器 A · GPU-D", exact=True)).to_be_visible()
        self.assertEqual(responses, [200])
        self.assertEqual(self.database(Reservation.objects.get, pk=record.pk).device_id, self.target.pk)

    def test_waiting_on_postgresql_row_lock_forbids_edit_after_original_start(self):
        record = self.reserve()
        self.login(MEMBER)
        form = self.open_edit()
        form.get_by_label("最低", exact=False).fill("16.5")
        beijing = "2026-12-31T15:00"
        form.get_by_label("开始时间", exact=False).fill(beijing)
        blocker_ready = Event()
        unblock = Event()
        blocker_pids = []

        def hold_gpu():
            try:
                with transaction.atomic():
                    Device.objects.select_for_update(no_key=True).get(pk=self.card.pk)
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_backend_pid()")
                        blocker_pids.append(cursor.fetchone()[0])
                    blocker_ready.set()
                    if not unblock.wait(10):
                        raise TimeoutError("未收到放锁信号")
            finally:
                connections.close_all()

        def wait_for_blocked_write():
            deadline = monotonic() + 4
            while monotonic() < deadline:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                        WHERE datname = current_database() AND pid <> pg_backend_pid()
                        AND %s = ANY(pg_blocking_pids(pid)))""",
                        [blocker_pids[0]],
                    )
                    if cursor.fetchone()[0]:
                        return
                sleep(0.01)
            self.fail("未观察到修改请求等待原卡行锁")

        with ThreadPoolExecutor(max_workers=1) as worker:
            blocker = worker.submit(hold_gpu)
            try:
                self.assertTrue(blocker_ready.wait(3))
                with self.page.expect_response(f"**/api/reservations/{record.pk}/") as outcome:
                    form.get_by_role("button", name="提交修改").click()
                    self.database(wait_for_blocked_write)
                    expect(form.get_by_role("status")).to_contain_text("处理中")
                    self.decision_clock.return_value = record.start_at + timedelta(microseconds=1)
                    unblock.set()
                response = outcome.value
                self.assertEqual(response.status, 409, response.text())
                self.assertEqual(response.json()["reason_code"], "RESERVATION_STARTED_PERIOD")
                expect(form.get_by_label("开始时间", exact=False)).to_have_value(beijing)
                expect(form.get_by_role("button", name="提交修改")).to_be_disabled()
                expect(self.page.get_by_role("button", name="修改预约", exact=True)).to_have_count(0)
                self.assertEqual(self.database(Reservation.objects.get, pk=record.pk).start_at, record.start_at)
            finally:
                unblock.set()
                blocker.result(timeout=10)


if __name__ == "__main__":
    run_browser_tests(BrowserReservationChangeTests)
