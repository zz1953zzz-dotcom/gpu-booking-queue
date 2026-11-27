from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.test import Client, TestCase
from django.utils.timezone import now

from .models import Device, Server


SEARCH_URL = "/api/devices/search/"
QUERY_TIME = datetime(2026, 12, 31, 2, tzinfo=UTC)
DEFAULT_FILTERS = {"min_memory_gb": "16.5", "start_mode": "now", "duration_minutes": "60"}


class DeviceSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        member = Group.objects.create(name="member")
        admin = Group.objects.create(name="admin")
        users = get_user_model().objects
        cls.member = users.create_user("search-member")
        cls.member.groups.add(member)
        cls.admin = users.create_user("search-admin")
        cls.admin.groups.add(admin)
        cls.dual = users.create_user("search-dual")
        cls.dual.groups.add(member, admin)

    def setUp(self):
        self.client = self.client_for(self.member)

    def client_for(self, account):
        client = Client(enforce_csrf_checks=True)
        client.force_login(account)
        return client

    def query(self, *, client=None, queried_at=QUERY_TIME, **filters):
        with patch("devices.search.now", return_value=queried_at) as clock:
            response = (client or self.client).get(SEARCH_URL, {**DEFAULT_FILTERS, **filters})
        clock.assert_called_once_with()
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        return response

    def make_devices(self, *, include_missing=True):
        server = Server.objects.create(name="服务器 A")
        devices = [
            Device(server=server, gpu_identifier="GPU-A", model="A40", memory_gb=24),
            Device(server=server, gpu_identifier="GPU-B", model="T4", memory_gb=16),
        ]
        if include_missing:
            devices.append(Device(server=server, gpu_identifier="GPU-C", model="RTX A5000"))
        return Device.objects.bulk_create(devices)

    def assert_interval(self, response, start, end, *, queried_at=QUERY_TIME):
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(set(result), {"queried_at", "start_at", "end_at", "matches", "missing_memory", "notices"})
        for field, expected in (("queried_at", queried_at), ("start_at", start), ("end_at", end)):
            actual = datetime.fromisoformat(result[field])
            self.assertIsNotNone(actual.utcoffset())
            self.assertEqual(actual, expected)
        return result

    def test_decimal_minimum_and_missing_memory(self):
        """AC-1.3-01、02"""
        first, _ = self.make_devices(include_missing=False)
        result = self.assert_interval(self.query(), QUERY_TIME, QUERY_TIME + timedelta(hours=1))
        self.assertEqual([item["id"] for item in result["matches"]], [first.pk])
        self.assertEqual(result["missing_memory"], [])
        missing = Device.objects.create(server=first.server, gpu_identifier="GPU-C", model="RTX A5000")
        result = self.query().json()
        self.assertEqual(result["missing_memory"], [{
            "id": missing.pk, "server": "服务器 A", "gpu_identifier": "GPU-C", "model": "RTX A5000", "memory_gb": None,
        }])
        self.assertEqual(result["notices"], [])

    def test_admin_fill_keeps_device_identity_in_member_search(self):
        """AC-1.3-03"""
        first, _, missing = self.make_devices()
        filters = {"min_memory_gb": "24"}
        before = self.query(**filters).json()
        self.assertEqual([item["id"] for item in before["missing_memory"]], [missing.pk])
        admin = self.client_for(self.admin)
        patch_url = f"/api/devices/{missing.pk}/missing/"
        for client, expected_status in ((self.client, 403), (admin, 200)):
            headers = {"X-CSRFToken": client.get("/api/auth/csrf/").json()["csrf_token"]}
            binding = client.get("/api/auth/me/").headers.get("X-Device-Session")
            if binding:
                headers["X-Device-Session"] = binding
            response = client.patch(patch_url, {"memory_gb": 24}, content_type="application/json", headers=headers)
            self.assertEqual(response.status_code, expected_status)
        after = self.query(**filters).json()
        self.assertEqual(after["missing_memory"], [])
        self.assertEqual([item["id"] for item in after["matches"]], [first.pk, missing.pk])
        self.assertEqual(
            {key: value for key, value in after["matches"][1].items() if key != "availability"},
            {**before["missing_memory"][0], "memory_gb": 24},
        )

    def test_scheduled_crosses_year(self):
        """AC-1.3-04"""
        response = self.query(start_mode="scheduled", start_at="2026-12-31T23:30+08:00", duration_minutes="120")
        self.assert_interval(response, datetime(2026, 12, 31, 15, 30, tzinfo=UTC), datetime(2026, 12, 31, 17, 30, tzinfo=UTC))

    def test_past_and_zero_memory_are_field_errors(self):
        """AC-1.3-05、06"""
        response = self.query(start_mode="scheduled", start_at="2026-12-31T09:59:00+08:00")
        self.assertEqual(response.status_code, 400)
        result = response.json()
        self.assertEqual(result["code"], "INVALID_INPUT")
        self.assertEqual(result["field_errors"], {"start_at": "请重新选择开始时间"})
        response = self.query(start_mode="scheduled", start_at="2026-12-31T23:30+08:00", duration_minutes="120", min_memory_gb="0")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()["field_errors"]), {"min_memory_gb"})

    def test_duration_and_advance_are_notices(self):
        """AC-1.3-07、11、12、13"""
        self.make_devices()
        response = self.query(duration_minutes="481")
        result = self.assert_interval(response, QUERY_TIME, QUERY_TIME + timedelta(minutes=481))
        self.assertEqual(len(result["matches"]), 1)
        self.assertEqual(result["notices"], [{"code": "DURATION_LIMIT", "message": "预计使用时长超出申请限制"}])
        for start in (QUERY_TIME + timedelta(days=8), QUERY_TIME + timedelta(days=8, minutes=1)):
            with self.subTest(start=start):
                response = self.query(start_mode="scheduled", start_at=start.isoformat())
                result = self.assert_interval(response, start, start + timedelta(minutes=60))
                self.assertEqual(result["notices"], [{"code": "ADVANCE_WINDOW", "message": "开始时间超出提前预约窗口"}])

    def test_empty_registry(self):
        """AC-1.3-09"""
        result = self.query().json()
        self.assertEqual(result["matches"], [])
        self.assertEqual(result["missing_memory"], [])
        self.assertEqual(result["notices"], [{"code": "NO_DEVICES", "message": "暂无已登记 GPU，请联系管理员"}])

    def test_no_known_match_with_and_without_missing_memory(self):
        """AC-1.3-10"""
        _, _, missing = self.make_devices()
        fixture_expectations = ([missing.pk], [])
        for expected in fixture_expectations:
            if not expected:
                missing.delete()
            result = self.query(min_memory_gb="24.00000000000000000001").json()
            self.assertEqual(result["matches"], [])
            self.assertEqual([item["id"] for item in result["missing_memory"]], expected)
            self.assertEqual(result["notices"], [{
                "code": "NO_MEMORY_MATCH", "message": "未找到总显存满足要求的已登记 GPU，请修改筛选条件",
            }])

    def test_only_missing_records_are_listed_without_false_empty_notice(self):
        _, _, missing = self.make_devices()
        Device.objects.exclude(pk=missing.pk).delete()
        result = self.query().json()
        self.assertEqual([item["id"] for item in result["missing_memory"]], [missing.pk])
        self.assertEqual((result["matches"], result["notices"]), ([], []))

    def test_immediate_start_uses_each_requests_actual_clock(self):
        """AC-1.3-08"""
        for requested_at in (QUERY_TIME, QUERY_TIME + timedelta(minutes=5)):
            with self.subTest(requested_at=requested_at):
                response = self.query(queried_at=requested_at, duration_minutes="120")
                self.assert_interval(response, requested_at, requested_at + timedelta(minutes=120), queried_at=requested_at)

    def test_exact_start_and_application_boundaries(self):
        self.make_devices()
        for start in (QUERY_TIME, QUERY_TIME + timedelta(days=7)):
            with self.subTest(start=start):
                response = self.query(start_mode="scheduled", start_at=start.isoformat(), duration_minutes="480")
                self.assertEqual(self.assert_interval(response, start, start + timedelta(hours=8))["notices"], [])

        start = QUERY_TIME + timedelta(days=7, seconds=1)
        response = self.query(start_mode="scheduled", start_at=start.isoformat(), duration_minutes="481")
        self.assertEqual(self.assert_interval(response, start, start + timedelta(minutes=481))["notices"], [
            {"code": "DURATION_LIMIT", "message": "预计使用时长超出申请限制"},
            {"code": "ADVANCE_WINDOW", "message": "开始时间超出提前预约窗口"},
        ])

    def test_bad_parameters_and_date_overflow(self):
        invalid = {
            "min_memory_gb": ("", "-1", "NaN", "Infinity", "1e3"),
            "duration_minutes": ("", "0", "1.5", "-1", "9" * 100, "9999999999"),
            "start_mode": ("", "later"),
        }
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    response = self.query(**{field: value})
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(set(response.json()["field_errors"]), {field})
        for start in ("", "2026-12-31", "2026-12-31T23:30", "2026-12-31T23:30.5Z", "2026-12-31T23:30+01:99", "9999-12-31T23:30-08:00"):
            with self.subTest(start=start):
                response = self.query(start_mode="scheduled", start_at=start)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(set(response.json()["field_errors"]), {"start_at"})
        response = self.query(start_mode="scheduled", start_at="9999-12-31T23:59Z", duration_minutes="1")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()["field_errors"]), {"duration_minutes"})

    def test_each_role_can_search_without_token_but_only_admins_manage(self):
        for account in (self.member, self.admin, self.dual):
            with self.subTest(account=account.username):
                client = self.client_for(account)
                self.assertEqual(self.query(client=client).status_code, 200)
                self.assertEqual(client.get("/api/devices/").status_code, 403 if account == self.member else 200)

    def test_missing_and_expired_session_and_unsupported_method(self):
        anonymous = Client(enforce_csrf_checks=True).get(SEARCH_URL, DEFAULT_FILTERS)
        self.assertEqual((anonymous.status_code, anonymous.json()["code"]), (401, "AUTH_REQUIRED"))

        token = self.client.get("/api/auth/csrf/").json()["csrf_token"]
        unsupported = self.client.post(SEARCH_URL, headers={"X-CSRFToken": token})
        self.assertEqual((unsupported.status_code, unsupported.json()["code"]), (405, "METHOD_NOT_ALLOWED"))
        self.assertEqual(unsupported.headers["Allow"], "GET")

        key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        Session.objects.filter(session_key=key).update(expire_date=now() - timedelta(days=1))
        expired = self.client.get(SEARCH_URL, DEFAULT_FILTERS)
        self.assertEqual((expired.status_code, expired.json()["code"]), (401, "SESSION_EXPIRED"))
        self.assertNotIn(settings.SESSION_COOKIE_NAME, expired.cookies)

    def test_removing_last_role_expires_the_session(self):
        self.make_devices()
        self.assertTrue(self.query().json()["matches"])
        self.member.groups.clear()

        response = self.client.get(SEARCH_URL, DEFAULT_FILTERS)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"code": "SESSION_EXPIRED", "message": "登录已失效，请重新登录"})
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
