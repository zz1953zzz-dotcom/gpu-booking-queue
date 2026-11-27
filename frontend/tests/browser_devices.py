"""经 Vite 开发代理复跑故事 1.2 的登记、重复反馈、补填和权限。"""

import re
import warnings
from argparse import ArgumentParser
from getpass import GetPassWarning, getpass
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from browser_login import click_logout, open_account, submit_login, wait_for_account, wait_for_login


REGISTER_PATH = "/api/devices/register/"
UNCONFIRMED_MESSAGE = "结果还没确认，请先查看设备记录"


def fill_registration(page, server, gpu, model, memory):
    form = page.get_by_role("form", name="登记设备", exact=True)
    form.get_by_label("所属服务器", exact=True).fill(server)
    form.get_by_label("GPU 标识", exact=True).fill(gpu)
    form.get_by_label("型号", exact=True).fill(model)
    form.get_by_label(re.compile("总显存")).fill(memory)
    return form.get_by_role("button", name="登记设备", exact=True)


def expect_registration_draft(page, server, gpu, model, memory):
    form = page.get_by_role("form", name="登记设备", exact=True)
    expect(form.get_by_label("所属服务器", exact=True)).to_have_value(server)
    expect(form.get_by_label("GPU 标识", exact=True)).to_have_value(gpu)
    expect(form.get_by_label("型号", exact=True)).to_have_value(model)
    expect(form.get_by_label(re.compile("总显存"))).to_have_value(memory)


def get_device(context, base_url, device_id):
    response = context.request.get(f"{base_url}/api/devices/")
    assert response.status == 200
    return next(item for item in response.json()["devices"] if item["id"] == device_id)


def check_member_cannot_write(browser, base_url, password, device_id):
    with browser.new_context() as context:
        member = context.new_page()
        open_account(member, base_url, "story11-member", password)
        expect(member.get_by_role("region", name="设备管理", exact=True)).to_have_count(0)
        csrf = context.request.get(f"{base_url}/api/auth/csrf/")
        assert csrf.status == 200
        headers = {"X-CSRFToken": csrf.json()["csrf_token"]}
        rejected = (
            context.request.post(base_url + REGISTER_PATH, data={"server": "member-server", "gpu_identifier": "GPU-M"}, headers=headers),
            context.request.patch(f"{base_url}/api/devices/{device_id}/missing/", data={"memory_gb": 48}, headers=headers),
        )
        for denied in rejected:
            assert denied.status == 403 and denied.json()["code"] == "FORBIDDEN"


def check_device_registration(browser, base_url, admin_password, member_password):
    suffix = uuid4().hex[:10]
    server = f"server-{suffix}"
    gpu = f"GPU-{suffix}"
    original_model = "RTX A5000"
    another_model = "RTX 4090"

    with browser.new_context() as admin_context:
        admin = admin_context.new_page()
        open_account(admin, base_url, "story11-admin", admin_password)

        register = fill_registration(admin, server, gpu, original_model, "")
        with admin.expect_response(lambda response: response.url.endswith("/api/devices/register/")) as registered:
            register.click()
        assert registered.value.status == 201
        original = registered.value.json()["device"]
        assert original["server"] == server and original["gpu_identifier"] == gpu
        assert original["model"] == original_model and original["memory_gb"] is None
        device_id = original["id"]
        expect(admin.locator(f"#device-{device_id}")).to_be_visible()
        expect(admin.get_by_text("设备已登记", exact=True)).to_be_visible()
        admin.reload()
        server_input = admin.get_by_role("form", name="登记设备", exact=True).get_by_label("所属服务器", exact=True)
        server_list = server_input.get_attribute("list")
        assert server_list
        expect(admin.locator(f'datalist[id="{server_list}"] option[value="{server}"]')).to_have_count(1)
        print("通过：登记后总显存为空，刷新后已有服务器可选")

        register = fill_registration(admin, server, gpu, another_model, "48")
        with admin.expect_response(lambda response: response.url.endswith("/api/devices/register/")) as duplicated:
            register.click()
        assert duplicated.value.status == 409
        assert duplicated.value.json()["device"] == original
        expect(admin.get_by_role("alert").filter(has_text="该服务器下的 GPU 已登记")).to_be_visible()
        original_link = admin.get_by_role("link", name="查看原记录", exact=True)
        expect(original_link).to_have_attribute("href", f"#device-{device_id}")
        print("通过：重复登记提示已登记，返回原 ID 和原资料")

        check_member_cannot_write(browser, base_url, member_password, device_id)
        assert get_device(admin_context, base_url, device_id) == original
        print("通过：普通组员直接登记或补填被拒，设备资料无改动")

        original_link.click()
        device = admin.locator(f"#device-{device_id}")
        trigger = device.get_by_role("button", name="补填设备资料", exact=True)
        trigger.press("Enter")
        form = admin.get_by_role("form", name="补填设备资料", exact=True)
        expect(form.get_by_label("型号", exact=True)).to_be_focused()
        form.get_by_role("button", name="取消", exact=True).press("Enter")
        expect(trigger).to_be_focused()
        trigger.press("Enter")
        print("通过：键盘打开补填后聚焦型号，取消后返回原按钮")
        form.get_by_label("型号", exact=True).fill(another_model)
        form.get_by_label(re.compile("总显存")).fill("24")
        with admin.expect_response(lambda response: response.url.endswith(f"/api/devices/{device_id}/missing/")) as filled:
            form.get_by_role("button", name="保存", exact=True).click()
        assert filled.value.status == 200
        result = filled.value.json()
        assert result["filled_fields"] == ["memory_gb"]
        assert result["unchanged_fields"] == ["model"]
        expected = {**original, "memory_gb": 24}
        assert result["device"] == expected
        assert get_device(admin_context, base_url, device_id) == expected
        expect(device.get_by_text(re.compile("型号没改"))).to_be_visible()
        expect(device.get_by_text(original_model, exact=True)).to_be_visible()
        expect(device.get_by_text("24", exact=True)).to_be_visible()
        expect(device.get_by_role("button", name="补填设备资料", exact=True)).to_have_count(0)
        print("通过：一次补填只保存 24 GB，页面提示原型号保留")


def register_fixture(page, server, gpu):
    submit = fill_registration(page, server, gpu, "A40", "")
    with page.expect_response(lambda response: response.url.endswith(REGISTER_PATH)) as outcome:
        submit.click()
    assert outcome.value.status == 201
    return outcome.value.json()["device"]


def edit_memory(page, device_id, value):
    card = page.locator(f"#device-{device_id}")
    card.get_by_role("button", name="补填设备资料", exact=True).click()
    form = card.get_by_role("form", name="补填设备资料", exact=True)
    form.get_by_label(re.compile("总显存")).fill(value)
    return form.get_by_role("button", name="保存", exact=True)


def check_replaced_session(browser, base_url, admin_password, dual_password, *, filling):
    server = f"session-{uuid4().hex[:10]}"
    with browser.new_context() as context:
        page = context.new_page()
        open_account(page, base_url, "story11-admin", admin_password)
        if filling:
            original = register_fixture(page, server, "GPU-FILL")
            submit = edit_memory(page, original["id"], "24")
            path = f"/api/devices/{original['id']}/missing/"
        else:
            submit = fill_registration(page, server, "GPU-LATE", "A40", "24")
            path = REGISTER_PATH

        held = []

        def hold_csrf(route):
            held.append(route)
            page.evaluate("window.deviceCsrfHeld = true")

        page.route("**/api/auth/csrf/", hold_csrf, times=1)
        submit.click()
        page.wait_for_function("window.deviceCsrfHeld === true")
        click_logout(page)
        wait_for_login(page)
        submit_login(page, "story11-dual", dual_password)
        wait_for_account(page, "story11-dual")
        with page.expect_response(lambda response: response.url.endswith(path)) as late:
            held[0].continue_()
        assert late.value.status == 409 and late.value.json()["code"] == "SESSION_CHANGED"
        response = context.request.get(base_url + "/api/devices/")
        assert response.status == 200
        cards = [device for device in response.json()["devices"] if device["server"] == server]
        assert cards == ([original] if filling else [])
        print(f"通过：换账号后旧{'补填' if filling else '登记'}返回会话变更，数据库无改动")


def check_unconfirmed_write(browser, base_url, admin_password, *, filling):
    server = f"unconfirmed-{uuid4().hex[:10]}"
    with browser.new_context() as context:
        page = context.new_page()
        open_account(page, base_url, "story11-admin", admin_password)
        if filling:
            other = register_fixture(page, f"{server}-other", "GPU-OTHER")
            original = register_fixture(page, server, "GPU-FILL")
            submit = edit_memory(page, original["id"], "24")
            path = f"/api/devices/{original['id']}/missing/"
            # 保留真实请求，在收到响应头后模拟正文传输中断。
            page.evaluate("""path => {
              const nativeFetch = window.fetch
              window.fetch = async (url, options) => {
                const response = await nativeFetch(url, options)
                if (url !== path) return response
                window.fetch = nativeFetch
                return new Response(new ReadableStream({
                  start(controller) { controller.error(new DOMException('正文中断', 'AbortError')) },
                }), { status: response.status, headers: response.headers })
              }
            }""", path)
        else:
            submit = fill_registration(page, server, "GPU-WRITE", "A40", "24")

            def lose_response(route):
                assert route.fetch().status == 201
                route.abort("failed")

            page.route(f"**{REGISTER_PATH}", lose_response, times=1)

        submit.click()
        notice = page.get_by_text(UNCONFIRMED_MESSAGE, exact=True)
        expect(notice).to_be_visible()
        expect(submit).to_be_disabled()
        if filling:
            form = page.get_by_role("form", name="补填设备资料", exact=True)
            expect(form.get_by_label(re.compile("总显存"))).to_have_value("24")
            other_card = page.locator(f"#device-{other['id']}")
            expect(other_card.get_by_role("button", name="补填设备资料", exact=True)).to_be_disabled()
        records = context.request.get(base_url + "/api/devices/").json()["devices"]
        saved, = [device for device in records if device["server"] == server]
        assert saved["memory_gb"] == 24 and saved["model"] == "A40"
        if filling:
            assert saved["id"] == original["id"]
        card = page.locator(f"#device-{saved['id']}")
        expect(card.get_by_text("24", exact=True)).to_have_count(0)

        check = page.get_by_role("button", name="查看设备记录", exact=True)
        expect(check).to_be_focused()
        page.route("**/api/devices/", lambda route: route.abort("failed"), times=1)
        check.click()
        expect(page.get_by_text("网络连接失败，请重试", exact=True)).to_be_visible()
        expect(notice).to_be_visible()
        expect(submit).to_be_disabled()
        check.click()
        expect(notice).to_have_count(0)
        expect(card.get_by_text("24", exact=True)).to_be_visible()
        expect(page.get_by_role("heading", name="已登记设备", exact=True)).to_be_focused()
        if filling:
            expect(form).to_have_count(0)
        print(f"通过：{'补填响应正文中断' if filling else '登记响应丢失'}后先查看记录，确认落库 24 GB")


def check_unreceived_registration(browser, base_url, admin_password):
    server = f"unreceived-{uuid4().hex[:10]}"
    with browser.new_context() as context:
        page = context.new_page()
        open_account(page, base_url, "story11-admin", admin_password)
        submit = fill_registration(page, server, "GPU-UNRECEIVED", "A40", "24")
        page.route(f"**{REGISTER_PATH}", lambda route: route.fulfill(status=502, json={"message": "gateway"}), times=1)
        submit.click()
        notice = page.get_by_text(UNCONFIRMED_MESSAGE, exact=True)
        expect(notice).to_be_visible()
        expect(submit).to_be_disabled()
        check = page.get_by_role("button", name="查看设备记录", exact=True)
        page.route("**/api/devices/", lambda route: route.fulfill(json={}), times=1)
        check.click()
        expect(page.get_by_text("设备记录读取失败，请重试", exact=True)).to_be_visible()
        expect(notice).to_be_visible()
        expect(submit).to_be_disabled()
        check.click()
        expect(notice).to_have_count(0)
        expect(page.get_by_role("heading", name=f"{server} · GPU-UNRECEIVED", exact=True)).to_have_count(0)
        expect_registration_draft(page, server, "GPU-UNRECEIVED", "A40", "24")
        expect(submit).to_be_enabled()
        with page.expect_response(lambda response: response.url.endswith(REGISTER_PATH)) as confirmed:
            submit.click()
        assert confirmed.value.status == 201 and confirmed.value.json()["device"]["memory_gb"] == 24
        print("通过：登记未送达时保留表单，读取有效记录后可提交")


def check_stale_confirmation(browser, base_url, admin_password, dual_password):
    with browser.new_context() as context:
        page = context.new_page()
        open_account(page, base_url, "story11-admin", admin_password)
        server = f"stale-{uuid4().hex[:10]}"
        submit = fill_registration(page, server, "GPU-SWITCH", "A40", "24")
        page.route(f"**{REGISTER_PATH}", lambda route: route.abort("failed"), times=1)
        submit.click()
        expect(page.get_by_text(UNCONFIRMED_MESSAGE, exact=True)).to_be_visible()

        # Replace the Cookie from outside the old panel, without a visibility refresh.
        csrf = context.request.get(base_url + "/api/auth/csrf/").json()["csrf_token"]
        switched = context.request.post(
            base_url + "/api/auth/login/", data={"username": "story11-dual", "password": dual_password},
            headers={"X-CSRFToken": csrf},
        )
        assert switched.status == 200
        with page.expect_response(lambda response: response.url.endswith("/api/devices/")) as refresh:
            page.get_by_role("button", name="查看设备记录", exact=True).click()
        assert refresh.value.status == 409 and refresh.value.json()["code"] == "SESSION_CHANGED"
        wait_for_account(page, "story11-dual")
        form = page.get_by_role("form", name="登记设备", exact=True)
        expect(form.get_by_label("GPU 标识", exact=True)).to_have_value("")
        print("通过：旧面板查看记录时拒绝新会话，刷新身份并打开空表单")


def check_identity_outage(browser, base_url, admin_password, *, replacement=None):
    server = f"outage-{uuid4().hex[:10]}"
    gpu = "GPU-DRAFT"
    with browser.new_context() as context:
        page = context.new_page()
        open_account(page, base_url, "story11-admin", admin_password)
        fixture = register_fixture(page, f"{server}-known", "GPU-KNOWN")
        old_card = page.locator(f"#device-{fixture['id']}")
        edit_memory(page, fixture["id"], "48")
        submit = fill_registration(page, server, gpu, "A40", "24")
        page.route(f"**{REGISTER_PATH}", lambda route: route.abort("failed"), times=1)
        submit.click()
        notice = page.get_by_text(UNCONFIRMED_MESSAGE, exact=True)
        expect(notice).to_be_visible()

        page.route("**/api/auth/me/", lambda route: route.abort("failed"), times=1)
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(page.get_by_role("heading", name="账号状态", exact=True)).to_be_visible()
        expect(page.get_by_text("story11-admin", exact=True)).to_have_count(0)
        expect(notice).to_be_visible()
        check = page.get_by_role("button", name="查看设备记录", exact=True)
        expect(check).to_be_disabled()
        hidden_submit = page.locator('form[aria-labelledby="register-device-title"] button[type="submit"]')
        expect(hidden_submit).to_have_count(1)
        expect(hidden_submit).to_be_hidden()
        expect(hidden_submit).to_be_disabled()
        expect(old_card).to_be_hidden()
        expect(old_card.locator("form")).to_be_hidden()

        def omit_session_binding(route):
            reply = route.fetch()
            assert reply.status == 200
            route.fulfill(json=reply.json())

        page.route("**/api/auth/me/", omit_session_binding, times=1)
        page.get_by_role("button", name="重试", exact=True).click()
        expect(page.get_by_text("无法确认登录状态，请重试", exact=True)).to_be_visible()
        expect(notice).to_be_visible()
        expect(check).to_be_disabled()
        expect(hidden_submit).to_be_disabled()

        expected_account = "story11-admin" if replacement is None else replacement[0]
        if replacement is not None:
            if expected_account == "story11-admin":
                logout_csrf = context.request.get(base_url + "/api/auth/csrf/").json()["csrf_token"]
                logout_reply = context.request.post(base_url + "/api/auth/logout/", headers={"X-CSRFToken": logout_csrf})
                assert logout_reply.status == 204
            base_csrf = context.request.get(base_url + "/api/auth/csrf/").json()["csrf_token"]
            switched = context.request.post(
                base_url + "/api/auth/login/", data={"username": expected_account, "password": replacement[1]},
                headers={"X-CSRFToken": base_csrf},
            )
            assert switched.status == 200

        page.get_by_role("button", name="重试", exact=True).click()
        wait_for_account(page, expected_account)
        if replacement is None:
            expect(notice).to_be_visible()
            expect(submit).to_be_disabled()
            expect_registration_draft(page, server, gpu, "A40", "24")
            check.click()
            expect(notice).to_have_count(0)
            expect_registration_draft(page, server, gpu, "A40", "24")
            expect(submit).to_be_enabled()
            print("通过：切回时身份查询失败保留草稿，恢复为原会话后需先查看记录")
        else:
            expect(notice).to_have_count(0)
            expect_registration_draft(page, "", "", "", "")
            expect(old_card.get_by_role("form", name="补填设备资料", exact=True)).to_have_count(0)
            devices = context.request.get(base_url + "/api/devices/")
            assert devices.status == 200 and not any(card["server"] == server for card in devices.json()["devices"])
            session = "同账号的新会话" if expected_account == "story11-admin" else "另一个账号"
            print(f"通过：身份查询失败后恢复为{session}，旧草稿已清除且没有写入")


def check_incomplete_device_responses(browser, base_url, admin_password):
    server = f"partial-{uuid4().hex[:10]}"
    with browser.new_context() as context:
        page = context.new_page()
        open_account(page, base_url, "story11-admin", admin_password)
        original = register_fixture(page, server, "GPU-PARTIAL")
        device_id = original["id"]
        save = edit_memory(page, device_id, "24")
        form = page.get_by_role("form", name="补填设备资料", exact=True)
        form.get_by_label("型号", exact=True).fill("RTX 4090")

        def omit_device_fields(route):
            real = route.fetch()
            assert real.status == 200
            route.fulfill(status=200, json={"device": {"id": device_id}})

        page.route(f"**/api/devices/{device_id}/missing/", omit_device_fields, times=1)
        save.click()
        notice = page.get_by_text(UNCONFIRMED_MESSAGE, exact=True)
        expect(notice).to_be_visible()
        expect(save).to_be_disabled()
        expect(form.get_by_label("型号", exact=True)).to_have_value("RTX 4090")
        expect(form.get_by_label(re.compile("总显存"))).to_have_value("24")

        check = page.get_by_role("button", name="查看设备记录", exact=True)
        card = page.locator(f"#device-{device_id}")
        invalid_lists = (
            {"servers": [server], "devices": [{}]},
            {"servers": [server], "devices": [original, original]},
            {"servers": [None], "devices": [original]},
        )
        for invalid in invalid_lists:
            page.route("**/api/devices/", lambda route: route.fulfill(json=invalid), times=1)
            with page.expect_response(lambda response: response.url.endswith("/api/devices/")):
                check.click()
            expect(page.get_by_text("设备记录读取失败，请重试", exact=True)).to_be_visible()
            expect(notice).to_be_visible()
            expect(save).to_be_disabled()
            expect(card.get_by_text("待补填", exact=True)).to_be_visible()
            expect(page.locator("#device-undefined")).to_have_count(0)

        check.click()
        expect(notice).to_have_count(0)
        expect(form).to_have_count(0)
        expect(card.get_by_text("24", exact=True)).to_be_visible()
        expect(card.get_by_text("A40", exact=True)).to_be_visible()
        assert get_device(context, base_url, device_id) == {**original, "memory_gb": 24}
        expect(page.get_by_role("button", name="登记设备", exact=True)).to_be_enabled()
        print("通过：仅含 ID 的补填响应和空设备记录均不能确认，读回完整资料才恢复提交")


def check_unconfirmed_write_after_failed_logout(browser, base_url, admin_password, *, filling):
    server = f"logout-pending-{uuid4().hex[:10]}"
    with browser.new_context() as context:
        page = context.new_page()
        open_account(page, base_url, "story11-admin", admin_password)
        identity = context.request.get(base_url + "/api/auth/me/")
        assert identity.status == 200
        binding = identity.headers["x-device-session"]
        if filling:
            original = register_fixture(page, server, "GPU-LOGOUT")
            submit = edit_memory(page, original["id"], "24")
            path = f"/api/devices/{original['id']}/missing/"
        else:
            submit = fill_registration(page, server, "GPU-LOGOUT", "A40", "24")
            path = REGISTER_PATH

        page.route(f"**{path}", lambda route: route.abort("failed"), times=1)
        submit.click()
        notice = page.get_by_text(UNCONFIRMED_MESSAGE, exact=True)
        expect(notice).to_be_visible()
        page.route("**/api/auth/logout/", lambda route: route.abort("failed"), times=1)
        page.route("**/api/auth/me/", lambda route: route.abort("failed"), times=1)
        click_logout(page)
        expect(page.get_by_text("无法确认是否已退出，请重试查询。", exact=True)).to_be_visible()
        page.get_by_role("button", name="重试", exact=True).click()
        wait_for_account(page, "story11-admin")
        restored = context.request.get(base_url + "/api/auth/me/")
        assert restored.status == 200 and restored.headers["x-device-session"] == binding
        expect(notice).to_be_visible()
        expect(submit).to_be_disabled()
        if filling:
            assert get_device(context, base_url, original["id"]) == original
        else:
            expect_registration_draft(page, server, "GPU-LOGOUT", "A40", "24")

        check = page.get_by_role("button", name="查看设备记录", exact=True)
        with page.expect_response(lambda response: response.url.endswith("/api/devices/") and response.ok):
            check.click()
        expect(notice).to_have_count(0)
        expect(submit).to_be_enabled()
        print(f"通过：退出与补查均失败后，原会话的{'补填' if filling else '登记'}仍须先核对设备记录")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:5173")
    args = parser.parse_args()
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            admin_password = getpass("story11-admin 的验收密码：")
            member_password = getpass("story11-member 的验收密码：")
            dual_password = getpass("story11-dual 的验收密码：")
        except (EOFError, GetPassWarning) as failure:
            raise SystemExit("请在支持隐藏密码输入的终端运行浏览器验收。") from failure
    base_url = args.url.rstrip("/")
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        print(f"Chromium {browser.version}")
        check_device_registration(browser, base_url, admin_password, member_password)
        for filling in (False, True):
            check_replaced_session(browser, base_url, admin_password, dual_password, filling=filling)
            check_unconfirmed_write(browser, base_url, admin_password, filling=filling)
            check_unconfirmed_write_after_failed_logout(browser, base_url, admin_password, filling=filling)
        check_unreceived_registration(browser, base_url, admin_password)
        check_stale_confirmation(browser, base_url, admin_password, dual_password)
        check_identity_outage(browser, base_url, admin_password)
        check_identity_outage(browser, base_url, admin_password, replacement=("story11-dual", dual_password))
        check_identity_outage(browser, base_url, admin_password, replacement=("story11-admin", admin_password))
        check_incomplete_device_responses(browser, base_url, admin_password)
