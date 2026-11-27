"""Story 4.3. Real Chromium, production Vue build, HTTP sessions and PostgreSQL."""
import json
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect
from browser_application import ADMIN, DUAL, MEMBER, QUERY_TIME, BrowserApplicationHarness, run_browser_tests
from devices.models import ClaimAllocation, DeviceIssue, DeviceUse, DeviceWait, FaultRequest, Notification, Reservation


class BrowserFaultRecoveryTests(BrowserApplicationHarness):
    port = 43143

    def setUp(self):
        super().setUp()
        self.at = QUERY_TIME + timedelta(hours=1, minutes=10)
        for module in ("faults", "maintenance_views", "views", "claims", "matching", "waiting", "uses", "starts"):
            self.enterContext(patch(f"devices.{module}.now", side_effect=lambda: self.at))
        self.clock.return_value = self.at
        self.observations = []
        self.addCleanup(self.evidence)

    def evidence(self):
        if destination := os.environ.get("STORY43_EVIDENCE_DIR"):
            root = Path(destination)
            root.mkdir(parents=True, exist_ok=True)
            (root / (self._testMethodName + ".json")).write_text(json.dumps({
                "chromium": self.page.context.browser.version, "transactions": self.observations,
                "issues": self.database(lambda: list(DeviceIssue.objects.values())),
                "notices": self.database(lambda: list(Notification.objects.values())),
                "requests": self.database(lambda: list(FaultRequest.objects.values())),
            }, ensure_ascii=False, default=str, indent=2), encoding="utf-8")
            self.page.screenshot(path=str(root / (self._testMethodName + ".png")), full_page=True)

    def panel(self):
        return self.page.get_by_role("region", name="设备故障与修复", exact=True)

    def change(self, user):
        self.switch_account(user)
        self.page.reload()
        expect(self.page.get_by_role("heading", name="当前账号", exact=True)).to_be_visible()

    def report_form(self):
        self.login(ADMIN)
        self.panel().get_by_label("故障 GPU").select_option(str(self.card.pk))
        self.panel().get_by_label("故障原因").fill("风扇停转，需要更换")

    def test_admin_report_member_open_original_fault_and_repair_while_occupied(self):
        use = self.database(DeviceUse.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            start_at=self.at-timedelta(minutes=30), end_at=self.at+timedelta(minutes=30))
        booking = self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            start_at=self.at+timedelta(minutes=70), end_at=self.at+timedelta(minutes=100))
        wait = self.database(DeviceWait.objects.create, device=self.card, user_id=self.accounts[DUAL],
            registered_at=self.at-timedelta(minutes=1), duration_minutes=25, sequence=7)
        self.expected_usages = self.expected_reservations = 1
        self.report_form()
        with self.page.expect_response(lambda r: r.url.endswith("/api/maintenance/faults/") and r.request.method == "POST") as response:
            self.panel().get_by_role("button", name="登记故障", exact=True).click()
        self.assertEqual(response.value.status, 200, response.value.text())
        self.observations.append(response.value.json())
        issue_id = response.value.json()["fault"]["id"]
        self.change(MEMBER)
        expect(self.panel()).to_have_count(0)
        expect(self.page.locator(f"#use-record-{use.pk}")).to_contain_text("使用中 · 受故障影响")
        expect(self.page.locator(f"#reservation-record-{booking.pk}")).to_contain_text("受影响")
        inbox = self.page.get_by_role("region", name="站内提醒", exact=True)
        inbox.get_by_role("button", name="查看故障记录", exact=True).click()
        expect(inbox.locator(".notification-detail")).to_contain_text(f"故障 #{issue_id} · 风扇停转，需要更换")
        expect(inbox.locator(".notification-detail")).to_contain_text("14:10:00")
        self.change(DUAL)
        expect(self.page.get_by_role("heading", name=f"等待 #{wait.pk} · 受影响")).to_be_visible()
        self.at += timedelta(minutes=10)
        self.change(ADMIN)
        row = self.panel().locator(f'[data-fault-id="{issue_id}"]')
        row.get_by_label(f"故障 #{issue_id} 修复结果").fill("更换风扇并完成自检")
        with self.page.expect_response(f"**/api/maintenance/faults/{issue_id}/repair/") as repair:
            row.get_by_role("button", name="登记修复结果", exact=True).click()
        self.assertEqual(repair.value.status, 200, repair.value.text())
        self.observations.append(repair.value.json())
        expect(self.panel()).to_contain_text("仍有交接阻碍")
        self.assertEqual(self.database(ClaimAllocation.objects.count), 0)
        self.change(MEMBER)
        inbox.get_by_role("button", name="查看故障记录", exact=True).click()
        expect(inbox.locator(".notification-detail")).to_contain_text("更换风扇并完成自检")
        current_use = self.page.locator(f"#use-record-{use.pk}")
        expect(current_use.get_by_text(f"用卡 #{use.pk} · 使用中", exact=True)).to_be_visible()
        expect(current_use).not_to_contain_text("受故障影响")
        expect(current_use).not_to_contain_text(f"故障 #{issue_id}")

    def test_committed_report_lost_response_reload_replays_only_original_id(self):
        self.report_form()
        def lost(route):
            reply = route.fetch()
            self.observations.append({"payload": route.request.post_data_json, "result": reply.json()})
            route.abort("failed")
        self.page.route("**/api/maintenance/faults/", lost, times=1)
        self.panel().get_by_role("button", name="登记故障", exact=True).click()
        expect(self.panel().get_by_role("alert")).to_contain_text("尚未确认")
        self.assertEqual(self.database(FaultRequest.objects.count), 1)
        self.page.reload()
        expect(self.panel()).to_contain_text(self.observations[0]["payload"]["request_id"])
        with self.page.expect_response(lambda r: r.url.endswith("/api/maintenance/faults/") and r.request.method == "POST") as retry:
            self.panel().get_by_role("button", name="按原编号重试并核对故障请求", exact=True).click()
        self.assertEqual(retry.value.request.post_data_json, self.observations[0]["payload"])
        self.assertEqual(retry.value.json(), self.observations[0]["result"])
        self.assertEqual(self.database(FaultRequest.objects.count), 1)
        expect(self.panel().get_by_role("button", name="按原编号重试并核对故障请求")).to_have_count(0)
        self.observations.append({"replay": retry.value.json()})

    def test_missing_device_clears_original_and_refreshes_inventory(self):
        self.report_form()
        missing = self.card.pk
        self.database(self.card.delete)
        with self.page.expect_response(lambda r: r.url.endswith("/api/maintenance/faults/") and r.request.method == "POST") as response:
            self.panel().get_by_role("button", name="登记故障", exact=True).click()
        self.assertEqual((response.value.status, response.value.json()["code"]), (404, "DEVICE_NOT_FOUND"))
        expect(self.panel().get_by_role("alert")).to_contain_text("设备不存在")
        expect(self.panel().get_by_role("button", name="按原编号重试并核对故障请求")).to_have_count(0)
        select = self.panel().get_by_label("故障 GPU")
        expect(select.locator(f'option[value="{missing}"]')).to_have_count(0)
        expect(select).to_have_value("")
        select.select_option(str(self.missing.pk))
        expect(self.panel().get_by_role("button", name="登记故障", exact=True)).to_be_enabled()
        self.assertEqual(self.database(FaultRequest.objects.count), 0)
        self.observations.append(response.value.json())

    def test_unicode_descriptions_and_incomplete_success_must_replay_repair_receipt(self):
        self.report_form()
        self.panel().get_by_label("故障原因").fill("\u0085散热故障\ufeff")
        with self.page.expect_response(lambda r: r.url.endswith("/api/maintenance/faults/") and r.request.method == "POST") as report:
            self.panel().get_by_role("button", name="登记故障", exact=True).click()
        source = report.value.json()
        self.assertEqual(source["fault"]["reason"], "散热故障\ufeff")
        issue = source["fault"]["id"]
        self.observations.append(source)
        row = self.panel().locator(f'[data-fault-id="{issue}"]')
        row.get_by_label(f"故障 #{issue} 修复结果").fill("\ufeff维修完成\u0085")
        retry = self.panel().get_by_role("button", name="按原编号重试并核对故障请求", exact=True)
        url = f"**/api/maintenance/faults/{issue}/repair/"
        for attempt, field in enumerate(("recovered_at", "repaired_by_id")):
            def incomplete(route):
                reply = route.fetch()
                body = reply.json()
                self.observations.append({"original": body, "missing": field, "payload": route.request.post_data_json})
                route.fulfill(response=reply, json={**body, "fault": {**body["fault"], field: None}})
            self.page.route(url, incomplete, times=1)
            (retry if attempt else row.get_by_role("button", name="登记修复结果")).click()
            expect(self.panel().get_by_role("alert")).to_contain_text("故障写入结果尚未确认")
            expect(retry).to_be_enabled()
        with self.page.expect_response(url) as result:
            retry.click()
        self.assertEqual(result.value.json()["fault"]["repair_result"], "\ufeff维修完成")
        expect(retry).to_have_count(0)
        self.assertEqual(self.database(FaultRequest.objects.count), 2)
        self.assertEqual(self.observations[1]["payload"], self.observations[2]["payload"])
        self.observations.append(result.value.json())


if __name__ == "__main__":
    run_browser_tests(BrowserFaultRecoveryTests)
