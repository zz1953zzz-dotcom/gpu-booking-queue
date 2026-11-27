"""3.4 built Vue + Chromium + real HTTP + committed isolated PostgreSQL."""
import json
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from playwright.sync_api import expect
from browser_application import BrowserApplicationHarness, MEMBER, DUAL, RECEIVED_TIME, run_browser_tests
from browser_search import search_form, set_filters, submit_search
from devices import claims, matching, uses
from devices.models import ClaimAllocation, ClaimHold, ClaimNotification, Device, DeviceUse, DeviceWait, Reservation


class BrowserClaimTests(BrowserApplicationHarness):
    port = 43135

    def setUp(self):
        super().setUp()
        self.at = RECEIVED_TIME
        for module in ("claims", "matching", "views", "reservations", "uses"):
            self.enterContext(patch(f"devices.{module}.now", side_effect=lambda: self.at))
        ingress = claims.lock_ingress
        self.enterContext(patch("devices.claims.lock_ingress", side_effect=lambda allocation_id, **kwargs:
            ingress(allocation_id, received_at=self.at)))
        self.waiting = self.database(DeviceWait.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            registered_at=self.at-timedelta(minutes=2), sequence=1, duration_minutes=30)
        self.database(matching.scan_matching)
        self.allocation = self.database(ClaimAllocation.objects.get)
        self.expected_holds = 1
        self.at += timedelta(minutes=4)
        self.login(MEMBER)
        self.panel = self.page.get_by_role("region", name="我的等待", exact=True)
        self.panel.get_by_role("link", name=f"核对领取信息 · 分配 #{self.allocation.pk}", exact=True).click()
        self.detail = self.page.get_by_role("region", name="本次领取信息", exact=True)
        expect(self.detail.get_by_role("button", name="确认领取并登记开始", exact=True)).to_be_enabled()
        self.url = f"**/api/claim-allocations/{self.allocation.pk}/claim/"

    def evidence(self, **extra):
        snapshot = self.database(lambda: {model.__name__: list(model.objects.order_by("pk").values())
            for model in (DeviceWait, ClaimAllocation, ClaimHold, ClaimNotification, DeviceUse)})
        destination = Path(os.environ["STORY34_EVIDENCE_DIR"])
        destination.mkdir(parents=True, exist_ok=True)
        snapshot.update(extra, chromium=self.page.context.browser.version,
            browser_monotonic_ms=self.page.evaluate("performance.now()"))
        (destination/f"{self._testMethodName}.json").write_text(json.dumps(snapshot,
            ensure_ascii=False, default=str, indent=2), encoding="utf-8")
        self.page.screenshot(path=str(destination/f"{self._testMethodName}.png"), full_page=True)

    def click_claim(self):
        with self.page.expect_response(self.url) as reply:
            self.detail.get_by_role("button", name="确认领取并登记开始", exact=True).click()
        return reply.value

    def assert_success(self):
        self.expected_usages = 1
        expect(self.detail.get_by_text("原领取回执：用卡 #", exact=False)).to_be_visible()
        uses = self.page.get_by_role("region", name="我的用卡", exact=True)
        expect(uses.get_by_role("button", name="登记释放", exact=True)).to_be_visible()
        expect(uses.get_by_role("button", name="更新预计结束", exact=True)).to_be_visible()
        self.assertEqual(self.database(DeviceUse.objects.filter(allocation=self.allocation).count), 1)
        self.assertEqual(self.database(DeviceWait.objects.get, pk=self.waiting.pk).status, "CLAIMED")

    def test_success_refreshes_usage_and_keeps_full_original_duration(self):
        reply = self.click_claim()
        self.assertEqual(reply.status, 200, reply.text())
        self.assert_success()
        result = reply.json()
        self.assertEqual(result["usage"]["start_at"], self.at.isoformat())
        self.assertEqual(result["usage"]["end_at"], (self.at+timedelta(minutes=30)).isoformat())
        self.evidence(result=result, used_original_duration_minutes=30)

    def test_real_202_immediately_shows_processing_then_polls_original_terminal(self):
        def accept_only(allocation_id, *, account_id):
            intake = claims.receive_claim(allocation_id, account_id=account_id)
            return intake if isinstance(intake, tuple) else claims.response(intake)
        with patch("devices.claims.submit_claim", side_effect=accept_only):
            reply = self.click_claim()
        self.assertEqual(reply.status, 202, reply.text())
        expect(self.detail.get_by_role("status")).to_have_text("领取处理中")
        expect(self.detail.get_by_role("button", name="确认领取并登记开始", exact=True)).to_have_count(0)
        self.assertEqual(self.database(DeviceWait.objects.get, pk=self.waiting.pk).status, "PROCESSING")
        result = self.database(claims.settle_claim, self.allocation.pk)
        self.assert_success()
        self.evidence(pending=reply.json(), terminal=result)

    def lose_response(self):
        saved = {}
        def drop(route):
            reply = route.fetch()
            saved["result"] = reply.json()
            route.abort("failed")
        self.page.route(self.url, drop, times=1)
        self.detail.get_by_role("button", name="确认领取并登记开始", exact=True).click()
        self.expected_usages = 1
        expect(self.panel.get_by_role("alert")).to_contain_text("领取结果还没确认")
        return saved

    def test_lost_response_query_recovers_original_use_and_preserves_inputs(self):
        set_filters(self.page, "19", "35")
        saved = self.lose_response()
        self.detail.get_by_role("button", name="核查原领取结果", exact=True).click()
        self.assert_success()
        expect(search_form(self.page).get_by_label("最低总显存（GB）", exact=True)).to_have_value("19")
        expect(search_form(self.page).get_by_label("预计使用时长（分钟）", exact=True)).to_have_value("35")
        self.evidence(original=saved["result"], query_recovered_same_use=True, inputs=["19", "35"])

    def test_lost_response_retry_uses_same_allocation_without_second_usage(self):
        saved = self.lose_response()
        with self.page.expect_response(self.url) as retried:
            self.detail.get_by_role("button", name="按原分配重试领取", exact=True).click()
        self.assertEqual(retried.value.json(), saved["result"])
        self.assert_success()
        self.evidence(original=saved["result"], retried=retried.value.json())

    def test_damaged_receipt_is_unknown_until_original_query(self):
        saved = {}
        def damage(route):
            reply = route.fetch()
            payload = reply.json()
            saved["original"] = payload
            damaged = json.loads(json.dumps(payload))
            damaged["usage"]["device_id"] = self.risky.pk
            route.fulfill(status=200, json=damaged)
        self.page.route(self.url, damage, times=1)
        self.click_claim()
        self.expected_usages = 1
        expect(self.panel.get_by_role("alert")).to_contain_text("领取结果还没确认")
        expect(self.detail.get_by_text("原领取回执：用卡 #", exact=False)).to_have_count(0)
        self.detail.get_by_role("button", name="核查原领取结果", exact=True).click()
        self.assert_success()
        self.evidence(original=saved["original"], damaged_receipt_not_accepted=True)

    def test_late_old_identity_claim_response_cannot_restore_success_surface(self):
        held = []
        self.page.route(self.url, lambda route: held.append((route, route.fetch())))
        self.detail.get_by_role("button", name="确认领取并登记开始", exact=True).click()
        for _ in range(100):
            if held:
                break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        self.expected_usages = 1
        self.switch_account(DUAL)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        held[0][0].fulfill(response=held[0][1])
        expect(self.page.get_by_role("region", name="本次领取信息", exact=True)).to_have_count(0)
        expect(self.page.get_by_role("region", name="我的用卡", exact=True).get_by_text("暂无用卡记录", exact=True)).to_be_visible()
        self.evidence(old_response=held[0][1].json(), identity=DUAL, stale_response_ignored=True)


    def test_success_requery_converts_hold_to_actual_use_and_keeps_search_inputs(self):
        self.clock.return_value = self.at
        set_filters(self.page, "19", "30")
        submit_search(self.page)
        card = self.page.locator(f'[data-device-id="{self.card.pk}"]')
        expect(card.locator('[data-reason="HOLD_OVERLAP"]')).to_have_count(1)
        with self.page.expect_response("**/api/devices/search/**") as requery:
            reply = self.click_claim()
        self.assertEqual(reply.status, 200, reply.text())
        self.assert_success()
        expect(card.locator('[data-reason="HOLD_OVERLAP"]')).to_have_count(0)
        expect(card.locator('[data-reason="USE_OVERLAP"]')).to_have_count(1)
        expect(card.get_by_text("0 人", exact=True)).to_be_visible()
        expect(search_form(self.page).get_by_label("最低总显存（GB）", exact=True)).to_have_value("19")
        expect(search_form(self.page).get_by_label("预计使用时长（分钟）", exact=True)).to_have_value("30")
        result = requery.value.json()
        selected = next(item for item in result["matches"] if item["id"] == self.card.pk)
        reasons = selected["availability"]["reasons"]
        use = next(item for item in reasons if item["code"] == "USE_OVERLAP")
        self.assertEqual(use["period"]["start_at"], reply.json()["usage"]["start_at"])
        self.assertEqual(use["period"]["end_at"], reply.json()["usage"]["end_at"])
        self.evidence(confirmed=reply.json(), refreshed_search=result, inputs=["19", "30"], old_hold_absent=True)

    def test_lost_success_reload_then_query_preserves_original_allocation_and_usage(self):
        saved = self.lose_response()
        self.page.reload()
        self.panel = self.page.get_by_role("region", name="我的等待", exact=True)
        expect(self.panel.get_by_text(f"等待 #{self.waiting.pk} · 已领取", exact=True)).to_be_visible()
        self.panel.get_by_role("link", name=f"核对领取信息 · 分配 #{self.allocation.pk}", exact=True).click()
        self.detail = self.page.get_by_role("region", name="本次领取信息", exact=True)
        self.assert_success()
        expected_id = saved["result"]["usage"]["id"]
        expect(self.detail.get_by_text(f"原领取回执：用卡 #{expected_id}", exact=False)).to_be_visible()
        self.assertEqual(self.database(DeviceUse.objects.get, allocation=self.allocation).pk, expected_id)
        self.evidence(original=saved["result"], reload_query_same_allocation=True, same_use_id=expected_id)

    def test_contradictory_detail_results_and_processing_states_are_rejected(self):
        detail_url = f"**/api/claim-allocations/{self.allocation.pk}/"
        rejected = {"code": "CLAIM_REJECTED", "outcome": "CLAIM_CONFLICT", "allocation_id": self.allocation.pk,
            "wait_id": self.waiting.pk, "wait_status": "WAITING", "decided_at": self.at.isoformat(), "message": "冲突"}
        def mismatch(payload):
            payload["result"] = rejected
        def ready_terminal(payload):
            payload["allocation"].update(result=rejected, outcome="CLAIM_CONFLICT")
            payload.update(result=rejected, message="冲突")
        def closed_empty(payload):
            payload["allocation"]["status"] = "CLOSED"
        def ready_processing(payload):
            payload["processing"] = True
        def processing_not_pending(payload):
            payload["allocation"].update(status="PROCESSING", received_at=self.at.isoformat(),
                processing_deadline=(self.at+timedelta(seconds=30)).isoformat())
        observed = []
        for mutate in (mismatch, ready_terminal, closed_empty, ready_processing, processing_not_pending):
            def damage(route, _request=None, mutate=mutate):
                payload = route.fetch().json()
                mutate(payload)
                observed.append(payload)
                route.fulfill(status=200, json=payload)
            self.page.route(detail_url, damage, times=1)
            with self.page.expect_response(detail_url):
                self.panel.get_by_role("link", name=f"核对领取信息 · 分配 #{self.allocation.pk}", exact=True).click()
            expect(self.panel.get_by_role("alert")).to_contain_text("尚未核对")
            expect(self.detail.get_by_role("button", name="核查原领取结果", exact=True)).to_be_enabled()
            expect(self.detail.get_by_role("button", name="确认领取并登记开始", exact=True)).to_have_count(0)
            expect(self.detail.get_by_text("原领取回执：用卡 #", exact=False)).to_have_count(0)
        self.assertEqual(self.database(DeviceUse.objects.count), 0)
        self.assertEqual(len(observed), 5)
        self.evidence(contradictory_details=observed, accepted_successes=0)

    def test_rejected_receipt_with_usage_is_unknown_without_fake_usage(self):
        damaged = {"code": "CLAIM_REJECTED", "outcome": "CLAIM_CONFLICT", "allocation_id": self.allocation.pk,
            "wait_id": self.waiting.pk, "wait_status": "WAITING", "decided_at": self.at.isoformat(),
            "message": "冲突", "usage": {"id": 999, "device_id": self.card.pk}}
        self.page.route(self.url, lambda route: route.fulfill(status=409, json=damaged), times=1)
        self.click_claim()
        expect(self.panel.get_by_role("alert")).to_contain_text("领取结果还没确认")
        expect(self.detail.get_by_text("原领取回执：用卡 #", exact=False)).to_have_count(0)
        self.assertEqual(self.database(DeviceUse.objects.count), 0)
        self.detail.get_by_role("button", name="核查原领取结果", exact=True).click()
        expect(self.detail.get_by_role("button", name="确认领取并登记开始", exact=True)).to_be_enabled()
        self.evidence(damaged_rejection=damaged, no_fake_usage=True)

    def test_same_allocation_read_inflight_and_failure_withdraw_claim_action_but_keep_lookup(self):
        held = []
        detail_url = f"**/api/claim-allocations/{self.allocation.pk}/"
        self.page.route(detail_url, lambda route: held.append(route), times=1)
        self.panel.get_by_role("link", name=f"核对领取信息 · 分配 #{self.allocation.pk}", exact=True).click()
        for _ in range(100):
            if held:
                break
            self.page.wait_for_timeout(10)
        self.assertEqual(len(held), 1)
        expect(self.detail.get_by_role("button", name="确认领取并登记开始", exact=True)).to_have_count(0)
        held[0].fulfill(status=503, json={"code": "TEMPORARY_FAILURE", "message": "暂不可读取"})
        expect(self.panel.get_by_role("alert")).to_contain_text("暂不可读取")
        expect(self.detail.get_by_role("button", name="确认领取并登记开始", exact=True)).to_have_count(0)
        expect(self.detail.get_by_text(f"领取分配 #{self.allocation.pk}", exact=True)).to_be_visible()
        self.detail.get_by_role("button", name="核查原领取结果", exact=True).click()
        expect(self.detail.get_by_role("button", name="确认领取并登记开始", exact=True)).to_be_enabled()
        self.evidence(stale_action_withdrawn_during_and_after_failure=True, original_id=self.allocation.pk)

    def test_switching_allocation_failure_cannot_mix_previous_receipt_with_new_detail(self):
        self.click_claim()
        self.assert_success()
        new_card = self.database(Device.objects.create, server_id=self.card.server_id, gpu_identifier="next-own", memory_gb=24)
        new_wait = self.database(DeviceWait.objects.create, device=new_card, user_id=self.accounts[MEMBER],
            registered_at=self.at-timedelta(minutes=1), sequence=2, duration_minutes=30)
        self.database(claims._rematch, new_card.pk)
        new = self.database(ClaimAllocation.objects.get, wait=new_wait)
        self.expected_holds = 2
        link = self.panel.get_by_role("link", name=f"核对领取信息 · 分配 #{new.pk}", exact=True)
        expect(link).to_be_visible()
        self.page.route(f"**/api/claim-allocations/{new.pk}/", lambda route: route.fulfill(status=503,
            json={"code": "TEMPORARY_FAILURE", "message": "新分配暂不可读取"}), times=1)
        link.click()
        expect(self.panel.get_by_role("alert")).to_contain_text("新分配暂不可读取")
        expect(self.detail.get_by_text(f"领取分配 #{new.pk}", exact=True)).to_be_visible()
        expect(self.detail.get_by_text("原领取回执：用卡 #", exact=False)).to_have_count(0)
        expect(self.detail.get_by_role("button", name="确认领取并登记开始", exact=True)).to_have_count(0)
        self.detail.get_by_role("button", name="核查原领取结果", exact=True).click()
        expect(self.detail.get_by_text("next-own", exact=False)).to_be_visible()
        self.evidence(previous_id=self.allocation.pk, next_id=new.pk, mixed_receipt=False)

    def test_real_business_rejection_refreshes_old_hold_and_navigates_next_original_order_candidate(self):
        original = (self.waiting.registered_at, self.waiting.sequence, self.waiting.duration_minutes)
        source = self.database(Reservation.objects.create, device=self.missing, user_id=self.accounts[MEMBER],
            start_at=self.at+timedelta(minutes=10), end_at=self.at+timedelta(hours=1))
        following = self.database(DeviceWait.objects.create, device=self.card, user_id=self.accounts[DUAL],
            registered_at=self.at-timedelta(minutes=1), sequence=2, duration_minutes=30)
        self.expected_reservations = 1
        self.clock.return_value = self.at
        set_filters(self.page, "19", "30")
        submit_search(self.page)
        with self.page.expect_response("**/api/devices/search/**") as requery:
            reply = self.click_claim()
        self.assertEqual(reply.status, 409, reply.text())
        rejected = reply.json()
        self.assertEqual(rejected["outcome"], "CLAIM_CONFLICT")
        self.assertEqual(rejected["conflicts"][0]["source"]["id"], source.pk)
        self.assertEqual(rejected["conflicts"][0]["overlap"], {
            "start_at": source.start_at.isoformat(), "end_at": (self.at+timedelta(minutes=30)).isoformat()})
        expect(self.detail.get_by_role("status")).to_contain_text("存在冲突")
        expect(self.panel.get_by_role("alert")).to_have_count(0)
        expect(self.detail.get_by_text("原领取回执：用卡 #", exact=False)).to_have_count(0)
        expect(self.detail.get_by_role("button", name="按原分配重试领取", exact=True)).to_have_count(0)
        waiting = self.database(DeviceWait.objects.get, pk=self.waiting.pk)
        self.assertEqual(waiting.status, "WAITING")
        self.assertEqual((waiting.registered_at, waiting.sequence, waiting.duration_minutes), original)
        self.assertEqual(self.database(DeviceUse.objects.count), 0)
        self.assertEqual(self.database(ClaimHold.objects.get, pk=self.allocation.hold_id).status, "CLOSED")
        next_allocation = self.database(ClaimAllocation.objects.get, active=True)
        self.assertEqual(next_allocation.wait_id, following.pk)
        self.expected_holds = 2
        search = requery.value.json()
        target = next(item for item in search["matches"] if item["id"] == self.card.pk)
        old_start = self.allocation.visible_at.isoformat()
        self.assertFalse(any(reason["code"] == "HOLD_OVERLAP" and reason["period"]["start_at"] == old_start
            for reason in target["availability"]["reasons"]))
        expect(search_form(self.page).get_by_label("最低总显存（GB）", exact=True)).to_have_value("19")
        self.switch_account(DUAL)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        panel = self.page.get_by_role("region", name="我的等待", exact=True)
        panel.get_by_role("link", name=f"核对领取信息 · 分配 #{next_allocation.pk}", exact=True).click()
        expect(self.page.get_by_role("region", name="本次领取信息", exact=True).get_by_role(
            "button", name="确认领取并登记开始", exact=True)).to_be_enabled()
        self.evidence(rejection=rejected, refreshed_search=search, old_hold_absent=True,
            original_metadata=original, next_allocation_id=next_allocation.pk)

    def test_original_receipt_after_extension_and_release_does_not_claim_current_usage(self):
        original = self.click_claim().json()
        self.assert_success()
        usage_id = original["usage"]["id"]
        self.at += timedelta(minutes=1)
        status, extended = self.database(uses.extend_use, usage_id, account_id=self.accounts[MEMBER], payload={
            "request_id": str(uuid4()), "expected_end_at": original["usage"]["end_at"], "duration_minutes": "10"}, received_at=self.at)
        self.assertEqual(status, 200)
        self.at += timedelta(minutes=1)
        released = self.database(uses.release_use, usage_id, account_id=self.accounts[MEMBER])
        self.page.reload()
        self.panel = self.page.get_by_role("region", name="我的等待", exact=True)
        self.panel.get_by_role("link", name=f"核对领取信息 · 分配 #{self.allocation.pk}", exact=True).click()
        self.detail = self.page.get_by_role("region", name="本次领取信息", exact=True)
        expect(self.detail.get_by_text(f"原领取回执：用卡 #{usage_id}", exact=False)).to_be_visible()
        expect(self.detail.get_by_text("当前状态、续用、预计结束和释放", exact=False)).to_be_visible()
        expect(self.detail.get_by_text("使用中 #", exact=False)).to_have_count(0)
        self.assertEqual(self.database(ClaimAllocation.objects.get, pk=self.allocation.pk).result, original)
        self.evidence(original=original, extended=extended, released=released, current_status_from_usage_panel=True)

    def pending_only(self, *, lose=False):
        def accept_only(allocation_id, *, account_id):
            intake = claims.receive_claim(allocation_id, account_id=account_id)
            return intake if isinstance(intake, tuple) else claims.response(intake)
        if lose:
            saved = {}
            def drop(route):
                saved["result"] = route.fetch().json()
                route.abort("failed")
            self.page.route(self.url, drop, times=1)
            with patch("devices.claims.submit_claim", side_effect=accept_only):
                self.detail.get_by_role("button", name="确认领取并登记开始", exact=True).click()
                expect(self.panel.get_by_role("alert")).to_contain_text("领取结果还没确认")
            return saved["result"]
        with patch("devices.claims.submit_claim", side_effect=accept_only):
            reply = self.click_claim()
        self.assertEqual(reply.status, 202)
        expect(self.detail.get_by_role("status")).to_have_text("领取处理中")
        return reply.json()

    def claim_cache_key(self, account=MEMBER, allocation_id=None):
        return f"gpu:claim-allocation:{self.accounts[account]}:{allocation_id or self.allocation.pk}"

    def cached_claim(self, account=MEMBER, allocation_id=None):
        return self.page.evaluate("key => JSON.parse(localStorage.getItem(key))", self.claim_cache_key(account, allocation_id))

    def original_lookup(self):
        return self.panel.get_by_role("region", name="未确认领取原分配", exact=True).get_by_role(
            "button", name=f"核查原分配 #{self.allocation.pk}", exact=True)

    def test_lost_pending_then_timeout_new_allocation_reload_recovers_original_without_second_use(self):
        pending = self.pending_only(lose=True)
        self.assertIsNotNone(self.cached_claim())
        self.at += timedelta(seconds=30)
        _, original = self.database(claims.close_allocation, self.allocation.pk, reason="CLAIM_PROCESSING_TIMEOUT")
        new = self.database(ClaimAllocation.objects.get, active=True)
        self.assertNotEqual(new.pk, self.allocation.pk)
        self.expected_holds = 2
        self.page.reload()
        self.panel = self.page.get_by_role("region", name="我的等待", exact=True)
        expect(self.panel.get_by_role("link", name=f"核对领取信息 · 分配 #{new.pk}", exact=True)).to_be_visible()
        expect(self.original_lookup()).to_be_enabled()
        self.original_lookup().click()
        self.detail = self.page.get_by_role("region", name="本次领取信息", exact=True)
        expect(self.detail.get_by_role("status")).to_contain_text("领取处理已超时")
        expect(self.detail.get_by_text("原领取回执：用卡 #", exact=False)).to_have_count(0)
        self.assertIsNone(self.cached_claim())
        self.assertEqual(self.database(DeviceUse.objects.count), 0)
        self.assertTrue(self.database(ClaimAllocation.objects.get, pk=new.pk).active)
        self.evidence(lost_pending=pending, original=original, new_allocation_id=new.pk,
            reload_recovered_original=True, duplicate_usages=0)

    def test_unresolved_claim_cache_is_account_scoped_and_damaged_entry_keeps_valid_lookup(self):
        self.pending_only(lose=True)
        original_cache = self.cached_claim()
        damaged_key = self.claim_cache_key(allocation_id=99999)
        self.page.evaluate("key => localStorage.setItem(key, '{broken')", damaged_key)
        self.switch_account(DUAL)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        panel = self.page.get_by_role("region", name="我的等待", exact=True)
        expect(panel.get_by_role("region", name="未确认领取原分配", exact=True)).to_have_count(0)
        self.switch_account(MEMBER)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.page.get_by_text(MEMBER, exact=True)).to_be_visible()
        self.panel = self.page.get_by_role("region", name="我的等待", exact=True)
        expect(self.original_lookup()).to_be_enabled()
        expect(self.panel.get_by_text("部分原领取分配记录已损坏", exact=False)).to_be_visible()
        self.assertEqual(self.cached_claim(), original_cache)
        self.assertEqual(self.page.evaluate("key => localStorage.getItem(key)", damaged_key), "{broken")
        self.assertEqual(self.database(DeviceUse.objects.count), 0)
        self.evidence(account_isolation=True, damaged_key=damaged_key, valid_original_preserved=True)

    def test_corrupted_success_before_visible_keeps_unknown_original_lookup(self):
        saved = {}
        def damage(route):
            payload = route.fetch().json()
            saved["original"] = payload
            damaged = json.loads(json.dumps(payload))
            at = self.allocation.visible_at-timedelta(seconds=1)
            damaged["decided_at"] = damaged["usage"]["start_at"] = at.isoformat()
            damaged["usage"]["end_at"] = (at+timedelta(minutes=30)).isoformat()
            route.fulfill(status=200, json=damaged)
        self.page.route(self.url, damage, times=1)
        self.click_claim()
        self.expected_usages = 1
        expect(self.panel.get_by_role("alert")).to_contain_text("领取结果还没确认")
        expect(self.detail.get_by_text("原领取回执：用卡 #", exact=False)).to_have_count(0)
        self.assertIsNotNone(self.cached_claim())
        self.original_lookup().click()
        self.assert_success()
        self.assertIsNone(self.cached_claim())
        self.evidence(original=saved["original"], impossible_success_clock_rejected=True)

    def test_known_pending_bounds_survive_reload_and_reject_changed_deadline_detail(self):
        pending = self.pending_only()
        cached = self.cached_claim()
        self.assertEqual(cached["allocation"]["received_at"], pending["received_at"])
        self.assertEqual(cached["allocation"]["processing_deadline"], pending["processing_deadline"])
        self.page.reload()
        self.panel = self.page.get_by_role("region", name="我的等待", exact=True)
        detail_url = f"**/api/claim-allocations/{self.allocation.pk}/"
        def damage(route):
            payload = route.fetch().json()
            payload["allocation"]["processing_deadline"] = (self.at+timedelta(seconds=40)).isoformat()
            route.fulfill(status=200, json=payload)
        self.page.route(detail_url, damage, times=1)
        self.original_lookup().click()
        expect(self.panel.get_by_role("alert")).to_contain_text("尚未核对")
        self.detail = self.page.get_by_role("region", name="本次领取信息", exact=True)
        expect(self.detail.get_by_role("button", name="确认领取并登记开始", exact=True)).to_have_count(0)
        self.assertEqual(self.cached_claim()["allocation"]["processing_deadline"], pending["processing_deadline"])
        self.assertEqual(self.cached_claim()["allocation"]["received_at"], pending["received_at"])
        self.original_lookup().click()
        expect(self.detail.get_by_role("status")).to_have_text("领取处理中")
        self.database(claims.settle_claim, self.allocation.pk)
        self.assert_success()
        self.assertIsNone(self.cached_claim())
        self.evidence(pending=pending, cache_before_reload=cached, changed_deadline_rejected=True)

    def test_corrupted_success_outside_known_receive_bounds_remains_unconfirmed(self):
        pending = self.pending_only()
        self.database(claims.settle_claim, self.allocation.pk)
        self.expected_usages = 1
        self.page.reload()
        self.panel = self.page.get_by_role("region", name="我的等待", exact=True)
        detail_url = f"**/api/claim-allocations/{self.allocation.pk}/"
        observed = []
        for bad_at in (self.at-timedelta(seconds=1), self.at+timedelta(seconds=30)):
            def damage(route, _request=None, at=bad_at):
                payload = route.fetch().json()
                receipt = payload["result"]
                receipt["decided_at"] = receipt["usage"]["start_at"] = at.isoformat()
                receipt["usage"]["end_at"] = (at+timedelta(minutes=30)).isoformat()
                payload["allocation"]["result"] = receipt
                observed.append(receipt)
                route.fulfill(status=200, json=payload)
            self.page.route(detail_url, damage, times=1)
            with self.page.expect_response(detail_url):
                self.original_lookup().click()
            expect(self.panel.get_by_role("alert")).to_contain_text("尚未核对")
            self.detail = self.page.get_by_role("region", name="本次领取信息", exact=True)
            expect(self.detail.get_by_text("原领取回执：用卡 #", exact=False)).to_have_count(0)
            expect(self.original_lookup()).to_be_enabled()
            self.assertEqual(self.cached_claim()["allocation"]["processing_deadline"], pending["processing_deadline"])
        self.assertEqual(len(observed), 2)
        self.original_lookup().click()
        self.assert_success()
        self.assertIsNone(self.cached_claim())
        self.evidence(pending=pending, impossible_successes=observed, immutable_bounds_preserved=True)


if __name__ == "__main__":
    run_browser_tests(BrowserClaimTests)
