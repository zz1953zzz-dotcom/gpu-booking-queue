import warnings
from datetime import timedelta
from getpass import GetPassWarning
from io import StringIO
from secrets import token_urlsafe
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError
from django.test import Client, TestCase, override_settings
from django.utils import timezone


AUTH_URL = "/api/auth/"
COMMAND_MODULE = "accounts.management.commands.provision_account"


class AuthTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = token_urlsafe(24)
        member, admin = (Group.objects.create(name=name) for name in ("member", "admin"))
        user_model = get_user_model()
        cls.member = user_model.objects.create_user("story11-member", password=cls.password)
        cls.member.groups.add(member)
        cls.admin = user_model.objects.create_user("story11-admin", password=cls.password)
        cls.admin.groups.add(admin)
        cls.dual = user_model.objects.create_user("story11-dual", password=cls.password)
        cls.dual.groups.add(admin, member)
        cls.unassigned = user_model.objects.create_user("story11-unassigned", password=cls.password)

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)

    def csrf_token(self):
        response = self.client.get(AUTH_URL + "csrf/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(settings.CSRF_COOKIE_NAME, self.client.cookies)
        return response.json()["csrf_token"]

    def login(self, username, token, password=None):
        return self.client.post(
            AUTH_URL + "login/",
            {"username": username, "password": self.password if password is None else password},
            content_type="application/json",
            headers={"X-CSRFToken": token},
        )

    def assert_error(self, response, status, code, message):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.json(), {"code": code, "message": message})

    def assert_account(self, user, roles):
        login = self.login(user.get_username(), self.csrf_token())
        self.assertEqual(login.status_code, 200)
        expected = {"id": user.pk, "username": user.get_username(), "roles": roles}
        self.assertEqual(login.json(), expected)
        session_cookie = login.cookies[settings.SESSION_COOKIE_NAME]
        self.assertTrue(session_cookie["httponly"])
        self.assertEqual(session_cookie["samesite"], "Lax")
        self.assertEqual(session_cookie["max-age"], "")
        self.assertEqual(session_cookie["expires"], "")
        self.assertTrue(Session.objects.filter(session_key=session_cookie.value).exists())
        current = self.client.get(AUTH_URL + "me/")
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json(), expected)
        self.assertNotIn(settings.SESSION_COOKIE_NAME, current.cookies)
        self.assertIn("no-store", current.headers["Cache-Control"])

    def test_member_login_and_current_account(self):
        """AC-1.1-01"""
        self.assert_account(self.member, ["member"])

    def test_admin_login_and_current_account(self):
        """AC-1.1-02"""
        self.assert_account(self.admin, ["admin"])

    def test_dual_login_and_current_account(self):
        """AC-1.1-03"""
        self.assert_account(self.dual, ["member", "admin"])

    def test_missing_account_cannot_establish_session(self):
        """AC-1.1-04"""
        login = self.login("story11-missing", self.csrf_token())
        self.assert_error(login, 401, "INVALID_CREDENTIALS", "账号或密码不正确")
        self.assertNotIn(settings.SESSION_COOKIE_NAME, self.client.cookies)
        self.assertFalse(Session.objects.exists())
        current = self.client.get(AUTH_URL + "me/")
        self.assert_error(current, 401, "AUTH_REQUIRED", "请先登录")
        self.assertNotIn(settings.SESSION_COOKIE_NAME, current.cookies)

    def test_invalid_password_and_unassigned_account_cannot_log_in(self):
        token = self.csrf_token()
        wrong_password = self.login(self.member.get_username(), token, password=token_urlsafe(24))
        unassigned = self.login(self.unassigned.get_username(), token)
        for response in (wrong_password, unassigned):
            self.assert_error(response, 401, "INVALID_CREDENTIALS", "账号或密码不正确")
        self.assertFalse(Session.objects.exists())

    @override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=64)
    def test_oversized_json_returns_invalid_input(self):
        login = self.login(self.member.get_username(), self.csrf_token(), password="a" * 256)
        self.assert_error(login, 400, "INVALID_INPUT", "请输入账号和密码")
        self.assertFalse(Session.objects.exists())

    def test_invalid_input(self):
        token = self.csrf_token()
        for body in (
            "{",
            "[]",
            "{}",
            '{"username": 1, "password": ["password"]}',
            '{"username": "  ", "password": "x"}',
            r'{"username": "invalid\u0000name", "password": "x"}',
            r'{"username": "story11-member", "password": "\ud800"}',
        ):
            with self.subTest(body=body):
                response = self.client.post(
                    AUTH_URL + "login/",
                    body,
                    content_type="application/json",
                    headers={"X-CSRFToken": token},
                )
                self.assert_error(response, 400, "INVALID_INPUT", "请输入账号和密码")
        self.assertFalse(Session.objects.exists())

    def test_login_requires_csrf(self):
        self.csrf_token()
        login = self.client.post(
            AUTH_URL + "login/",
            {"username": self.member.get_username(), "password": self.password},
            content_type="application/json",
        )
        self.assert_error(login, 403, "CSRF_FAILED", "请求校验失败，请重试")
        self.assertFalse(Session.objects.exists())

    def test_login_rotates_token_and_logout_deletes_session(self):
        old_token = self.csrf_token()
        login = self.login(self.member.get_username(), old_token)
        self.assertEqual(login.status_code, 200)
        session_key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        denied = self.client.post(AUTH_URL + "logout/", headers={"X-CSRFToken": old_token})
        self.assert_error(denied, 403, "CSRF_FAILED", "请求校验失败，请重试")
        self.assertTrue(Session.objects.filter(session_key=session_key).exists())

        logout = self.client.post(AUTH_URL + "logout/", headers={"X-CSRFToken": self.csrf_token()})
        self.assertEqual(logout.status_code, 204)
        self.assertEqual(logout.content, b"")
        self.assertNotIn(settings.SESSION_COOKIE_NAME, logout.cookies)
        self.assertEqual(self.client.cookies[settings.SESSION_COOKIE_NAME].value, session_key)
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())
        current = self.client.get(AUTH_URL + "me/")
        self.assert_error(current, 401, "SESSION_EXPIRED", "登录已失效，请重新登录")

    def test_stale_logout_response_preserves_new_login_cookie(self):
        self.assertEqual(self.login(self.member.get_username(), self.csrf_token()).status_code, 200)
        cookie_name = settings.SESSION_COOKIE_NAME
        old_session_key = self.client.cookies[cookie_name].value
        token = self.csrf_token()

        stale_client = Client(enforce_csrf_checks=True)
        stale_client.cookies.update(self.client.cookies)
        stale = stale_client.post(AUTH_URL + "logout/", headers={"X-CSRFToken": token})
        self.assertEqual(stale.status_code, 204)
        self.assertFalse(Session.objects.filter(session_key=old_session_key).exists())

        self.assertEqual(self.login(self.admin.get_username(), self.csrf_token()).status_code, 200)
        new_session_key = self.client.cookies[cookie_name].value
        self.assertNotEqual(new_session_key, old_session_key)
        self.client.cookies.update(stale.cookies)
        self.assertEqual(self.client.cookies[cookie_name].value, new_session_key)
        current = self.client.get(AUTH_URL + "me/")
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json()["id"], self.admin.pk)

    def test_csrf_rejected_logout_does_not_change_cookie(self):
        cookie_name = settings.SESSION_COOKIE_NAME
        self.client.cookies[cookie_name] = "invalid"
        denied = self.client.post(AUTH_URL + "logout/")
        self.assert_error(denied, 403, "CSRF_FAILED", "请求校验失败，请重试")
        self.assertNotIn(cookie_name, denied.cookies)

    def test_expired_database_session_requires_new_login(self):
        login = self.login(self.member.get_username(), self.csrf_token())
        self.assertEqual(login.status_code, 200)
        session_key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        Session.objects.filter(session_key=session_key).update(expire_date=timezone.now() - timedelta(seconds=1))

        current = self.client.get(AUTH_URL + "me/")
        self.assert_error(current, 401, "SESSION_EXPIRED", "登录已失效，请重新登录")
        self.assertNotIn(settings.SESSION_COOKIE_NAME, current.cookies)
        self.assertIn("Cookie", current.headers["Vary"])
        self.assertIn("no-store", current.headers["Cache-Control"])

    def test_stale_current_account_response_preserves_new_login_cookie(self):
        self.assertEqual(self.login(self.member.get_username(), self.csrf_token()).status_code, 200)
        cookie_name = settings.SESSION_COOKIE_NAME
        old_session_key = self.client.cookies[cookie_name].value
        Session.objects.filter(session_key=old_session_key).update(
            expire_date=timezone.now() - timedelta(seconds=1)
        )

        self.assertEqual(self.login(self.admin.get_username(), self.csrf_token()).status_code, 200)
        new_session_key = self.client.cookies[cookie_name].value
        self.assertNotEqual(new_session_key, old_session_key)

        stale_client = Client()
        stale_client.cookies[cookie_name] = old_session_key
        stale = stale_client.get(AUTH_URL + "me/")
        self.assert_error(stale, 401, "SESSION_EXPIRED", "登录已失效，请重新登录")
        self.client.cookies.update(stale.cookies)
        self.assertEqual(self.client.cookies[cookie_name].value, new_session_key)
        current = self.client.get(AUTH_URL + "me/")
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json()["id"], self.admin.pk)

    @override_settings(SESSION_SAVE_EVERY_REQUEST=True)
    def test_current_account_never_refreshes_session_cookie(self):
        self.assertEqual(self.login(self.member.get_username(), self.csrf_token()).status_code, 200)
        current = self.client.get(AUTH_URL + "me/")
        self.assertEqual(current.status_code, 200)
        self.assertNotIn(settings.SESSION_COOKIE_NAME, current.cookies)
        self.assertIn("Cookie", current.headers["Vary"])

    def test_inactive_account_session_cannot_be_reused_after_reactivation(self):
        self.assertEqual(self.login(self.member.get_username(), self.csrf_token()).status_code, 200)
        session_key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        get_user_model().objects.filter(pk=self.member.pk).update(is_active=False)

        current = self.client.get(AUTH_URL + "me/")
        self.assert_error(current, 401, "SESSION_EXPIRED", "登录已失效，请重新登录")
        self.assertNotIn(settings.SESSION_COOKIE_NAME, current.cookies)
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())

        get_user_model().objects.filter(pk=self.member.pk).update(is_active=True)
        current = self.client.get(AUTH_URL + "me/")
        self.assert_error(current, 401, "SESSION_EXPIRED", "登录已失效，请重新登录")

    def test_logout_rejects_get_and_checks_csrf_before_unsafe_methods(self):
        self.assertEqual(self.login(self.member.get_username(), self.csrf_token()).status_code, 200)
        session_key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        url = AUTH_URL + "logout/"

        get = self.client.get(url)
        self.assert_error(get, 405, "METHOD_NOT_ALLOWED", "请求方法不受支持")
        self.assertEqual(get.headers["Allow"], "POST")

        denied = self.client.delete(url)
        self.assert_error(denied, 403, "CSRF_FAILED", "请求校验失败，请重试")
        delete = self.client.delete(url, headers={"X-CSRFToken": self.csrf_token()})
        self.assert_error(delete, 405, "METHOD_NOT_ALLOWED", "请求方法不受支持")
        self.assertTrue(Session.objects.filter(session_key=session_key).exists())
        self.assertEqual(self.client.get(AUTH_URL + "me/").status_code, 200)

    def test_current_account_reads_roles_from_django_groups(self):
        self.assertEqual(self.login(self.dual.get_username(), self.csrf_token()).status_code, 200)
        session_key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        self.dual.groups.remove(Group.objects.get(name="admin"))
        current = self.client.get(AUTH_URL + "me/")
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json()["roles"], ["member"])

        self.dual.groups.clear()
        current = self.client.get(AUTH_URL + "me/")
        self.assert_error(current, 401, "SESSION_EXPIRED", "登录已失效，请重新登录")
        self.assertNotIn(settings.SESSION_COOKIE_NAME, current.cookies)
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())


class ProvisionAccountTests(TestCase):
    def test_provisions_hashed_password_and_roles(self):
        password_prefix = token_urlsafe(24)
        password = password_prefix + "\U0001f331"
        console_password = password_prefix + "\ud83c\udf31"
        with patch(COMMAND_MODULE + ".getpass", side_effect=[console_password, password]):
            call_command(
                "provision_account", "story11-dual", "--role", "admin", "--role", "member", stdout=StringIO()
            )
        user = get_user_model().objects.get(username="story11-dual")
        self.assertTrue(user.check_password(password))
        self.assertNotEqual(user.password, password)
        self.assertSetEqual(set(user.groups.values_list("name", flat=True)), {"member", "admin"})

        client = Client(enforce_csrf_checks=True)
        token = client.get(AUTH_URL + "csrf/").json()["csrf_token"]
        response = client.post(
            AUTH_URL + "login/",
            {"username": user.get_username(), "password": password},
            content_type="application/json",
            headers={"X-CSRFToken": token},
        )
        self.assertEqual(response.status_code, 200)

        with patch(COMMAND_MODULE + ".getpass") as prompt:
            with self.assertRaisesMessage(CommandError, "账号已存在"):
                call_command("provision_account", "story11-dual", "--role", "member")
        prompt.assert_not_called()
        user.refresh_from_db()
        self.assertTrue(user.check_password(password))
        self.assertSetEqual(set(user.groups.values_list("name", flat=True)), {"member", "admin"})

    def test_mismatched_passwords_do_not_create_account(self):
        with patch(COMMAND_MODULE + ".getpass", side_effect=[token_urlsafe(24), token_urlsafe(24)]):
            with self.assertRaisesMessage(CommandError, "两次输入的密码不一致"):
                call_command("provision_account", "story11-member", "--role", "member")
        self.assertFalse(get_user_model().objects.exists())

    def test_invalid_unicode_password_does_not_create_account(self):
        password = token_urlsafe(24) + "\ud83c"
        with patch(COMMAND_MODULE + ".getpass", side_effect=[password, password]):
            with self.assertRaisesMessage(CommandError, "密码包含无效的 Unicode 字符"):
                call_command("provision_account", "story11-member", "--role", "member")
        self.assertFalse(get_user_model().objects.exists())

    def test_hidden_input_fallback_does_not_read_password(self):
        def fallback(_prompt):
            warnings.warn("echoed input", GetPassWarning)
            self.fail("应在控制台读取明文密码之前停止")

        with patch(COMMAND_MODULE + ".getpass", side_effect=fallback):
            with self.assertRaisesMessage(CommandError, "请在支持隐藏密码输入的终端运行此命令"):
                call_command("provision_account", "story11-member", "--role", "member")
        self.assertFalse(get_user_model().objects.exists())

    def test_role_assignment_failure_rolls_back_user_and_groups(self):
        password = token_urlsafe(24)
        manager = get_user_model().groups.related_manager_cls
        with (
            patch(COMMAND_MODULE + ".getpass", side_effect=[password, password]),
            patch.object(manager, "set", side_effect=IntegrityError("角色分配失败")),
        ):
            with self.assertRaisesMessage(IntegrityError, "角色分配失败"):
                call_command("provision_account", "story11-member", "--role", "member")
        self.assertFalse(get_user_model().objects.exists())
        self.assertFalse(Group.objects.filter(name="member").exists())
