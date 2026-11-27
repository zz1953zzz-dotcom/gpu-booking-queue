"""Story 2.9: controlled business clock, real PostgreSQL, sessions, CSRF, HTTP and Chromium."""
import json
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect

from browser_application import ADMIN, DUAL, MEMBER, RECEIVED_TIME, BrowserApplicationHarness, run_browser_tests
from browser_login import open_account
from browser_usage import BrowserUsageTests
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from devices import notifications, starts
from devices.models import Device, DeviceUse, GroupContact, Notification, Reservation


class BrowserNotificationTests(BrowserApplicationHarness):
    port = 43129
    at = BrowserUsageTests.at
    reserve = BrowserUsageTests.reserve
    seed_use = BrowserUsageTests.seed_use

    def setUp(self):
        super().setUp()
        self.start = RECEIVED_TIME.replace(hour=6, minute=0)
        self.end = self.start + timedelta(hours=2)
        self.use_clock = self.enterContext(patch("devices.uses.now"))
        for target in ("devices.notifications.now", "devices.views.now", "devices.starts.now"):
            self.enterContext(patch(target, side_effect=lambda: self.use_clock.return_value))
        publish_ingress = starts.lock_ingress
        self.enterContext(patch.object(starts, "lock_ingress", side_effect=lambda pk: publish_ingress(
            pk, received_at=self.use_clock.return_value,
        )))
        self.at(self.end)
        self.database(Device.objects.filter(pk=self.card.pk).update, administrator_id=self.accounts[ADMIN])
        self.database(GroupContact.objects.create, user_id=self.accounts[MEMBER],
                      value="组内电话 123456", visible_to_group=True)

    def scan(self):
        def run():
            starts.scan_starts()
            notifications.scan_reminders()
        self.database(run)

    def panel(self, page=None):
        return (page or self.page).get_by_role("region", name="站内提醒")

    def new_page(self, account):
        context = self.page.context.browser.new_context(timezone_id="America/Los_Angeles")
        self.addCleanup(context.close)
        page = context.new_page()
        open_account(page, self.live_server_url, account, self.password)
        return page

    def evidence(self, **extra):
        snapshot = self.database(lambda: {
            "notifications": list(Notification.objects.values()),
            "uses": list(DeviceUse.objects.values()), "reservations": list(Reservation.objects.values()),
        })
        print("STORY29_BROWSER " + json.dumps({"case": self._testMethodName, **snapshot, **extra},
                                               ensure_ascii=False, default=str), flush=True)
        destination = os.environ.get("STORY29_EVIDENCE_DIR")
        if destination:
            path = Path(destination)
            path.mkdir(parents=True, exist_ok=True)
            (path / f"{self._testMethodName}.json").write_text(
                json.dumps(snapshot | extra, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
            self.page.screenshot(path=str(path / f"{self._testMethodName}.png"), full_page=True)

    def test_ac01_02_09_10_owner_automatic_reminder_opens_actual_release(self):
        use = self.seed_use()
        self.at(self.end - timedelta(seconds=1))
        self.login(MEMBER)
        expect(self.panel().get_by_text("暂无提醒")).to_be_visible()
        self.scan()
        self.assertEqual(self.database(Notification.objects.count), 0)
        self.at(self.end)
        self.scan()
        expect(self.panel().get_by_text("确认时段已结束，尚未登记释放", exact=False)).to_be_visible(timeout=8000)
        self.panel().get_by_role("button", name="打开用卡并登记释放", exact=True).click()
        uses = self.page.get_by_role("region", name="我的用卡")
        expect(uses.get_by_role("heading", name=f"登记释放 #{use.pk}")).to_be_visible()
        with self.page.expect_response(f"**/api/uses/{use.pk}/release/") as released:
            uses.get_by_role("button", name="确认释放", exact=True).click()
        self.assertEqual(released.value.status, 200, released.value.text())
        self.assertEqual(released.value.json()["usage"]["end_at"], self.end.isoformat())
        expect(uses.get_by_text(f"用卡 #{use.pk} · 已结束")).to_be_visible()
        self.evidence(release=released.value.json(), chromium=self.page.context.browser.version)

    def test_ac03_04_05_11_12_next_and_admin_entries_then_recovered_start(self):
        use = self.seed_use()
        reservation = self.reserve(start=self.end + timedelta(minutes=10), end=self.end + timedelta(minutes=30), user=DUAL)
        self.at(self.end + timedelta(minutes=10))
        self.scan()
        self.login(DUAL)
        panel = self.panel()
        panel.get_by_role("button", name="查看预约并处理", exact=True).click()
        expect(panel.get_by_text("联系人：story11-member · 组内电话 123456")).to_be_visible()
        target = self.page.locator(f"#reservation-record-{reservation.pk}")
        expect(target).to_be_focused()
        expect(target.get_by_text("交接受阻", exact=False)).to_be_visible()
        expect(target.get_by_role("button", name="开始使用", exact=True)).to_have_count(0)
        admin_page = self.new_page(ADMIN)
        admin_panel = self.panel(admin_page)
        admin_panel.get_by_role("button", name="查看交接核对", exact=True).click()
        expect(admin_panel.get_by_role("heading", name="交接核对（只读）")).to_be_focused()
        expect(admin_panel.get_by_text(f"当前用卡 #{use.pk}：", exact=False)).to_be_visible()
        expect(admin_panel.get_by_text(f"受阻预约 #{reservation.pk}：", exact=False)).to_be_visible()
        expect(admin_panel.get_by_role("button", name="确认释放", exact=True)).to_have_count(0)
        self.at(self.end + timedelta(minutes=20))
        owner_page = self.new_page(MEMBER)
        self.panel(owner_page).get_by_role("button", name="打开用卡并登记释放", exact=True).click()
        owner_page.get_by_role("region", name="我的用卡").get_by_role("button", name="确认释放", exact=True).click()
        expect(owner_page.get_by_text(f"用卡 #{use.pk} · 已结束", exact=True)).to_be_visible()
        self.scan()
        panel.get_by_role("button", name="刷新提醒", exact=True).click()
        expect(panel.get_by_text("恢复时刻：", exact=False)).to_contain_text("16:20:00")
        expect(panel.get_by_text("登记截止：", exact=False)).to_contain_text("16:30:00")
        panel.get_by_role("button", name="查看预约并处理", exact=True).first.click()
        target.get_by_role("button", name="开始使用", exact=True).click()
        with self.page.expect_response(f"**/api/reservations/{reservation.pk}/start/") as started:
            self.page.get_by_role("button", name="确认开始", exact=True).click()
        self.assertEqual(started.value.status, 200, started.value.text())
        self.expected_usages += 1
        self.evidence(started=started.value.json())

    def test_ac06_07_08_admin_boundary_and_release_before_threshold(self):
        use = self.seed_use()
        self.at(self.end + timedelta(minutes=14, seconds=59))
        self.scan()
        self.login(ADMIN)
        expect(self.panel().get_by_text("暂无提醒")).to_be_visible()
        self.at(self.end + timedelta(minutes=15))
        self.scan()
        expect(self.panel().get_by_text("仍未登记释放", exact=False)).to_be_visible(timeout=8000)
        self.panel().get_by_role("button", name="查看交接核对", exact=True).click()
        expect(self.panel().get_by_text(f"当前用卡 #{use.pk}：", exact=False)).to_be_visible()
        self.evidence(admin_boundary=True)

    def test_ac08_release_at_fourteen_minutes_prevents_admin_reminder(self):
        use = self.seed_use()
        self.at(self.end + timedelta(minutes=14))
        self.scan()
        self.login(MEMBER)
        self.panel().get_by_role("button", name="打开用卡并登记释放", exact=True).click()
        self.page.get_by_role("region", name="我的用卡").get_by_role("button", name="确认释放", exact=True).click()
        expect(self.page.get_by_text(f"用卡 #{use.pk} · 已结束", exact=True)).to_be_visible()
        self.at(self.end + timedelta(minutes=15))
        self.scan()
        admin_page = self.new_page(ADMIN)
        expect(self.panel(admin_page).get_by_text("暂无提醒")).to_be_visible()
        self.assertEqual(self.database(lambda: Notification.objects.filter(kind="ADMIN_OVERDUE").count()), 0)
        self.evidence(early_release=True)

    def test_contact_withdrawal_then_account_deactivation_hide_old_values(self):
        self.seed_use()
        self.reserve(start=self.end, end=self.end + timedelta(hours=1), user=DUAL)
        self.scan()
        self.login(DUAL)
        self.panel().get_by_role("button", name="查看预约并处理", exact=True).click()
        expect(self.panel().get_by_text("组内电话 123456", exact=False)).to_be_visible()
        self.database(GroupContact.objects.filter(user_id=self.accounts[MEMBER]).update, visible_to_group=False)
        self.panel().get_by_role("button", name="刷新提醒", exact=True).click()
        expect(self.panel().get_by_text("组内电话 123456", exact=False)).to_have_count(0)
        expect(self.panel().get_by_text("联系人：story11-member · 待确认")).to_be_visible()
        self.database(get_user_model().objects.filter(pk=self.accounts[MEMBER]).update, is_active=False)
        self.panel().get_by_role("button", name="刷新提醒", exact=True).click()
        expect(self.panel().get_by_text("联系人：待确认 · 待确认")).to_be_visible()
        self.evidence(contact_withdrawal=True, account_deactivation=True)

    def test_retry_switch_account_and_unverified_identity_withdraw_old_content(self):
        use = self.seed_use()
        self.scan()
        self.login(MEMBER)
        panel = self.panel()
        expect(panel.get_by_text(f"用卡 #{use.pk}", exact=True)).to_be_visible()
        self.page.route("**/api/notifications/", lambda route: route.abort("failed"), times=1)
        panel.get_by_role("button", name="刷新提醒", exact=True).click()
        expect(panel.get_by_role("alert")).to_contain_text("网络连接失败")
        panel.get_by_role("button", name="刷新提醒", exact=True).click()
        expect(panel.get_by_role("alert")).to_have_count(0)
        self.switch_account(DUAL)
        self.page.route("**/api/auth/me/", lambda route: route.abort("failed"), times=1)
        panel.get_by_role("button", name="刷新提醒", exact=True).click()
        expect(self.page.get_by_role("heading", name="账号状态")).to_be_visible()
        expect(self.page.get_by_text(f"用卡 #{use.pk}", exact=True)).not_to_be_visible()
        self.page.get_by_role("button", name="重试", exact=True).click()
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        expect(self.panel().get_by_text("暂无提醒")).to_be_visible()
        self.evidence(account_switch=True)

    def test_admin_role_revocation_withdraws_detail_and_foreign_id_is_404(self):
        self.seed_use()
        self.at(self.end + timedelta(minutes=15))
        self.scan()
        self.login(ADMIN)
        panel = self.panel()
        panel.get_by_role("button", name="查看交接核对", exact=True).click()
        expect(panel.get_by_role("heading", name="交接核对（只读）")).to_be_visible()
        admin_notification = self.database(lambda: Notification.objects.get(kind="ADMIN_OVERDUE").pk)
        def revoke():
            account = get_user_model().objects.get(pk=self.accounts[ADMIN])
            account.groups.add(Group.objects.get(name="member"))
            account.groups.remove(Group.objects.get(name="admin"))
        self.database(revoke)
        panel.get_by_role("button", name="刷新提醒", exact=True).click()
        expect(panel.get_by_role("heading", name="交接核对（只读）")).to_have_count(0)
        expect(panel.get_by_text("暂无提醒")).to_be_visible()
        self.switch_account(DUAL)
        response = self.page.context.request.get(f"{self.live_server_url}/api/notifications/{admin_notification}/")
        self.assertEqual(response.status, 404)
        self.evidence(role_revocation=True, foreign_read=response.status)

    def test_mismatched_record_id_is_not_opened(self):
        use = self.seed_use()
        self.scan()
        self.login(MEMBER)
        panel = self.panel()
        def wrong_record(route):
            upstream = route.fetch()
            detail = upstream.json()
            detail["current_record"]["usage"]["id"] = use.pk + 100
            route.fulfill(status=200, json=detail)
        self.page.route("**/api/notifications/*/", wrong_record, times=1)
        panel.get_by_role("button", name="打开用卡并登记释放", exact=True).click()
        expect(panel.get_by_role("alert")).to_contain_text("通知记录读取失败")
        expect(self.page.get_by_role("heading", name=f"登记释放 #{use.pk}")).to_have_count(0)
        self.evidence(mismatched_record_rejected=True)

    def test_notification_replaces_same_use_estimate_and_unknown_extension_forms(self):
        use = self.seed_use()
        self.scan()
        self.login(MEMBER)
        uses = self.page.get_by_role("region", name="我的用卡")
        uses.get_by_role("button", name="更新预计结束", exact=True).click()
        expect(uses.get_by_role("heading", name=f"更新预计结束 #{use.pk}")).to_be_visible()
        self.panel().get_by_role("button", name="打开用卡并登记释放", exact=True).click()
        expect(uses.get_by_role("heading", name=f"登记释放 #{use.pk}")).to_be_visible()
        uses.get_by_role("button", name="关闭", exact=True).click()
        uses.get_by_role("button", name="申请续用", exact=True).click()
        replies = []
        def discard(route):
            upstream = route.fetch()
            replies.append(upstream.json())
            route.abort("timedout")
        self.page.route(f"**/api/uses/{use.pk}/extend/", discard, times=1)
        uses.get_by_role("button", name="提交续用申请", exact=True).click()
        expect(uses.get_by_role("alert")).to_contain_text("续用结果还没确认")
        key = f"gpu-use-extension:{self.accounts[MEMBER]}:{use.pk}:{replies[0]['request_id']}"
        saved = self.page.evaluate("key => localStorage.getItem(key)", key)
        self.assertIsNotNone(saved)
        self.panel().get_by_role("button", name="打开用卡并登记释放", exact=True).first.click()
        expect(uses.get_by_role("heading", name=f"登记释放 #{use.pk}")).to_be_visible()
        self.assertEqual(self.page.evaluate("key => localStorage.getItem(key)", key), saved)
        uses.get_by_role("button", name="关闭", exact=True).click()
        uses.get_by_role("button", name="申请续用", exact=True).click()
        expect(uses.get_by_role("button", name="重试原续用申请", exact=True)).to_be_visible()
        expect(uses.get_by_text(f"请求编号：{replies[0]['request_id']}")).to_be_visible()
        self.evidence(replaced_same_usage_forms=True, unknown_extension_preserved=True)

    def test_use_notification_waits_for_successful_destination_read_after_failure(self):
        use = self.seed_use()
        self.scan()
        self.login(MEMBER)
        uses = self.page.get_by_role("region", name="我的用卡")
        expect(self.page.locator(f"#use-record-{use.pk}")).to_be_visible()
        self.page.route("**/api/uses/", lambda route: route.abort("failed"), times=1)
        self.panel().get_by_role("button", name="打开用卡并登记释放", exact=True).click()
        expect(uses.get_by_role("alert")).to_contain_text("网络连接失败")
        expect(uses.get_by_role("heading", name=f"登记释放 #{use.pk}")).to_have_count(0)
        uses.get_by_role("button", name="刷新用卡", exact=True).click()
        expect(uses.get_by_role("heading", name=f"登记释放 #{use.pk}")).to_be_visible()
        self.evidence(destination_failure_then_retry="use")

    def test_reservation_notification_waits_for_successful_destination_read_after_failure(self):
        self.seed_use()
        reservation = self.reserve(start=self.end, end=self.end + timedelta(hours=1), user=DUAL)
        self.scan()
        self.login(DUAL)
        reservations = self.page.get_by_role("region", name="我的预约")
        target = self.page.locator(f"#reservation-record-{reservation.pk}")
        expect(target).to_be_visible()
        self.page.route("**/api/reservations/", lambda route: route.abort("failed"), times=1)
        self.panel().get_by_role("button", name="查看预约并处理", exact=True).click()
        expect(reservations.get_by_role("alert")).to_contain_text("网络连接失败")
        expect(target).not_to_be_focused()
        reservations.get_by_role("button", name="刷新预约", exact=True).click()
        expect(target).to_be_focused()
        self.evidence(destination_failure_then_retry="reservation")

    def test_late_auto_detail_response_cannot_reopen_closed_selection(self):
        self.seed_use()
        self.at(self.end + timedelta(minutes=15))
        self.scan()
        self.login(ADMIN)
        panel = self.panel()
        panel.get_by_role("button", name="查看交接核对", exact=True).click()
        expect(panel.get_by_role("heading", name="交接核对（只读）")).to_be_visible()
        notification_id = self.database(lambda: Notification.objects.get(kind="ADMIN_OVERDUE").pk)
        self.page.evaluate("""id => {
          const nativeFetch = window.fetch
          window.holdNoticeDetail = true
          window.fetch = (url, options) => {
            const reply = nativeFetch(url, options)
            if (!window.holdNoticeDetail || url !== `/api/notifications/${id}/`) return reply
            window.holdNoticeDetail = false
            return reply.then(response => new Promise(resolve => {
              window.completeNoticeDetail = () => resolve(response)
            }))
          }
        }""", notification_id)
        self.page.wait_for_function("typeof window.completeNoticeDetail === 'function'", timeout=8000)
        panel.get_by_role("button", name="关闭核对", exact=True).click()
        self.page.evaluate("window.completeNoticeDetail()")
        expect(panel.get_by_role("button", name="刷新提醒", exact=True)).to_be_enabled()
        expect(panel.get_by_role("heading", name="交接核对（只读）")).to_have_count(0)
        with self.page.expect_response("**/api/notifications/"):
            panel.get_by_role("button", name="刷新提醒", exact=True).click()
        expect(panel.get_by_role("heading", name="交接核对（只读）")).to_have_count(0)
        self.evidence(closed_selection_stays_closed_after_late_detail=True)

    def test_revoked_notice_404_and_list_removal_stop_subsequent_detail_polls(self):
        self.seed_use()
        self.at(self.end + timedelta(minutes=15))
        self.scan()
        self.login(ADMIN)
        panel = self.panel()
        panel.get_by_role("button", name="查看交接核对", exact=True).click()
        expect(panel.get_by_role("heading", name="交接核对（只读）")).to_be_visible()
        listing = self.page.context.request.get(f"{self.live_server_url}/api/notifications/").json()
        notification_id = listing["notifications"][0]["id"]
        def revoke():
            account = get_user_model().objects.get(pk=self.accounts[ADMIN])
            account.groups.add(Group.objects.get(name="member"))
            account.groups.remove(Group.objects.get(name="admin"))
        self.database(revoke)
        details = []
        self.page.on("request", lambda request: details.append(request.url)
                     if request.url.endswith(f"/api/notifications/{notification_id}/") else None)
        self.page.route("**/api/notifications/", lambda route: route.fulfill(status=200, json=listing))
        panel.get_by_role("button", name="刷新提醒", exact=True).click()
        expect(panel.get_by_role("alert")).to_contain_text("找不到此通知")
        self.assertEqual(len(details), 1)
        with self.page.expect_response("**/api/notifications/"):
            panel.get_by_role("button", name="刷新提醒", exact=True).click()
        expect(panel.get_by_role("alert")).to_have_count(0)
        self.assertEqual(len(details), 1)
        self.page.unroute("**/api/notifications/")
        with self.page.expect_response("**/api/notifications/"):
            panel.get_by_role("button", name="刷新提醒", exact=True).click()
        expect(panel.get_by_text("暂无提醒")).to_be_visible()
        self.assertEqual(len(details), 1)
        self.evidence(revoked_notice_detail_attempts=len(details))


if __name__ == "__main__":
    run_browser_tests(BrowserNotificationTests)
