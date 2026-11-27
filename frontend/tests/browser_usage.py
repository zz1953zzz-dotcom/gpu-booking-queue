"""用真实 Chromium 和隔离 PostgreSQL 验证故事 2.7。"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch
from urllib.request import Request, urlopen

from playwright.sync_api import expect

from browser_application import DUAL, MEMBER, RECEIVED_TIME, BrowserApplicationHarness, run_browser_tests
from browser_search import set_filters, submit_search
from devices.models import DeviceUse, DeviceUseReleaseMatch, Reservation


class BrowserUsageTests(BrowserApplicationHarness):
    def setUp(self):
        super().setUp()
        self.start = RECEIVED_TIME.replace(hour=6, minute=0)
        self.end = self.start + timedelta(hours=2)
        self.use_clock = self.enterContext(patch("devices.uses.now"))
        self.at(self.start + timedelta(minutes=70))

    def at(self, when):
        self.use_clock.return_value = when
        self.clock.return_value = when

    def uses_panel(self):
        return self.page.get_by_role("region", name="我的用卡")

    def read_card(self, response):
        return next(item for item in response.json()["matches"] if item["id"] == self.card.pk)

    def reserve(self, *, start, end, user=MEMBER, **fields):
        self.expected_reservations += 1
        return self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[user],
                             start_at=start, end_at=end, **fields)

    def seed_use(self, *, reservation=None, **fields):
        self.expected_usages += 1
        return self.database(DeviceUse.objects.create, device=self.card, user_id=self.accounts[MEMBER],
                             reservation=reservation, start_at=self.start, end_at=self.end, **fields)

    def evidence(self, **values):
        if os.getenv("STORY27_EVIDENCE"):
            print("STORY27_BROWSER " + json.dumps({"case": self._testMethodName, **values}, ensure_ascii=False), flush=True)

    def test_estimate_changes_independent_fields_and_group_search(self):
        self.verify_estimate(initial=None)

    def test_estimate_overwrites_existing_value_and_updates_group_search(self):
        self.verify_estimate(initial=self.start + timedelta(minutes=100))

    def verify_estimate(self, *, initial):
        reservation = self.reserve(start=self.start, end=self.end, started_at=self.start, status="STARTED")
        use = self.seed_use(reservation=reservation, estimated_end_at=initial,
                            estimate_updated_at=self.start if initial else None)
        self.login(MEMBER)
        set_filters(self.page, "16", "30")
        prior = self.read_card(submit_search(self.page))
        self.assertEqual(any(reason["code"] == "ESTIMATE_MISSING" for reason in prior["availability"]["reasons"]),
                         initial is None)
        tile = self.page.locator(f'[data-device-id="{use.device_id}"]')
        tile.get_by_text("查看原因与时段", exact=False).click()
        if initial is None:
            missing = tile.locator('[data-reason="ESTIMATE_MISSING"] dd')
            expect(missing.get_by_text("未填写，需联系确认", exact=True)).to_be_visible()

        panel = self.uses_panel()
        expect(panel.get_by_text(f"用卡 #{use.id} · 使用中")).to_be_visible()
        panel.get_by_role("button", name="更新预计结束", exact=True).click()
        panel.get_by_label("预计结束（可选，北京时间）").fill("2026-12-31T16:20")
        with self.page.expect_response(f"**/api/uses/{use.pk}/estimate/") as result:
            panel.get_by_role("button", name="保存预计结束", exact=True).click()
        self.assertEqual(result.value.status, 200, result.value.text())
        saved = result.value.json()["usage"]
        expect(panel.get_by_text("16:20:00", exact=False)).to_be_visible()
        expect(panel.get_by_text("15:10:00", exact=False)).to_be_visible()
        expect(panel.get_by_text("16:00:00", exact=False)).to_be_visible()
        self.assertEqual(saved["end_at"], self.end.isoformat())
        reservation_panel = self.page.get_by_role("region", name="我的预约")
        expect(reservation_panel.get_by_text("预计结束", exact=False)).to_contain_text("16:20:00")

        self.switch_account(DUAL)
        self.page.reload()
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        set_filters(self.page, "16", "30")
        refreshed = self.read_card(submit_search(self.page))
        reason = next(item for item in refreshed["availability"]["reasons"] if item["code"] == "USE_OVERLAP")
        self.assertEqual((reason["estimated_end_at"], reason["estimate_updated_at"], reason["period"]["end_at"]),
                         (saved["estimated_end_at"], saved["estimate_updated_at"], saved["end_at"]))
        tile.get_by_text("查看原因与时段", exact=False).click()
        details = tile.locator('[data-reason="USE_OVERLAP"]')
        for label, value in (("确认用卡至", "16:00:00"), ("预计结束", "16:20:00"), ("预计信息更新时间", "15:10:00")):
            row = details.locator("div").filter(has=self.page.get_by_text(label, exact=True))
            expect(row.locator("dd")).to_contain_text(value)
        self.evidence(usage=saved, group_use_reason=reason)

    def test_release_with_lost_response_replays_original_and_preserves_next_reservation(self):
        use = self.seed_use()
        successor = self.reserve(start=self.end, end=self.end + timedelta(hours=1), user=DUAL)
        self.at(self.start + timedelta(minutes=90))
        self.login(MEMBER)
        panel = self.uses_panel()
        panel.get_by_role("button", name="登记释放", exact=True).click()
        confirmation = panel.get_by_role("form")
        path = f"**/api/uses/{use.pk}/release/"
        lost = []

        def discard_response(route):
            upstream = route.fetch()
            lost.append((upstream.status, upstream.json()))
            route.abort("timedout")

        self.page.route(path, discard_response, times=1)
        confirmation.get_by_role("button", name="确认释放").click()
        expect(panel.get_by_role("alert")).to_contain_text("释放结果还没确认")
        self.at(self.start + timedelta(minutes=91))
        with self.page.expect_response(path) as retried:
            confirmation.get_by_role("button", name="确认释放").click()
        self.assertEqual(retried.value.status, 200, retried.value.text())
        first = lost[0][1]["usage"]
        second = retried.value.json()["usage"]
        self.assertEqual(lost[0][0], 200)
        self.assertEqual((first["released_at"], first["release_event_id"]), (second["released_at"], second["release_event_id"]))
        self.assertEqual(second["released_at"], (self.start + timedelta(minutes=90)).isoformat())
        self.assertIsNotNone(second["release_event_id"])
        expect(panel.get_by_text(f"用卡 #{use.id} · 已结束")).to_be_visible()
        expect(panel.get_by_role("status")).to_contain_text("15:30:00")

        self.at(self.start + timedelta(minutes=90))
        set_filters(self.page, "16", "80")
        card = self.read_card(submit_search(self.page))
        availability = card["availability"]
        self.assertEqual(availability["handoff_window"], {"start_at": second["released_at"], "end_at": self.end.isoformat()})
        self.assertEqual([reason.get("reservation_id") for reason in availability["reasons"]], [successor.pk])
        expect(self.page.locator(f'[data-device-id="{use.device_id}"]').get_by_text("可交接空档", exact=False)).to_be_visible()
        self.evidence(first=first, retry=second, handoff_window=availability["handoff_window"], successor_id=successor.pk)

    def test_refresh_after_lost_release_updates_linked_reservation(self):
        reservation = self.reserve(start=self.start, end=self.end, started_at=self.start, status="STARTED")
        use = self.seed_use(reservation=reservation)
        self.at(self.start + timedelta(minutes=90))
        self.login(MEMBER)
        reservations = self.page.get_by_role("region", name="我的预约")
        expect(reservations.get_by_text(f"预约 #{reservation.pk} · 使用中")).to_be_visible()
        panel = self.uses_panel()
        panel.get_by_role("button", name="登记释放", exact=True).click()
        committed = []

        def discard_response(route):
            upstream = route.fetch()
            committed.append((upstream.status, upstream.json()["usage"]))
            route.abort("timedout")

        self.page.route(f"**/api/uses/{use.pk}/release/", discard_response, times=1)
        panel.get_by_role("button", name="确认释放").click()
        expect(panel.get_by_role("alert")).to_contain_text("释放结果还没确认")
        panel.get_by_role("button", name="刷新用卡").click()
        expect(panel.get_by_text(f"用卡 #{use.id} · 已结束")).to_be_visible()
        expect(reservations.get_by_text(f"预约 #{reservation.pk} · 已结束")).to_be_visible()
        expect(panel.get_by_role("status")).to_contain_text("15:30:00")
        self.assertEqual(committed[0][0], 200)
        self.evidence(release=committed[0][1], reservation_id=reservation.pk)

    def test_clear_estimate_keeps_confirmed_period_and_actual_occupancy(self):
        use = self.seed_use(estimated_end_at=self.start + timedelta(minutes=60),
                            estimate_updated_at=self.start)
        self.login(MEMBER)
        panel = self.uses_panel()
        panel.get_by_role("button", name="更新预计结束", exact=True).click()
        panel.get_by_label("预计结束（可选，北京时间）").fill("")
        with self.page.expect_response(f"**/api/uses/{use.pk}/estimate/") as result:
            panel.get_by_role("button", name="保存预计结束", exact=True).click()
        self.assertEqual(result.value.status, 200, result.value.text())
        current = result.value.json()["usage"]
        self.assertIsNone(current["estimated_end_at"])
        self.assertIsNone(current["released_at"])
        self.assertEqual((current["start_at"], current["end_at"], current["status"]),
                         (self.start.isoformat(), self.end.isoformat(), "IN_USE"))
        expect(panel.get_by_text("未填写，需联系确认", exact=True)).to_be_visible()
        set_filters(self.page, "16", "30")
        availability = self.read_card(submit_search(self.page))["availability"]
        self.assertIn("USE_OVERLAP", [reason["code"] for reason in availability["reasons"]])
        self.assertIsNone(availability["handoff_window"])
        self.assertEqual(self.database(DeviceUseReleaseMatch.objects.count), 0)
        self.evidence(cleared=current, availability=availability)

    def test_concurrent_http_releases_return_one_original_result(self):
        use = self.seed_use()
        self.login(MEMBER)
        token = self.page.context.request.get(f"{self.live_server_url}/api/auth/csrf/").json()["csrf_token"]
        cookies = "; ".join(f"{cookie['name']}={cookie['value']}" for cookie in self.page.context.cookies())
        start = Barrier(2)
        self.at(self.start + timedelta(minutes=90))

        def release():
            start.wait(timeout=5)
            request = Request(f"{self.live_server_url}/api/uses/{use.pk}/release/", data=b"{}", method="POST",
                              headers={"Cookie": cookies, "X-CSRFToken": token, "Content-Type": "application/json",
                                       "X-Application-Account": str(self.accounts[MEMBER])})
            with urlopen(request, timeout=10) as response:
                return response.status, json.load(response)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(release), pool.submit(release)
            results = [first.result(timeout=15), second.result(timeout=15)]
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0][0], 200)
        current = results[0][1]["usage"]
        self.assertEqual(current["released_at"], (self.start + timedelta(minutes=90)).isoformat())
        matches = self.database(lambda: list(DeviceUseReleaseMatch.objects.filter(usage_id=use.pk).values()))
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["id"], current["release_event_id"])
        self.evidence(responses=results, matching_count=len(matches))

    def test_refresh_updates_untouched_estimate_editor(self):
        use = self.seed_use(estimated_end_at=self.start + timedelta(minutes=100),
                            estimate_updated_at=self.start)
        self.login(MEMBER)
        panel = self.uses_panel()
        panel.get_by_role("button", name="更新预计结束", exact=True).click()
        editor = panel.get_by_label("预计结束（可选，北京时间）")
        expect(editor).to_have_value("2026-12-31T15:40")
        token = self.page.context.request.get(f"{self.live_server_url}/api/auth/csrf/").json()["csrf_token"]
        changed = self.page.context.request.patch(f"{self.live_server_url}/api/uses/{use.pk}/estimate/",
            data={"estimated_end_at": (self.end + timedelta(minutes=20)).isoformat()},
            headers={"X-CSRFToken": token, "X-Application-Account": str(self.accounts[MEMBER])})
        self.assertEqual(changed.status, 200, changed.text())
        panel.get_by_role("button", name="刷新用卡").click()
        expect(editor).to_have_value("2026-12-31T16:20")
        with self.page.expect_response(f"**/api/uses/{use.pk}/estimate/") as saved:
            panel.get_by_role("button", name="保存预计结束", exact=True).click()
        self.assertEqual(saved.value.json()["usage"]["estimated_end_at"], changed.json()["usage"]["estimated_end_at"])
        self.evidence(after_refresh=saved.value.json()["usage"])


if __name__ == "__main__":
    run_browser_tests(BrowserUsageTests)
