"""使用前端构建产物和隔离 PostgreSQL，复跑故事 2.1 的真实浏览器流程。"""

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_urlsafe
from unittest.mock import patch
from uuid import UUID

import django
from playwright.sync_api import expect, sync_playwright

from browser_login import open_account
from browser_search import search_form, set_filters, submit_search


ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "frontend" / "dist"
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, connection, connections
from django.test import LiveServerTestCase, override_settings
from django.test.utils import get_runner
from django.urls import path
from django.views.static import serve

from config.urls import urlpatterns as api_urls
from devices.models import ClaimHold, Device, DeviceIssue, DeviceUse, Reservation, Server


urlpatterns = [path("", serve, {"path": "index.html", "document_root": DIST}), *api_urls]
APPLICATION_URL = "**/api/applications/"
CSRF_URL = "**/api/auth/csrf/"
QUERY_TIME = datetime(2026, 12, 31, 5, tzinfo=UTC)
RECEIVED_TIME = QUERY_TIME + timedelta(minutes=6)
MEMBER = "story11-member"
DUAL = "story11-dual"
ADMIN = "story11-admin"


@override_settings(ROOT_URLCONF=__name__, STATIC_URL="/assets/", STATIC_ROOT=DIST / "assets")
class BrowserApplicationHarness(LiveServerTestCase):
    host = "127.0.0.1"

    def setUp(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            self.assertEqual(cursor.fetchone()[0], settings.DATABASES["default"]["TEST"]["NAME"])
        self.password = token_urlsafe(24)
        member = Group.objects.create(name="member")
        admin = Group.objects.create(name="admin")
        self.accounts = {}
        for username, roles in ((MEMBER, (member,)), (DUAL, (member, admin)), (ADMIN, (admin,))):
            user = get_user_model().objects.create_user(username, password=self.password)
            user.groups.add(*roles)
            self.accounts[username] = user.pk

        server = Server.objects.create(name="服务器 A")
        self.card = Device.objects.create(server=server, gpu_identifier="GPU-A", memory_gb=24)
        self.risky = Device.objects.create(server=server, gpu_identifier="GPU-B", memory_gb=24)
        self.missing = Device.objects.create(server=server, gpu_identifier="GPU-C")
        DeviceIssue.objects.create(device=self.risky, kind=DeviceIssue.Kind.FAULT, start_at=QUERY_TIME)

        self.addCleanup(self.assert_occupancy_empty)
        self.expected_reservations = 0
        self.expected_usages = 0
        self.expected_holds = 0
        self.database_worker = self.enterContext(ThreadPoolExecutor(max_workers=1))
        playwright = self.enterContext(sync_playwright())
        browser = self.enterContext(playwright.chromium.launch())
        browser_context = self.enterContext(browser.new_context(timezone_id="America/Los_Angeles"))
        self.page = browser_context.new_page()
        self.clock = self.enterContext(patch("devices.search.now", return_value=QUERY_TIME))

    def assert_occupancy_empty(self):
        self.assertEqual([model.objects.count() for model in (Reservation, DeviceUse, ClaimHold)],
                         [self.expected_reservations, self.expected_usages, self.expected_holds])

    def database(self, callback, *args, **kwargs):
        def work():
            try:
                return callback(*args, **kwargs)
            finally:
                connections.close_all()

        return self.database_worker.submit(work).result(timeout=5)

    def login(self, account):
        open_account(self.page, self.live_server_url, account, self.password)

    def switch_account(self, account):
        request = self.page.context.request
        csrf = request.get(f"{self.live_server_url}/api/auth/csrf/").json()["csrf_token"]
        response = request.post(f"{self.live_server_url}/api/auth/login/", headers={"X-CSRFToken": csrf},
                                data={"username": account, "password": self.password})
        self.assertEqual(response.status, 200)

    def open_application(self, mode, device=None, *, risk=False):
        device = device or self.card
        card = self.page.locator(f'[data-device-id="{device.pk}"]')
        opener = card.get_by_role("button", name="核对用卡申请" if risk else "发起用卡申请", exact=True)
        opener.click()
        expect(opener).to_have_attribute("aria-expanded", "true")
        expect(card.get_by_role("heading", name=mode)).to_be_focused()
        return card.get_by_role("form", name=mode)

    def submit_application(self, form, *, status=200):
        with self.page.expect_response(CSRF_URL) as csrf, self.page.expect_response(APPLICATION_URL) as outcome:
            form.get_by_role("button", name="提交申请", exact=True).click()
        response = outcome.value
        self.assertEqual(response.status, status, response.text())
        self.assertEqual(response.request.headers["x-csrftoken"], csrf.value.json()["csrf_token"])
        return response

    def assert_values(self, form, memory="16.5", duration="120"):
        expect(form.get_by_label("最低总显存（GB）", exact=True)).to_have_value(memory)
        expect(form.get_by_label("预计使用时长（分钟）", exact=True)).to_have_value(duration)


class BrowserApplicationTests(BrowserApplicationHarness):
    def test_scheduled_prefill_and_submit(self):
        """AC-2.1-01。"""
        self.login(MEMBER)
        set_filters(self.page, "16.5", "120", "2026-12-31T14:00")
        submit_search(self.page)
        form = self.open_application("提前预约")
        self.assert_values(form)
        expect(form.get_by_label("开始时间（北京时间，UTC+08:00）", exact=True)).to_have_value("2026-12-31T14:00")
        form.get_by_role("button", name="关闭申请", exact=True).press("Enter")
        expect(form).to_have_count(0)
        expect(self.page.get_by_role("button", name="发起用卡申请", exact=True)).to_be_focused()
        form = self.open_application("提前预约")

        with (
            patch("devices.views.now", return_value=RECEIVED_TIME),
            patch("devices.reservations.now", return_value=RECEIVED_TIME),
        ):
            response = self.submit_application(form)
        self.expected_reservations = 1
        self.assertEqual(response.request.headers["x-application-account"], str(self.accounts[MEMBER]))
        request_id = response.json()["request_id"]
        self.assertEqual(str(UUID(request_id)), request_id)
        self.assertEqual(response.request.post_data_json, {
            "device_id": self.card.pk, "start_at": "2026-12-31T14:00+08:00", "start_mode": "scheduled",
            "min_memory_gb": "16.5", "duration_minutes": "120", "request_id": request_id,
        })
        expect(form.get_by_role("status")).to_contain_text("预约已确认")

    def test_immediate_submit_and_retry_use_new_server_clock(self):
        """AC-2.1-02 至 07。"""
        self.login(DUAL)
        set_filters(self.page, "16.5", "120")
        first = submit_search(self.page).json()
        self.assertEqual(first["start_at"], QUERY_TIME.isoformat())
        form = self.open_application("立即使用")
        self.assert_values(form)
        expect(form.get_by_label("开始时间", exact=False)).to_have_count(0)

        with (
            patch("devices.views.now", return_value=RECEIVED_TIME),
            patch("devices.reservations.now", return_value=RECEIVED_TIME),
        ):
            response = self.submit_application(form)
        self.expected_usages = 1
        result = response.json()
        self.assertEqual(response.request.headers["x-application-account"], str(self.accounts[DUAL]))
        self.assertEqual(str(UUID(result["request_id"])), result["request_id"])
        self.assertEqual(response.request.post_data_json, {
            "device_id": self.card.pk, "start_mode": "now", "min_memory_gb": "16.5", "duration_minutes": "120",
            "request_id": result["request_id"],
        })
        self.assertEqual(result["usage"]["start_at"], RECEIVED_TIME.isoformat())
        self.assertEqual(result["usage"]["end_at"], (RECEIVED_TIME + timedelta(hours=2)).isoformat())
        expect(form.get_by_role("status")).to_contain_text("已登记开始")
        # 真实 HTTP 请求在后端设备读取时失败，不拦截浏览器响应。
        with patch("devices.search.Device.objects.select_related", side_effect=DatabaseError("验收：读取失败")):
            submit_search(self.page, status=500)
        expect(search_form(self.page).get_by_role("alert")).to_contain_text("失败")
        expect(form).to_have_count(0)
        expect(self.page.locator(".search-panel [data-device-id]")).to_have_count(0)
        self.assert_values(search_form(self.page))
        expect(search_form(self.page).get_by_label("开始方式")).to_have_value("now")

        self.clock.return_value = RECEIVED_TIME
        result = submit_search(self.page, retry=True).json()
        self.assertEqual(result["queried_at"], RECEIVED_TIME.isoformat())
        self.assertEqual(result["start_at"], RECEIVED_TIME.isoformat())
        self.assertEqual(result["end_at"], (RECEIVED_TIME + timedelta(hours=2)).isoformat())
        self.open_application("立即使用", risk=True)
        search_form(self.page).get_by_label("最低总显存（GB）", exact=True).fill("19")
        expect(form).to_have_count(0)
        expect(self.page.locator(".search-panel [data-device-id]")).to_have_count(0)

    def test_risk_missing_memory_and_over_limit_prefill(self):
        self.login(MEMBER)
        set_filters(self.page, "16.5", "481", "2027-01-08T14:00")
        submit_search(self.page)
        missing = self.page.locator(f'[data-device-id="{self.missing.pk}"]')
        expect(missing.get_by_role("heading", name="服务器 A · GPU-C")).to_be_visible()
        expect(missing.get_by_role("button")).to_have_count(0)
        form = self.open_application("提前预约", self.risky, risk=True)
        region = self.page.get_by_role("region", name="提前预约")
        expect(region.get_by_text("设备不可用", exact=True)).to_be_visible()
        expect(region.get_by_text("设备故障，恢复时间待确认", exact=True)).to_be_visible()
        expect(form.get_by_text("申请时长超限，请调整。", exact=True)).to_be_visible()
        expect(form.get_by_text("开始时间超出提前预约窗口，请调整。", exact=True)).to_be_visible()
        self.assert_values(form, duration="481")
        start = form.get_by_label("开始时间（北京时间，UTC+08:00）", exact=True)
        duration = form.get_by_label("预计使用时长（分钟）")
        expect(start).to_have_value("2027-01-08T14:00")

        with (
            patch("devices.views.now", return_value=RECEIVED_TIME),
            patch("devices.reservations.now", return_value=RECEIVED_TIME),
        ):
            rejected = self.submit_application(form, status=400).json()
            self.assertEqual(set(rejected["field_errors"]), {"start_at", "duration_minutes"})
            expect(start).to_have_attribute("aria-invalid", "true")
            self.assert_values(form, duration="481")
            start.fill("2026-12-31T14:00")
            expect(start).not_to_have_attribute("aria-invalid", "true")
            expect(duration).to_have_attribute("aria-invalid", "true")
            expect(region.get_by_text("查卡时的风险提示", exact=True)).to_be_visible()
            duration.fill("120")
            expect(duration).not_to_have_attribute("aria-invalid", "true")
            response = self.submit_application(form, status=409)
            self.assertEqual(response.json()["reason_code"], "FAULT")
        expect(form.get_by_role("alert")).to_contain_text("设备故障")

    def test_admin_has_no_entry_and_switched_account_discards_draft(self):
        self.login(ADMIN)
        set_filters(self.page, "16.5", "120")
        submit_search(self.page)
        expect(self.page.locator(".search-panel").get_by_role("button", name="用卡申请", exact=False)).to_have_count(0)

        self.switch_account(MEMBER)
        self.page.reload()
        expect(self.page.get_by_text(MEMBER, exact=True)).to_be_visible()
        set_filters(self.page, "16.5", "120")
        submit_search(self.page)
        form = self.open_application("立即使用")

        self.switch_account(DUAL)
        rejected = self.submit_application(form, status=409)
        self.assertEqual(rejected.json()["code"], "SESSION_CHANGED")
        self.assertEqual(rejected.request.headers["x-application-account"], str(self.accounts[MEMBER]))
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        expect(form).to_have_count(0)
        expect(self.page.locator(".search-panel [data-device-id]")).to_have_count(0)

    def test_requery_failure_withdraws_application_waiting_for_csrf(self):
        self.login(MEMBER)
        set_filters(self.page, "16.5", "120")
        submit_search(self.page)
        form = self.open_application("立即使用")
        self.page.evaluate("""() => {
          const fetchNative = window.fetch
          window.applicationPosts = 0
          window.fetch = async (url, options) => {
            if (url === '/api/applications/') window.applicationPosts += 1
            const response = await fetchNative(url, options)
            if (url !== '/api/auth/csrf/') return response
            const payload = await response.json()
            await new Promise(resolve => { window.releaseCsrf = resolve })
            return { ok: response.ok, status: response.status, json: async () => payload }
          }
        }""")
        form.get_by_role("button", name="提交申请", exact=True).click()
        self.page.wait_for_function("typeof window.releaseCsrf === 'function'")
        with patch("devices.search.Device.objects.select_related", side_effect=DatabaseError("验收：读取失败")):
            submit_search(self.page, status=500)
        expect(form).to_have_count(0)
        expect(search_form(self.page).get_by_role("alert")).to_contain_text("失败")
        post_count = self.page.evaluate("""async () => {
          window.releaseCsrf()
          await new Promise(resolve => setTimeout(resolve, 0))
          return window.applicationPosts
        }""")
        self.assertEqual(post_count, 0)

    def test_rotated_csrf_after_dispatch_rechecks_account_and_withdraws_form(self):
        self.login(MEMBER)
        set_filters(self.page, "16.5", "120")
        submit_search(self.page)
        form = self.open_application("立即使用")
        self.page.evaluate("""() => {
          const fetchNative = window.fetch
          window.fetch = (url, options) => {
            if (url !== '/api/applications/') return fetchNative(url, options)
            return new Promise(resolve => { window.releaseApplication = resolve })
              .then(() => fetchNative(url, options))
          }
        }""")
        form.get_by_role("button", name="提交申请", exact=True).click()
        self.page.wait_for_function("typeof window.releaseApplication === 'function'")
        expect(search_form(self.page).get_by_role("button", name="查卡")).to_be_disabled()
        expect(form.get_by_role("status")).to_have_text("处理中")
        self.switch_account(DUAL)
        with self.page.expect_response(APPLICATION_URL) as rejected:
            self.page.evaluate("window.releaseApplication()")
        self.assertEqual(rejected.value.status, 403)
        self.assertEqual(rejected.value.json()["code"], "CSRF_FAILED")
        expect(self.page.get_by_text(DUAL, exact=True)).to_be_visible()
        expect(form).to_have_count(0)
        expect(self.page.locator(".search-panel [data-device-id]")).to_have_count(0)

    def test_malformed_csrf_can_retry_and_unexpected_post_status_preserves_unknown_request(self):
        self.login(MEMBER)
        set_filters(self.page, "16.5", "120")
        submit_search(self.page)
        form = self.open_application("立即使用")
        observed_posts = []
        self.page.on("request", lambda request: observed_posts.append(request) if request.url.endswith("/api/applications/") else None)
        for malformed in ({}, {"csrf_token": "not a token"}):
            self.page.route(CSRF_URL, lambda route: route.fulfill(json=malformed), times=1)
            form.get_by_role("button", name="提交申请", exact=True).click()
            expect(form.get_by_role("alert")).to_have_text("申请尚未确认，请重试")
            self.assert_values(form)
            self.assertEqual(observed_posts, [])

        self.page.route(APPLICATION_URL, lambda route: route.fulfill(
            status=201, json={"code": "NOT_CONFIRMED", "message": "申请尚未确认"},
        ), times=1)
        self.submit_application(form, status=201)
        expect(form.get_by_role("alert")).to_have_text("结果还没确认")
        expect(form.get_by_role("status")).to_have_count(0)
        self.assert_values(form)
        expect(form.get_by_role("button", name="提交申请")).to_be_disabled()
        self.assertEqual(len(observed_posts), 1)


def run_browser_tests(test_class):
    if not (DIST / "index.html").is_file():
        raise SystemExit("请先在 frontend 目录执行 npm run build。")
    database = settings.DATABASES["default"]
    test_name = database["TEST"]["NAME"]
    if connection.vendor != "postgresql" or not test_name or test_name == database["NAME"]:
        raise SystemExit("POSTGRES_TEST_DB 须指定与 POSTGRES_DB 不同的独立 PostgreSQL 测试库。")
    if len(test_name.encode("utf-8")) > 63:
        raise SystemExit("POSTGRES_TEST_DB 超过 PostgreSQL 数据库名称长度上限。")
    with connection.cursor() as cursor:
        cursor.execute("SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = %s)", [test_name])
        if cursor.fetchone()[0]:
            raise SystemExit("POSTGRES_TEST_DB 已存在，请指定新的测试库名。")
    connection.close()
    runner = get_runner(settings)(verbosity=2, interactive=True)
    raise SystemExit(bool(runner.run_tests([f"{test_class.__module__}.{test_class.__name__}"])))


if __name__ == "__main__":
    run_browser_tests(BrowserApplicationTests)
