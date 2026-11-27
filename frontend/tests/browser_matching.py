"""3.2: real Chromium joins, releases, immediate priority and durable handoffs."""
import json
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect

from browser_application import (
    BrowserApplicationHarness, DUAL, MEMBER, RECEIVED_TIME, run_browser_tests,
)
from browser_search import set_filters, submit_search
from devices.models import (
    ClaimAllocation, ClaimNotification, ClaimHold, DeviceUse, DeviceUseReleaseMatch, DeviceWait, MatchHandoff,
    Notification, Reservation, ScheduledApplication,
)


class BrowserMatchingTests(BrowserApplicationHarness):
    port = 43133

    def setUp(self):
        super().setUp()
        self.clock.return_value = RECEIVED_TIME
        for module in ("views", "reservations", "uses", "cancellations", "matching"):
            self.enterContext(patch(f"devices.{module}.now", return_value=RECEIVED_TIME))
        self.wait_clock = self.enterContext(patch("devices.waiting.now", return_value=RECEIVED_TIME - timedelta(minutes=2)))
        self.usage = self.database(DeviceUse.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            start_at=RECEIVED_TIME - timedelta(hours=2), end_at=RECEIVED_TIME - timedelta(hours=1))
        self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[DUAL],
            start_at=RECEIVED_TIME + timedelta(minutes=60), end_at=RECEIVED_TIME + timedelta(minutes=120))
        self.expected_usages = self.expected_reservations = 1

    def join(self, account, duration):
        self.login(account)
        set_filters(self.page, "16", str(duration))
        submit_search(self.page)
        form = self.open_application("立即使用", risk=True)
        result = self.submit_application(form, status=409).json()
        self.assertEqual(result["reason_code"], "USE_NOT_RELEASED")
        form.get_by_role("button", name="查看等待选项", exact=True).click()
        waiting = form.get_by_role("region", name="确认加入等待", exact=True)
        with self.page.expect_response(lambda response: response.request.method == "POST" and response.url.endswith("/api/waits/")) as joined:
            waiting.get_by_role("button", name="确认加入等待", exact=True).click()
        self.assertEqual(joined.value.status, 201, joined.value.text())
        expect(self.page.get_by_role("region", name="我的等待", exact=True).get_by_text(
            f"等待 #{joined.value.json()['wait']['id']} · 等待中", exact=True,
        )).to_be_visible()
        return joined.value.json()

    def test_real_join_release_and_immediate_preserve_order_and_publish_one_claim(self):
        older = self.join(MEMBER, 90)
        self.page.get_by_role("button", name="退出登录", exact=True).click()
        expect(self.page.get_by_role("heading", name="账号登录", exact=True)).to_be_visible()
        self.wait_clock.return_value += timedelta(minutes=1)
        chosen = self.join(DUAL, 50)
        before = self.database(lambda: list(DeviceWait.objects.order_by("pk").values()))
        self.page.get_by_role("button", name="退出登录", exact=True).click()
        expect(self.page.get_by_role("heading", name="账号登录", exact=True)).to_be_visible()
        self.login(MEMBER)
        usages = self.page.get_by_role("region", name="我的用卡")
        usages.get_by_role("button", name="登记释放", exact=True).click()
        with self.page.expect_response(f"**/api/uses/{self.usage.pk}/release/") as released:
            usages.get_by_role("button", name="确认释放", exact=True).click()
        self.assertEqual(released.value.status, 200, released.value.text())
        self.expected_holds = 1
        set_filters(self.page, "16", "30")
        submit_search(self.page)
        form = self.open_application("立即使用", risk=True)
        rejected = self.submit_application(form, status=409).json()
        self.assertEqual(rejected["reason_code"], "HOLD_OVERLAP")
        expect(form.get_by_role("alert")).to_contain_text("预留")

        def snapshot():
            intake = ScheduledApplication.objects.get(request_id=rejected["request_id"])
            release_event = DeviceUseReleaseMatch.objects.get(usage=self.usage)
            release_handoff = MatchHandoff.objects.get(release_event=release_event)
            self.assertEqual(release_handoff.candidate_id, chosen["wait"]["id"])
            self.assertEqual(release_handoff.result["skipped"], [{
                "wait_id": older["wait"]["id"], "reason": "DURATION_DOES_NOT_FIT",
            }])
            after = list(DeviceWait.objects.order_by("pk").values())
            self.assertEqual(after[1]["status"], "READY")
            after[1]["status"] = "WAITING"
            self.assertEqual(after, before)
            self.assertEqual(DeviceUse.objects.count(), 1)
            self.assertEqual(ClaimHold.objects.count(), 1)
            self.assertEqual(ClaimAllocation.objects.count(), 1)
            self.assertEqual(ClaimNotification.objects.count(), 1)
            self.assertFalse(Notification.objects.exists())
            return {model.__name__: list(model.objects.order_by("pk").values()) for model in (
                DeviceWait, DeviceUse, DeviceUseReleaseMatch, MatchHandoff, ClaimHold, ClaimAllocation, ClaimNotification, Notification,
            )}

        captured = self.database(snapshot)
        evidence = Path(os.environ["STORY32_EVIDENCE_DIR"])
        evidence.mkdir(parents=True, exist_ok=True)
        (evidence / "browser-matching.json").write_text(json.dumps({
            "chromium": self.page.context.browser.version, "before_waits": before,
            "join_receipts": [older, chosen], "release_receipt": released.value.json(),
            "immediate_receipt": rejected, "database": captured,
        }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        self.page.screenshot(path=str(evidence / "browser-matching.png"), full_page=True)


if __name__ == "__main__":
    run_browser_tests(BrowserMatchingTests)
