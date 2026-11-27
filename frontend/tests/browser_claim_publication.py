"""3.3：Chromium中的原子领取发布、真实渲染耗时和读取隔离。"""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Event
from datetime import timedelta
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

from playwright.sync_api import expect
from browser_application import BrowserApplicationHarness, MEMBER, DUAL, RECEIVED_TIME, run_browser_tests
from browser_search import set_filters, submit_search
from django.core.management import call_command
from django.db import connections
from devices import matching
from devices.models import (ClaimAllocation, ClaimHold, ClaimNotification, DeviceUse,
    DeviceUseReleaseMatch, DeviceWait, MatchHandoff, Reservation, ScheduledApplication)


class BrowserClaimPublicationTests(BrowserApplicationHarness):
    port = 43134

    def setUp(self):
        super().setUp()
        self.origin = monotonic()
        self.timeline = []
        self.release_tick = None
        def business_now(module):
            value = RECEIVED_TIME+timedelta(seconds=monotonic()-self.origin)
            if module == "uses":
                self.release_tick = monotonic()
                self.timeline.append({"event": "release_locked_time", "server_time": value.isoformat(), "monotonic": self.release_tick})
            return value
        for module in ("views", "reservations", "uses", "cancellations", "matching"):
            self.enterContext(patch(f"devices.{module}.now", side_effect=lambda module=module: business_now(module)))
        self.clock.return_value = RECEIVED_TIME
        self.wait_clock = self.enterContext(patch("devices.waiting.now", return_value=RECEIVED_TIME-timedelta(minutes=2)))
        self.usage = self.database(DeviceUse.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            start_at=RECEIVED_TIME-timedelta(hours=2), end_at=RECEIVED_TIME-timedelta(hours=1))
        self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[DUAL],
            start_at=RECEIVED_TIME+timedelta(minutes=61), end_at=RECEIVED_TIME+timedelta(minutes=121))
        self.expected_usages = self.expected_reservations = 1

    def join(self, account, duration):
        self.login(account)
        set_filters(self.page, "16", str(duration))
        submit_search(self.page)
        form = self.open_application("立即使用", risk=True)
        response = self.submit_application(form, status=409)
        self.assertEqual(response.json()["reason_code"], "USE_NOT_RELEASED")
        form.get_by_role("button", name="查看等待选项", exact=True).click()
        waiting = form.get_by_role("region", name="确认加入等待", exact=True)
        with self.page.expect_response(lambda response: response.request.method == "POST" and response.url.endswith("/api/waits/")) as joined:
            waiting.get_by_role("button", name="确认加入等待", exact=True).click()
        self.assertEqual(joined.value.status, 201, joined.value.text())
        return joined.value.json()

    def evidence(self, **extra):
        captured = self.database(lambda: {model.__name__: list(model.objects.order_by("pk").values()) for model in (
            DeviceWait, ClaimAllocation, ClaimHold, ClaimNotification, DeviceUseReleaseMatch, MatchHandoff,
            DeviceUse, Reservation, ScheduledApplication)})
        destination = Path(os.environ["STORY33_EVIDENCE_DIR"])
        destination.mkdir(parents=True, exist_ok=True)
        content = {"chromium": self.page.context.browser.version, "timeline": self.timeline,
            "database": captured, **extra}
        (destination/f"{self._testMethodName}.json").write_text(json.dumps(content, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        self.page.screenshot(path=str(destination/f"{self._testMethodName}.png"), full_page=True)
        print("STORY33_BROWSER "+json.dumps(extra, ensure_ascii=False, default=str), flush=True)

    def test_daemon_retry_with_old_two_second_snapshot_in_flight_completes_dom_under_five_seconds(self):
        older = self.join(DUAL, 90)
        self.page.get_by_role("button", name="退出登录", exact=True).click()
        expect(self.page.get_by_role("heading", name="账号登录", exact=True)).to_be_visible()
        self.wait_clock.return_value += timedelta(minutes=1)
        chosen = self.join(MEMBER, 50)
        panel = self.page.get_by_role("region", name="我的等待", exact=True)
        expect(panel.get_by_text(f"等待 #{chosen['wait']['id']} · 等待中", exact=True)).to_be_visible()
        pending, reads = [], []
        def delayed_list(route):
            started = monotonic()
            reply = route.fetch()
            payload = reply.json()
            observation = {"event": "list_snapshot", "request_started": started, "snapshot_received": monotonic(),
                "server_time": payload["server_time"], "waits": payload["waits"]}
            reads.append(observation)
            pending.append((route, reply, observation))
        self.page.route("**/api/waits/", delayed_list)
        panel.get_by_role("button", name="刷新等待记录", exact=True).click()
        for _ in range(150):
            if pending: break
            self.page.wait_for_timeout(10)
        self.assertTrue(pending)
        old = reads[0]
        self.assertTrue(all(record["allocation"] is None for record in old["waits"]))
        self.assertTrue(all(record["status"] == "WAITING" for record in old["waits"]))
        stop, sleeping = Event(), Event()
        output = StringIO()
        writes = matching.write_claim_notification
        fail = [True]
        def fail_once(allocation):
            self.timeline.append({"event": "notification_attempt", "monotonic": monotonic(), "allocation_id": allocation.pk})
            if fail[0]:
                fail[0] = False
                raise matching.ClaimPublicationError("browser notification failure injection")
            return writes(allocation)
        def daemon_sleep(interval):
            self.assertEqual(interval, 1)
            self.timeline.append({"event": "daemon_default_sleep", "seconds": interval, "monotonic": monotonic()})
            sleeping.set()
            sleep(interval)
            if stop.is_set():
                raise KeyboardInterrupt
        def daemon():
            try:
                call_command("scan_matching", stdout=output)
            finally:
                connections.close_all()
        link = panel.locator('a[href^="#claim-allocation-"]')
        complete = False
        with ThreadPoolExecutor(max_workers=1) as pool, \
                patch("devices.matching.write_claim_notification", side_effect=fail_once), \
                patch("devices.management.commands.scan_matching.sleep", side_effect=daemon_sleep):
            future = pool.submit(daemon)
            try:
                self.assertTrue(sleeping.wait(timeout=3))
                usages = self.page.get_by_role("region", name="我的用卡")
                usages.get_by_role("button", name="登记释放", exact=True).click()
                with self.page.expect_response(f"**/api/uses/{self.usage.pk}/release/") as released:
                    usages.get_by_role("button", name="确认释放", exact=True).click()
                self.assertEqual(released.value.status, 200, released.value.text())
                self.assertNotIn("delivered_at", old)
                self.assertLess(old["snapshot_received"], self.release_tick)
                while monotonic()-self.release_tick <= 5:
                    for item in list(pending):
                        route, reply, observation = item
                        if monotonic()-observation["request_started"] >= 2:
                            observation["delivered_at"] = monotonic()
                            route.fulfill(response=reply)
                            pending.remove(item)
                    self.page.wait_for_timeout(10)
                    complete = (link.count() == 1 and link.is_visible()
                        and panel.get_by_text("服务器 A · GPU-A · 50 分钟", exact=True).is_visible()
                        and panel.get_by_text("领取截止（北京时间）", exact=False).is_visible())
                    if complete: break
                dom_tick = monotonic()
                elapsed = dom_tick-self.release_tick
                self.timeline.append({"event": "complete_dom_visible", "monotonic": dom_tick,
                    "browser_monotonic_ms": self.page.evaluate("performance.now()"), "elapsed_seconds": elapsed,
                    "complete_gpu_entry_deadline": complete})
            finally:
                stop.set()
                future.result(timeout=4)
        self.expected_holds = 1
        allocation = self.database(ClaimAllocation.objects.get)
        self.page.unroute("**/api/waits/", delayed_list)
        link.click()
        expect(self.page.get_by_role("region", name="本次领取信息", exact=True).get_by_text(
            "仅核对本次领取信息，尚未登记开始", exact=True)).to_be_visible()
        self.evidence(join_receipts=[older, chosen], release_receipt=released.value.json(),
            allocation_id=allocation.pk, list_reads=reads, daemon_stdout=output.getvalue(),
            nfr005={"elapsed_seconds": elapsed, "passes": complete and elapsed <= 5,
                "old_snapshot_in_flight_before_release": True, "real_scan_matching_daemon_default_sleep_seconds": 1,
                "includes_notification_failure_retry_and_two_second_get": True})
        self.assertTrue(complete)
        self.assertLessEqual(elapsed, 5)
        self.assertGreaterEqual(len(reads), 2)
        self.assertLess(reads[1]["request_started"]-reads[0]["delivered_at"], .5)

    def test_damaged_detail_and_late_old_identity_response_never_restore_claim(self):
        self.database(DeviceWait.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            registered_at=RECEIVED_TIME-timedelta(minutes=1), sequence=1, duration_minutes=30)
        self.database(DeviceUse.objects.filter(pk=self.usage.pk).update, released_at=RECEIVED_TIME)
        self.database(DeviceUseReleaseMatch.objects.create, usage=self.usage, created_at=RECEIVED_TIME, ready_at=RECEIVED_TIME)
        self.database(matching.scan_matching)
        self.expected_holds = 1
        allocation = self.database(ClaimAllocation.objects.get)
        self.login(MEMBER)
        panel = self.page.get_by_role("region", name="我的等待", exact=True)
        link = panel.get_by_role("link", name=f"核对领取信息 · 分配 #{allocation.pk}", exact=True)
        expect(link).to_be_visible()
        self.page.route(f"**/api/claim-allocations/{allocation.pk}/", lambda route: route.fulfill(status=200,
            json={"server_time": RECEIVED_TIME.isoformat(), "allocation": {"id": allocation.pk}, "within_window": True, "message": "bad"}), times=1)
        link.click()
        expect(panel.get_by_role("alert")).to_contain_text("尚未核对")
        # 3.4保留原ID只读核查入口，但损坏详情不得恢复领取资格或动作。
        detail = self.page.get_by_role("region", name="本次领取信息", exact=True)
        expect(detail.get_by_text(f"领取分配 #{allocation.pk}", exact=True)).to_be_visible()
        expect(detail.get_by_role("button", name="确认领取并登记开始", exact=True)).to_have_count(0)
        expect(detail.get_by_text("本次仍在领取窗口内", exact=True)).to_have_count(0)
        expect(detail.get_by_role("button", name="核查原领取结果", exact=True)).to_be_visible()
        held = []
        self.page.route("**/api/waits/", lambda route: held.append((route, route.fetch())), times=1)
        panel.get_by_role("button", name="刷新等待记录", exact=True).click()
        for _ in range(100):
            if held: break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        self.switch_account(DUAL)
        # 已发出的本人读取仍是旧账号的成功响应，身份变化后必须丢弃。
        self.page.get_by_role("button", name="刷新登录状态", exact=True).click() if self.page.get_by_role("button", name="刷新登录状态", exact=True).count() else self.page.reload()
        held[0][0].fulfill(response=held[0][1])
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        expect(self.page.get_by_role("region", name="我的等待", exact=True).get_by_text("暂无等待记录", exact=True)).to_be_visible()
        expect(self.page.get_by_role("link", name=f"核对领取信息 · 分配 #{allocation.pk}", exact=True)).to_have_count(0)
        self.evidence(allocation_id=allocation.pk, old_response=held[0][1].json(), identity=DUAL)

    def ready_surface(self):
        self.database(DeviceWait.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            registered_at=RECEIVED_TIME-timedelta(minutes=1), sequence=1, duration_minutes=30)
        self.database(DeviceUse.objects.filter(pk=self.usage.pk).update, released_at=RECEIVED_TIME)
        self.database(DeviceUseReleaseMatch.objects.create, usage=self.usage, created_at=RECEIVED_TIME, ready_at=RECEIVED_TIME)
        self.database(matching.scan_matching)
        self.expected_holds = 1
        allocation = self.database(ClaimAllocation.objects.get)
        self.login(MEMBER)
        panel = self.page.get_by_role("region", name="我的等待", exact=True)
        link = panel.get_by_role("link", name=f"核对领取信息 · 分配 #{allocation.pk}", exact=True)
        expect(link).to_be_visible()
        return allocation, panel, link

    def test_open_detail_crosses_deadline_with_all_followup_list_responses_held(self):
        allocation, panel, link = self.ready_surface()
        start = monotonic()
        near_deadline = allocation.expires_at-timedelta(seconds=2)
        held = []
        with patch("devices.views.now", side_effect=lambda: near_deadline+timedelta(seconds=monotonic()-start)):
            with self.page.expect_response("**/api/waits/"):
                panel.get_by_role("button", name="刷新等待记录", exact=True).click()
            link.click()
            detail = self.page.get_by_role("region", name="本次领取信息", exact=True)
            expect(detail.get_by_text("本次仍在领取窗口内", exact=True)).to_be_visible()
            positive_at = monotonic()
            self.page.route("**/api/waits/", lambda route: held.append(route))
            panel.get_by_role("button", name="刷新等待记录", exact=True).click()
            for _ in range(60):
                if held: break
                self.page.wait_for_timeout(10)
            self.assertTrue(held)
            expect(detail.get_by_text("本次当前不可领取，请刷新等待记录", exact=True)).to_be_visible(timeout=5000)
            expect(detail.get_by_text("本次仍在领取窗口内", exact=True)).to_have_count(0)
            self.evidence(allocation_id=allocation.pk, positive_at=positive_at, negative_at=monotonic(),
                held_followup_lists=len(held), no_followup_list_response_released=True, local_monotonic_crossed_deadline=True)

    def test_two_second_old_detail_response_near_expiry_cannot_show_window_inside(self):
        allocation, panel, link = self.ready_surface()
        start = monotonic()
        near_deadline = allocation.expires_at-timedelta(seconds=1)
        held_lists, captured = [], []
        self.page.route("**/api/waits/", lambda route: held_lists.append(route))
        def slow_detail(route):
            requested_at = monotonic()
            reply = route.fetch()
            captured.append({"requested_at": requested_at, "reply": reply.json()})
            sleep(2)
            captured[-1]["delivered_at"] = monotonic()
            route.fulfill(response=reply)
        self.page.route(f"**/api/claim-allocations/{allocation.pk}/", slow_detail)
        with patch("devices.views.now", side_effect=lambda: near_deadline+timedelta(seconds=monotonic()-start)):
            # 3.4先显示不授予资格的只读核查框，必须等待真实慢详情送达再判定。
            with self.page.expect_response(f"**/api/claim-allocations/{allocation.pk}/"):
                link.click()
            detail = self.page.get_by_role("region", name="本次领取信息", exact=True)
            expect(detail.get_by_text("本次当前不可领取，请刷新等待记录", exact=True)).to_be_visible()
            expect(detail.get_by_text("本次仍在领取窗口内", exact=True)).to_have_count(0)
        self.assertTrue(captured[0]["reply"]["within_window"])
        self.assertGreaterEqual(captured[0]["delivered_at"]-captured[0]["requested_at"], 2)
        self.evidence(allocation_id=allocation.pk, old_detail_response=captured, conservative_response_age=True)

    def test_double_click_slow_detail_dispatches_one_read(self):
        allocation, panel, link = self.ready_surface()
        held = []
        self.page.route(f"**/api/claim-allocations/{allocation.pk}/", lambda route: held.append((route, route.fetch())))
        link.dblclick()
        for _ in range(100):
            if held: break
            self.page.wait_for_timeout(20)
        self.page.wait_for_timeout(100)
        self.assertEqual(len(held), 1)
        expect(link).to_have_attribute("aria-disabled", "true")
        held[0][0].fulfill(response=held[0][1])
        detail = self.page.get_by_role("region", name="本次领取信息", exact=True)
        expect(detail.get_by_text(f"领取分配 #{allocation.pk}", exact=True)).to_be_visible()
        expect(detail.get_by_text("本次仍在领取窗口内", exact=True)).to_be_visible()
        self.page.unroute(f"**/api/claim-allocations/{allocation.pk}/")
        self.evidence(allocation_id=allocation.pk, detail_read_count=len(held), double_click_guard=True)

    def test_same_account_identity_recheck_requires_fresh_successful_list(self):
        allocation, panel, link = self.ready_surface()
        held = []
        self.page.route("**/api/waits/", lambda route: held.append(route))
        # Deliberately leave a pre-verification poll in flight. Its response is
        # obsolete after SESSION_CHANGED and must not be used to test the fresh
        # epoch's error surface (the former held[0] race).
        panel.get_by_role("button", name="刷新等待记录", exact=True).click()
        for _ in range(150):
            if held: break
            self.page.wait_for_timeout(20)
        self.assertTrue(held)
        old_count = len(held)
        identities = []
        self.page.route("**/api/auth/me/", lambda route: identities.append((route, route.fetch())))
        self.page.route(f"**/api/claim-allocations/{allocation.pk}/", lambda route: route.fulfill(status=409,
            json={"code": "SESSION_CHANGED", "message": "登录会话需重新核对"}), times=1)
        link.click()
        for _ in range(150):
            if identities: break
            self.page.wait_for_timeout(20)
        self.assertTrue(identities)
        for route in held[:old_count]:
            route.fulfill(status=503, json={"code": "TEMPORARY_FAILURE", "message": "旧轮询不可读取"})
        self.page.unroute("**/api/auth/me/")
        identities[0][0].fulfill(response=identities[0][1])
        for _ in range(150):
            if len(held) > old_count: break
            self.page.wait_for_timeout(20)
        self.assertGreater(len(held), old_count)
        expect(self.page.get_by_text(MEMBER, exact=True)).to_be_visible()
        expect(self.page.get_by_role("link", name=f"核对领取信息 · 分配 #{allocation.pk}", exact=True)).to_have_count(0)
        held[old_count].fulfill(status=503, json={"code": "TEMPORARY_FAILURE", "message": "等待记录暂不可读取"})
        expect(panel.get_by_role("alert")).to_contain_text("等待记录暂不可读取")
        expect(self.page.get_by_role("link", name=f"核对领取信息 · 分配 #{allocation.pk}", exact=True)).to_have_count(0)
        self.page.unroute("**/api/waits/")
        for route in held[old_count+1:]:
            route.fulfill(response=route.fetch())
        panel.get_by_role("button", name="刷新等待记录", exact=True).click()
        expect(link).to_be_visible()
        self.evidence(allocation_id=allocation.pk, identity=MEMBER, stale_list_hidden_until_fresh_success=True,
            stale_pre_identity_reads=old_count, rejected_fresh_read_index=old_count)


if __name__ == "__main__":
    run_browser_tests(BrowserClaimPublicationTests)
