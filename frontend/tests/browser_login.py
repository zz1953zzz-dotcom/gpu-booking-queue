"""通过 Vite 开发代理复跑故事 1.1 的登录与会话回归。"""

from argparse import ArgumentParser
from getpass import GetPassWarning, getpass
import warnings
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


ROLES = {
    "story11-member": "组员",
    "story11-admin": "GPU 管理员",
    "story11-dual": "组员、GPU 管理员",
}
ACCOUNT_URL = "**/api/auth/me/"
LOGOUT_URL = "**/api/auth/logout/"


def submit_login(page, username, password):
    page.get_by_label("账号", exact=True).fill(username)
    page.get_by_label("密码", exact=True).fill(password)
    page.get_by_role("button", name="登录", exact=True).click()


def wait_for_login(page):
    page.get_by_role("heading", name="账号登录", exact=True).wait_for()


def wait_for_account(page, username):
    page.get_by_role("heading", name="当前账号", exact=True).wait_for()
    page.get_by_text(username, exact=True).wait_for()
    page.get_by_text(ROLES[username], exact=True).wait_for()


def open_account(page, base_url, username, password):
    page.goto(base_url)
    submit_login(page, username, password)
    wait_for_account(page, username)


def click_logout(page):
    page.get_by_role("button", name="退出登录", exact=True).click()


def check_logins(browser, base_url, passwords):
    for username, role in ROLES.items():
        with browser.new_context() as context:
            page = context.new_page()
            open_account(page, base_url, username, passwords[username])
            page.reload()
            wait_for_account(page, username)
            click_logout(page)
            wait_for_login(page)
            assert page.request.get(f"{base_url}/api/auth/me/").status == 401
            print(f"通过：{role}登录、刷新与退出")

    with browser.new_context() as context:
        page = context.new_page()
        page.goto(base_url)
        submit_login(page, f"story11-missing-{uuid4().hex}", passwords["story11-member"])
        page.get_by_text("账号或密码不正确", exact=True).wait_for()
        assert page.request.get(f"{base_url}/api/auth/me/").status == 401
        print("通过：未预配账号登录被拒")


def end_session_without_removing_original_cookie(browser, context, base_url):
    # 在测试账号的独立上下文中正常退出，使原页面保留的 Cookie 对应一个失效会话。
    with browser.new_context(storage_state=context.storage_state()) as copy:
        response = copy.request.get(f"{base_url}/api/auth/csrf/")
        assert response.ok
        token = response.json()["csrf_token"]
        logout = copy.request.post(f"{base_url}/api/auth/logout/", headers={"X-CSRFToken": token})
        assert logout.status == 204


def hold_first_account_response(page, base_url):
    held = []

    def hold(route):
        held.append((route, route.fetch()))
        page.evaluate("window.accountResponseHeld = true")

    page.route(ACCOUNT_URL, hold, times=1)
    page.goto(base_url)
    page.wait_for_function("window.accountResponseHeld === true")
    return held[0]


def check_expiry_and_late_response(browser, base_url, passwords):
    with browser.new_context() as context:
        old_tab = context.new_page()
        open_account(old_tab, base_url, "story11-member", passwords["story11-member"])
        end_session_without_removing_original_cookie(browser, context, base_url)

        old_tab.reload()
        wait_for_login(old_tab)
        old_tab.get_by_text("登录已失效，请重新登录", exact=True).wait_for()
        print("通过：会话失效后显示重新登录提示")

    with browser.new_context() as context:
        old_tab = context.new_page()
        open_account(old_tab, base_url, "story11-member", passwords["story11-member"])
        end_session_without_removing_original_cookie(browser, context, base_url)

        stale_tab = context.new_page()
        route, expired_response = hold_first_account_response(stale_tab, base_url)
        assert expired_response.status == 401
        assert expired_response.json()["code"] == "SESSION_EXPIRED"

        fresh_tab = context.new_page()
        open_account(fresh_tab, base_url, "story11-admin", passwords["story11-admin"])
        with stale_tab.expect_response(lambda response: response.url.endswith("/api/auth/me/")):
            route.fulfill(response=expired_response)
        fresh_tab.reload()
        wait_for_account(fresh_tab, "story11-admin")
        print("通过：旧会话失效响应不会清掉其他标签页的新登录")


def fetch_logout_in_isolation(browser, context, request):
    # 拦截并延迟响应时，不让 Playwright 提前把响应头应用到原浏览器。
    with browser.new_context(storage_state=context.storage_state()) as detached:
        response = detached.request.fetch(request)
        return response.status, response.headers


def check_late_logout_response(browser, base_url, passwords):
    with browser.new_context() as context:
        exiting_tab = context.new_page()
        open_account(exiting_tab, base_url, "story11-member", passwords["story11-member"])
        old_cookie = next(cookie["value"] for cookie in context.cookies() if cookie["name"] == "sessionid")
        held = []

        def hold_logout(route):
            status, headers = fetch_logout_in_isolation(browser, context, route.request)
            held.append((route, status, headers))
            exiting_tab.evaluate("window.logoutResponseHeld = true")

        exiting_tab.route(LOGOUT_URL, hold_logout, times=1)
        click_logout(exiting_tab)
        exiting_tab.wait_for_function("window.logoutResponseHeld === true")
        route, status, headers = held[0]
        assert status == 204
        assert any(cookie["name"] == "sessionid" and cookie["value"] == old_cookie for cookie in context.cookies())

        fresh_tab = context.new_page()
        open_account(fresh_tab, base_url, "story11-admin", passwords["story11-admin"])
        with exiting_tab.expect_response(lambda response: response.url.endswith("/api/auth/logout/")):
            route.fulfill(status=status, headers=headers)
        fresh_tab.reload()
        wait_for_account(fresh_tab, "story11-admin")
        print("通过：旧退出响应晚于另一标签页登录，新会话仍可用")


def check_logout_without_response(browser, base_url, password, *, lookup_also_fails=False):
    with browser.new_context() as context:
        page = context.new_page()
        open_account(page, base_url, "story11-member", password)
        logout_results = []

        def lose_response(route):
            status, _ = fetch_logout_in_isolation(browser, context, route.request)
            logout_results.append(status)
            route.abort("failed")

        page.route(LOGOUT_URL, lose_response)
        if lookup_also_fails:
            page.route(ACCOUNT_URL, lambda route: route.abort("failed"), times=1)
        with page.expect_request(lambda request: request.url.endswith("/api/auth/me/")):
            click_logout(page)

        if lookup_also_fails:
            page.get_by_text("无法确认是否已退出，请重试查询。", exact=True).wait_for()
            assert page.get_by_role("heading", name="当前账号", exact=True).count() == 0
            page.get_by_role("button", name="重试", exact=True).click()

        wait_for_login(page)
        assert logout_results == [204]
        assert page.request.get(f"{base_url}/api/auth/me/").status == 401
        if lookup_also_fails:
            print("通过：退出与确认响应都丢失时隐藏旧身份，重试查询后回到登录页")
        else:
            print("通过：退出响应丢失后读取会话并回到登录页")


def check_undelivered_logout_keeps_retry_message(browser, base_url, password):
    with browser.new_context() as context:
        page = context.new_page()
        open_account(page, base_url, "story11-member", password)
        held = []
        observed_reads = []
        logout_requests = []

        def hold_logout(route):
            held.append(route)
            page.evaluate("window.logoutRequestHeld = true")

        def observe_lookup(route):
            response = route.fetch()
            observed_reads.append(response.status)
            route.fulfill(response=response)
            if len(observed_reads) == 2:
                page.evaluate("window.logoutRecoveryReadsComplete = true")

        def observe_write(request):
            if request.url.endswith("/api/auth/logout/"):
                logout_requests.append(request)

        page.on("request", observe_write)
        page.route(LOGOUT_URL, hold_logout, times=1)
        page.route(ACCOUNT_URL, observe_lookup)
        click_logout(page)
        page.wait_for_function("window.logoutRequestHeld === true")
        assert page.evaluate("document.visibilityState") == "visible"
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        held[0].abort("failed")

        page.wait_for_function("window.logoutRecoveryReadsComplete === true")
        expect(page.get_by_role("button", name="退出登录", exact=True)).to_be_enabled()
        wait_for_account(page, "story11-member")
        page.get_by_text("当前仍处于登录状态，请重试退出。", exact=True).wait_for()
        assert observed_reads == [200, 200]
        assert len(logout_requests) == 1

        click_logout(page)
        wait_for_login(page)
        assert len(logout_requests) == 2
        print("通过：退出没送达且切回触发补查时保留重试提示，可以手动退出")


def check_return_while_lookup_is_pending(browser, base_url, password):
    with browser.new_context() as context:
        first_tab = context.new_page()
        open_account(first_tab, base_url, "story11-member", password)

        returning_tab = context.new_page()
        route, old_response = hold_first_account_response(returning_tab, base_url)
        assert old_response.status == 200
        first_tab.bring_to_front()
        click_logout(first_tab)
        wait_for_login(first_tab)

        returning_tab.bring_to_front()
        # 无头浏览器不保证产生原生可见性事件。这里触发应用监听的同一事件。
        assert returning_tab.evaluate("document.visibilityState") == "visible"
        returning_tab.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        with returning_tab.expect_request(lambda request: request.url.endswith("/api/auth/me/")):
            route.fulfill(response=old_response)
        wait_for_login(returning_tab)
        assert returning_tab.get_by_text("story11-member", exact=True).count() == 0
        print("通过：请求进行中切回标签页，旧查询结束后补查身份")


def run_browser_tests(base_url, passwords):
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        print(f"Chromium {browser.version}")
        check_logins(browser, base_url, passwords)
        check_expiry_and_late_response(browser, base_url, passwords)
        check_late_logout_response(browser, base_url, passwords)
        check_logout_without_response(browser, base_url, passwords["story11-member"])
        check_logout_without_response(browser, base_url, passwords["story11-member"], lookup_also_fails=True)
        check_undelivered_logout_keeps_retry_message(browser, base_url, passwords["story11-member"])
        check_return_while_lookup_is_pending(browser, base_url, passwords["story11-member"])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:5173")
    args = parser.parse_args()
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            passwords = {username: getpass(f"{username} 的验收密码：") for username in ROLES}
        except (EOFError, GetPassWarning) as failure:
            raise SystemExit("请在支持隐藏密码输入的终端运行浏览器验收。") from failure
    run_browser_tests(args.url.rstrip("/"), passwords)
