"""4.1 built Vue, Chromium and isolated PostgreSQL; no mocked success fixtures."""
import copy
import json
import os
from datetime import timedelta
from pathlib import Path

from playwright.sync_api import expect
from browser_application import ADMIN, DUAL, MEMBER, BrowserApplicationHarness, QUERY_TIME, run_browser_tests
from django.apps import apps
from devices.models import ClaimHold, DeviceUse, DeviceWait, Reservation


PREVIEW_URL = "**/api/maintenance/preview/"


class BrowserMaintenancePreviewTests(BrowserApplicationHarness):
    port = 43141

    def test_real_approved_coordination_order_is_authoritative_in_preview(self):
        self.login(ADMIN)
        account=self.accounts[ADMIN]
        def coordinate(path,data=None):
            return self.page.evaluate("""async ({path,data,account}) => {
              const headers={'X-Application-Account':String(account)};
              if(data){const csrf=await (await fetch('/api/auth/csrf/')).json();const me=await fetch('/api/auth/me/');const binding=me.headers.get('X-Device-Session');Object.assign(headers,{'X-CSRFToken':csrf.csrf_token,'Content-Type':'application/json'});if(binding)headers['X-Device-Session']=binding}
              const response=await fetch('/api/coordination/'+path+'/',{method:data?'POST':'GET',headers,...(data?{body:JSON.stringify(data)}:{})});return {status:response.status,body:await response.json()}
            }""",{'path':path,'data':data,'account':account})
        from uuid import uuid4
        queue=next(q for q in coordinate('options')['body']['queues'] if q['device_id']==self.card.pk)
        expected=[w['wait_id'] for w in reversed(queue['waits'])]
        facts=self.database(lambda:list(DeviceWait.objects.filter(device=self.card).order_by('pk').values('id','registered_at','sequence','duration_minutes','status')))
        saved=coordinate('plans',{'request_id':str(uuid4()),'kind':'WAIT_ORDER','reason':'approved preview order','device_id':self.card.pk,'queue_token':queue['queue_token'],'wait_ids':expected})
        self.assertEqual(saved['status'],201,saved);plan=saved['body']['plan']['id']
        self.switch_account(MEMBER);account=self.accounts[MEMBER]
        agreed=coordinate(f'confirmations/{plan}/decision',{'request_id':str(uuid4()),'expected_version':1,'expected_decision_revision':0,'decision':'AGREE'})
        self.assertEqual(agreed['status'],200,agreed)
        self.switch_account(ADMIN);account=self.accounts[ADMIN]
        applied=coordinate(f'plans/{plan}/execute',{'request_id':str(uuid4()),'expected_version':1,'expected_coordinator_revision':1});self.assertEqual(applied['status'],200,applied)
        self.page.reload();panel=self.panel();expect(panel.get_by_label('维护 GPU',exact=True)).to_be_enabled()
        panel.get_by_label('维护 GPU',exact=True).select_option(str(self.card.pk));panel.get_by_label('维护开始（北京时间，UTC+08:00）',exact=True).fill('2026-12-31T16:00');panel.get_by_label('维护结束（北京时间，UTC+08:00）',exact=True).fill('2026-12-31T18:00');panel.get_by_label('维护原因',exact=True).fill('after approved reorder')
        response=self.submit();self.assertEqual(response.status,200);expect(self.result()).to_be_visible()
        self.assertEqual([w['id'] for w in response.json()['waiting']],expected)
        rows=self.result().locator('p').filter(has_text='原序号').all_text_contents()
        self.assertEqual([int(text.split('编号 ')[1].split(' ·')[0]) for text in rows],expected)
        self.assertEqual(self.database(lambda:list(DeviceWait.objects.filter(device=self.card).order_by('pk').values('id','registered_at','sequence','duration_minutes','status'))),facts)
        self.responses.append({'coordination_saved':saved,'agreed':agreed,'applied':applied,'source_facts':facts})

    def setUp(self):
        super().setUp()
        self.at = QUERY_TIME+timedelta(hours=3)  # 16:00 Beijing, independent of browser timezone.
        self.clock.return_value = self.at
        self.reservation = self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            start_at=self.at+timedelta(hours=1), end_at=self.at+timedelta(hours=3), version=7)
        self.use = self.database(DeviceUse.objects.create, device=self.card, user_id=self.accounts[DUAL],
            start_at=self.at-timedelta(hours=1), end_at=self.at+timedelta(hours=1))
        self.hold = self.database(ClaimHold.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            start_at=self.at-timedelta(minutes=10), end_at=self.at+timedelta(minutes=30),
            visible_at=self.at-timedelta(minutes=10), expires_at=self.at+timedelta(minutes=1))
        for sequence in (1, 2):
            self.database(DeviceWait.objects.create, device=self.card, user_id=self.accounts[MEMBER],
                registered_at=self.at-timedelta(minutes=3-sequence), sequence=sequence, duration_minutes=90)
        self.database(DeviceWait.objects.create, device=self.risky, user_id=self.accounts[MEMBER])
        self.expected_reservations = self.expected_usages = self.expected_holds = 1
        self.responses = []
        self.addCleanup(self.evidence)

    def evidence(self):
        destination = os.environ.get("STORY41_EVIDENCE_DIR")
        if destination:
            root = Path(destination)
            root.mkdir(parents=True, exist_ok=True)
            (root/f"{self._testMethodName}.json").write_text(json.dumps({"responses": self.responses,
                "chromium": self.page.context.browser.version, "business_snapshot": self.snapshot()},
                ensure_ascii=False, default=str, indent=2), encoding="utf-8")
            self.page.screenshot(path=str(root/f"{self._testMethodName}.png"), full_page=True)

    def snapshot(self):
        return self.database(lambda: {model.__name__: list(model.objects.order_by("pk").values())
            for model in apps.get_app_config("devices").get_models()})

    def panel(self):
        return self.page.get_by_role("region", name="计划维护影响预览", exact=True)

    def result(self):
        return self.panel().get_by_role("region", name="维护预览结果", exact=True)

    def open(self, account=ADMIN):
        self.login(account)
        panel = self.panel()
        expect(panel.get_by_label("维护 GPU", exact=True)).to_be_enabled()
        expect(panel.get_by_label("维护 GPU", exact=True).locator("option")).to_have_count(4)
        panel.get_by_label("维护 GPU", exact=True).select_option(str(self.card.pk))
        panel.get_by_label("维护开始（北京时间，UTC+08:00）", exact=True).fill("2026-12-31T16:00")
        panel.get_by_label("维护结束（北京时间，UTC+08:00）", exact=True).fill("2026-12-31T18:00")
        panel.get_by_label("维护原因", exact=True).fill("更换风扇")
        return panel

    def submit(self):
        with self.page.expect_response(lambda reply: reply.url.endswith("/api/maintenance/preview/")
                                       and reply.request.method == "POST") as received:
            self.panel().get_by_role("button", name="预览维护影响", exact=True).click()
        response = received.value
        self.responses.append({"status": response.status, "request": response.request.post_data_json,
                               "body": response.json()})
        return response

    def test_admin_ten_acceptance_criteria_and_snapshot_unchanged(self):
        panel = self.open()
        state = self.snapshot()
        response = self.submit()
        self.assertEqual(response.status, 200)
        result = self.result()
        expect(result).to_be_visible()
        for heading in ("GPU-A", "重叠预约（1）", "重叠用卡确认时段（1）", "有效领取预留（1）", "本卡等待（2）"):
            expect(result.get_by_role("heading", name=heading, exact=heading != "GPU-A")).to_be_visible()
        expect(result).to_contain_text("2026/12/31 17:00:00 — 2026/12/31 18:00:00")
        expect(result).to_contain_text("2026/12/31 16:00:00 — 2026/12/31 17:00:00")
        expect(result).to_contain_text("2026/12/31 16:00:00 — 2026/12/31 16:30:00")
        expect(result).to_contain_text("更换风扇")
        self.assertEqual(response.request.post_data_json["start_at"], "2026-12-31T16:00+08:00")
        self.assertEqual(state, self.snapshot())
        expect(panel.get_by_role("button", name="保存", exact=False)).to_have_count(0)
        self.assertEqual(self.page.evaluate("Object.entries(localStorage)"), [])

    def test_dual_multiple_adjustments_show_true_before_and_after(self):
        panel = self.open(DUAL)
        second = self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            start_at=self.at+timedelta(minutes=90), end_at=self.at+timedelta(hours=4))
        self.expected_reservations = 2
        for index, record in enumerate((self.reservation, second), start=1):
            panel.get_by_role("button", name="添加拟调整", exact=True).click()
            panel.get_by_label(f"原预约编号 {index}", exact=True).fill(str(record.pk))
            panel.get_by_label(f"拟改开始 {index}（北京时间）", exact=True).fill("2026-12-31T18:00")
            panel.get_by_label(f"拟改结束 {index}（北京时间）", exact=True).fill("2026-12-31T20:00")
            if index == 2:
                panel.get_by_label("拟改 GPU 2", exact=True).select_option(str(self.risky.pk))
        state = self.snapshot()
        self.assertEqual(self.submit().status, 200)
        expect(self.result().get_by_role("heading", name="拟调整前后（2）", exact=True)).to_be_visible()
        expect(self.result()).to_contain_text("版本 7")
        expect(self.result()).to_contain_text("拟改草案：服务器 A · GPU-B")
        expect(self.result().get_by_role("heading", name="重叠预约（2）", exact=True)).to_be_visible()
        self.assertEqual(state, self.snapshot())
        panel.get_by_role("button", name="移除拟调整 1", exact=True).click()
        expect(self.result()).to_have_count(0)

    def test_member_gate_and_real_post_forbidden(self):
        self.login(MEMBER)
        expect(self.panel()).to_have_count(0)
        csrf = self.page.context.request.get(f"{self.live_server_url}/api/auth/csrf/").json()["csrf_token"]
        state = self.snapshot()
        for _ in range(3):
            response = self.page.context.request.post(f"{self.live_server_url}/api/maintenance/preview/",
                headers={"X-CSRFToken": csrf}, data={"device_id": self.card.pk})
            self.assertEqual(response.status, 403)
        self.assertEqual(state, self.snapshot())

    def test_every_draft_field_immediately_hides_result(self):
        panel = self.open()
        self.submit()
        expect(self.result()).to_be_visible()
        panel.get_by_label("维护原因", exact=True).fill("<script>alert('escaped')</script>\n更换风扇")
        expect(self.result()).to_have_count(0)
        self.submit()
        expect(self.result()).to_contain_text("<script>alert('escaped')</script>")
        for label, value in (("维护开始（北京时间，UTC+08:00）", "2026-12-31T16:01"),
                             ("维护结束（北京时间，UTC+08:00）", "2026-12-31T18:01")):
            panel.get_by_label(label, exact=True).fill(value)
            expect(self.result()).to_have_count(0)
            self.submit()
            expect(self.result()).to_be_visible()
        panel.get_by_label("维护 GPU", exact=True).select_option(str(self.risky.pk))
        expect(self.result()).to_have_count(0)

    def test_invalid_schema_exact_intersections_ids_and_before_after_are_rejected(self):
        panel = self.open()
        good = self.submit().json()
        expect(self.result()).to_be_visible()
        malformed = []
        bad = copy.deepcopy(good); bad["server_time"] = "2027-02-30T16:00:00+08:00"; bad["holds"] = []
        malformed.append(bad)
        bad = copy.deepcopy(good); bad["server_time"] = "2026-12-31 16:00:00+08:00"
        malformed.append(bad)
        for key in good:
            bad = copy.deepcopy(good)
            del bad[key]
            malformed.append(bad)
        bad = copy.deepcopy(good); bad["reservations"][0]["overlap"]["end_at"] = good["reservations"][0]["end_at"]
        malformed.append(bad)
        bad = copy.deepcopy(good); bad["uses"] = [None]
        malformed.append(bad)
        bad = copy.deepcopy(good); bad["waiting"][1]["id"] = bad["waiting"][0]["id"]
        malformed.append(bad)
        bad = copy.deepcopy(good); bad["handoff_blockers"] = []
        malformed.append(bad)
        bad = copy.deepcopy(good); bad["uses"] = []
        malformed.append(bad)
        bad = copy.deepcopy(good); bad["holds"][0]["device_id"] = self.risky.pk
        malformed.append(bad)
        bad = copy.deepcopy(good); bad["reservations"][0]["person"]["id"] = -1
        malformed.append(bad)
        bad = copy.deepcopy(good); bad["maintenance"]["reason"] = "wrong echo"
        malformed.append(bad)
        for payload in malformed:
            def corrupt(route):
                route.fulfill(status=200, json=payload)
            self.page.route(PREVIEW_URL, corrupt, times=1)
            self.submit()
            expect(self.result()).to_have_count(0)
            expect(panel.get_by_role("alert")).to_contain_text("预览尚未核对，请重试")
            expect(panel.get_by_label("维护原因", exact=True)).to_have_value("更换风扇")

    def test_network_failure_and_validation_preserve_editable_draft(self):
        panel = self.open()
        self.submit()
        expect(self.result()).to_be_visible()
        self.page.route(PREVIEW_URL, lambda route: route.abort("failed"), times=1)
        panel.get_by_role("button", name="预览维护影响", exact=True).click()
        expect(self.result()).to_have_count(0)
        expect(panel.get_by_role("alert")).to_contain_text("网络连接失败")
        expect(panel.get_by_label("维护原因", exact=True)).to_have_value("更换风扇")
        panel.get_by_label("维护结束（北京时间，UTC+08:00）", exact=True).fill("2026-12-31T15:00")
        self.assertEqual(self.submit().status, 400)
        expect(panel.get_by_role("alert")).to_contain_text("结束时间须晚于开始时间")
        expect(self.result()).to_have_count(0)
        expect(panel.get_by_label("维护结束（北京时间，UTC+08:00）", exact=True)).to_be_editable()

    def test_delayed_old_response_cannot_restore_preview_or_busy(self):
        panel = self.open()
        stored = []
        def hold(route):
            stored.append((route, route.fetch()))
        self.page.route(PREVIEW_URL, hold, times=1)
        panel.get_by_role("button", name="预览维护影响", exact=True).click()
        self.page.wait_for_function("document.querySelector('.maintenance-preview [role=status]')?.textContent.includes('快照')")
        # A control remains editable while a preview is in flight.
        panel.get_by_label("维护原因", exact=True).fill("新草案")
        expect(self.result()).to_have_count(0)
        self.submit()
        expect(self.result()).to_contain_text("新草案")
        self.assertEqual(len(stored), 1)
        old_route, old_response = stored[0]
        old_route.fulfill(response=old_response)
        expect(self.result()).to_contain_text("新草案")
        expect(self.result()).not_to_contain_text("原因：更换风扇")
        expect(panel.get_by_role("button", name="预览维护影响", exact=True)).to_be_enabled()

    def test_identity_pending_unverified_recovery_and_account_switch(self):
        panel = self.open()
        self.submit()
        expect(self.result()).to_be_visible()
        self.page.route("**/api/auth/me/", lambda route: route.abort("failed"), times=1)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(self.result()).to_have_count(0)
        expect(panel.get_by_label("维护 GPU", exact=True)).to_have_count(0)
        self.page.get_by_role("button", name="重试", exact=True).click()
        expect(panel.get_by_label("维护原因", exact=True)).to_have_value("更换风扇")
        self.submit()
        expect(self.result()).to_be_visible()
        self.switch_account(DUAL)
        # A stale device binding is rejected and prompts a fresh identity check.
        self.submit()
        expect(self.result()).to_have_count(0)
        expect(panel.get_by_label("维护原因", exact=True)).to_have_value("")
        expect(panel.get_by_label("维护 GPU", exact=True)).to_have_value("")

    def test_keyboard_path_and_invalid_before_after_preserve_originals(self):
        panel = self.open()
        panel.get_by_role("button", name="添加拟调整", exact=True).focus()
        self.page.keyboard.press("Enter")
        panel.get_by_label("原预约编号 1", exact=True).fill(str(self.reservation.pk))
        panel.get_by_label("拟改开始 1（北京时间）", exact=True).fill("2026-12-31T18:00")
        panel.get_by_label("拟改结束 1（北京时间）", exact=True).fill("2026-12-31T20:00")
        good = self.submit().json()
        expect(self.result()).to_be_visible()

        bad = copy.deepcopy(good)
        bad["adjustments"][0]["before"]["version"] = 100
        self.page.route(PREVIEW_URL, lambda route: route.fulfill(status=200, json=bad), times=1)
        self.submit()
        expect(panel.get_by_role("alert")).to_contain_text("预览尚未核对")
        expect(self.result()).to_have_count(0)
        panel.get_by_role("button", name="移除拟调整 1", exact=True).focus()
        self.page.keyboard.press("Enter")
        expect(panel.get_by_label("原预约编号 1", exact=True)).to_have_count(0)
        panel.get_by_role("button", name="预览维护影响", exact=True).focus()
        self.page.keyboard.press("Enter")
        expect(self.result()).to_be_visible()

    def test_missing_inputs_name_and_focus_controls_without_sending_preview(self):
        panel = self.open()
        panel.get_by_label("维护 GPU", exact=True).select_option("")
        panel.get_by_label("维护原因", exact=True).fill("")
        requests = []
        self.page.on("request", lambda request: requests.append(request.url) if request.url.endswith("/api/maintenance/preview/") else None)
        panel.get_by_role("button", name="预览维护影响", exact=True).click()
        expect(panel.get_by_role("alert")).to_contain_text("维护 GPU：请选择维护 GPU")
        expect(panel.get_by_label("维护 GPU", exact=True)).to_have_attribute("aria-invalid", "true")
        expect(panel.get_by_label("维护 GPU", exact=True)).to_be_focused()
        panel.get_by_label("维护 GPU", exact=True).select_option(str(self.card.pk))
        panel.get_by_label("维护原因", exact=True).fill("更换风扇")
        panel.get_by_role("button", name="添加拟调整", exact=True).click()
        panel.get_by_role("button", name="预览维护影响", exact=True).click()
        expect(panel.get_by_role("alert")).to_contain_text("拟调整 1 · 原预约编号：请填写原预约编号")
        expect(panel.get_by_label("原预约编号 1", exact=True)).to_be_focused()
        self.assertEqual(requests, [])

    def hold_csrf_then_rotate(self, account):
        held = []
        self.page.route("**/api/auth/csrf/", lambda route: held.append((route, route.fetch().json())), times=1)
        self.panel().get_by_role("button", name="预览维护影响", exact=True).click()
        for _ in range(100):
            if held:
                break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held), 1)
        self.switch_account(account)
        return held[0]

    def test_real_csrf_account_change_hides_old_form_before_identity_finishes(self):
        panel = self.open()
        self.submit()
        held_csrf, old_token = self.hold_csrf_then_rotate(MEMBER)
        held_identity = []
        self.page.route("**/api/auth/me/", lambda route: held_identity.append(route), times=1)
        with self.page.expect_response(PREVIEW_URL) as denied:
            held_csrf.fulfill(status=200, json=old_token)
        self.assertEqual((denied.value.status, denied.value.json()["code"]), (403, "CSRF_FAILED"))
        self.responses.append({"real_csrf_denial": denied.value.json()})
        expect(panel.get_by_label("维护 GPU", exact=True)).to_have_count(0)
        expect(self.result()).to_have_count(0)
        for _ in range(100):
            if held_identity:
                break
            self.page.wait_for_timeout(20)
        self.assertEqual(len(held_identity), 1)
        held_identity[0].continue_()
        expect(panel).to_have_count(0)

    def test_verified_same_identity_list_failure_shows_error_and_retry(self):
        panel = self.open()
        self.submit()
        held_csrf, old_token = self.hold_csrf_then_rotate(ADMIN)
        self.page.route("**/api/devices/", lambda route: route.abort("failed"))
        with self.page.expect_response(PREVIEW_URL) as denied:
            held_csrf.fulfill(status=200, json=old_token)
        self.assertEqual((denied.value.status, denied.value.json()["code"]), (403, "CSRF_FAILED"))
        expect(panel.get_by_role("alert")).to_contain_text("网络连接失败")
        expect(panel.get_by_role("button", name="重试读取 GPU", exact=True)).to_be_visible()
        expect(self.result()).to_have_count(0)
        panel.get_by_label("维护原因", exact=True).fill("读取恢复后重新核对")
        expect(panel.get_by_text("当前没有可用的 GPU 列表，请核对设备登记或重新读取。", exact=True)).to_be_visible()
        expect(panel.get_by_text("尚未登记 GPU", exact=False)).to_have_count(0)
        self.page.unroute("**/api/devices/")
        panel.get_by_role("button", name="重试读取 GPU", exact=True).click()
        expect(panel.get_by_role("button", name="预览维护影响", exact=True)).to_be_enabled()
        expect(panel.get_by_label("维护原因", exact=True)).to_have_value("读取恢复后重新核对")
        self.submit()
        expect(self.result()).to_be_visible()

    def test_python_reason_whitespace_and_bom_echo_through_real_post(self):
        panel = self.open()
        state = self.snapshot()
        for reason in ("\u0085\u001c\u001d\u001e\u001f更换风扇\u001f\u001e\u001d\u001c\u0085", "\ufeff", "\ufeff更换风扇\ufeff"):
            panel.get_by_label("维护原因", exact=True).fill(reason)
            response = self.submit()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.json()["maintenance"]["reason"], reason.strip())
            expect(self.result()).to_be_visible()
            self.assertEqual(self.result().get_by_text("原因："+reason.strip(), exact=True).count(), 1)
        self.assertEqual(state, self.snapshot())

    def test_one_microsecond_overlap_is_distinct_in_display(self):
        panel = self.open()
        self.database(Reservation.objects.filter(pk=self.reservation.pk).update,
            start_at=self.at+timedelta(hours=2)-timedelta(microseconds=1))
        self.assertEqual(self.submit().status, 200)
        expect(self.result()).to_contain_text("维护交集：2026/12/31 17:59:59.999999 — 2026/12/31 18:00:00")

    def test_valid_devices_with_reordered_keys_are_accepted(self):
        panel = self.open()
        panel.get_by_role("button", name="添加拟调整", exact=True).click()
        panel.get_by_label("原预约编号 1", exact=True).fill(str(self.reservation.pk))
        panel.get_by_label("拟改开始 1（北京时间）", exact=True).fill("2026-12-31T18:00")
        panel.get_by_label("拟改结束 1（北京时间）", exact=True).fill("2026-12-31T20:00")
        def reordered(route):
            real = route.fetch()
            body = real.json()
            body["adjustments"][0]["before"]["device"] = dict(reversed(list(body["device"].items())))
            body["adjustments"][0]["after"]["device"] = dict(reversed(list(body["device"].items())))
            route.fulfill(response=real, json=body)
        self.page.route(PREVIEW_URL, reordered, times=1)
        self.assertEqual(self.submit().status, 200)
        expect(self.result()).to_be_visible()

    def test_multiple_row_error_names_associates_and_focuses_invalid_control(self):
        panel = self.open()
        second = self.database(Reservation.objects.create, device=self.card, user_id=self.accounts[MEMBER],
            start_at=self.at+timedelta(minutes=90), end_at=self.at+timedelta(hours=4))
        self.expected_reservations = 2
        for index, record in enumerate((self.reservation, second), start=1):
            panel.get_by_role("button", name="添加拟调整", exact=True).click()
            panel.get_by_label(f"原预约编号 {index}", exact=True).fill(str(record.pk))
            panel.get_by_label(f"拟改开始 {index}（北京时间）", exact=True).fill("2026-12-31T18:00")
            panel.get_by_label(f"拟改结束 {index}（北京时间）", exact=True).fill("2026-12-31T20:00" if index == 1 else "2026-12-31T17:00")
        self.assertEqual(self.submit().status, 400)
        expect(panel.get_by_role("alert")).to_contain_text("拟调整 2 · 拟改结束：结束时间须晚于开始时间")
        expect(panel.get_by_role("alert")).not_to_contain_text("adjustments.")
        field = panel.get_by_label("拟改结束 2（北京时间）", exact=True)
        expect(field).to_have_attribute("aria-invalid", "true")
        expect(field).to_have_attribute("aria-describedby", "maintenance-error-adjustments-1-end_at")
        expect(field).to_be_focused()
        expect(panel.locator("#maintenance-error-adjustments-1-end_at")).to_contain_text("拟调整 2 · 拟改结束")

    def test_real_processing_hold_after_expiry_shows_deadline_and_exact_overlap(self):
        panel = self.open()
        self.database(ClaimHold.objects.filter(pk=self.hold.pk).update, status="PROCESSING",
            expires_at=self.at-timedelta(seconds=1), processing_started_at=self.at-timedelta(seconds=2),
            processing_deadline_at=self.at+timedelta(seconds=20))
        response = self.submit()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json()["holds"][0]["id"], self.hold.pk)
        expect(self.result().get_by_role("heading", name="有效领取预留（1）", exact=True)).to_be_visible()
        expect(self.result()).to_contain_text("领取处理中")
        expect(self.result()).to_contain_text("处理截止 2026/12/31 16:00:20")
        expect(self.result()).to_contain_text("维护交集：2026/12/31 16:00:00 — 2026/12/31 16:30:00")


if __name__ == "__main__":
    run_browser_tests(BrowserMaintenancePreviewTests)
