from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from queue import Queue
from threading import Barrier
from time import monotonic, sleep
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.db import IntegrityError, connections, transaction
from django.test import Client, TestCase, TransactionTestCase
from django.utils import timezone

from .models import Device, Server
from .services import fill_missing_fields, register_device


LIST_URL = "/api/devices/"
REGISTER_URL = LIST_URL + "register/"


def missing_url(device_id):
    return f"{LIST_URL}{device_id}/missing/"


class DeviceApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        admin = Group.objects.create(name="admin")
        member = Group.objects.create(name="member")
        cls.admin = user_model.objects.create_user("story12-admin")
        cls.admin.groups.add(admin)
        cls.member = user_model.objects.create_user("story12-member")
        cls.member.groups.add(member)
        cls.dual = user_model.objects.create_user("story12-dual")
        cls.dual.groups.add(member, admin)

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.sign_in(self.admin)

    def sign_in(self, account):
        self.client.force_login(account)
        self.headers = {"X-CSRFToken": self.client.get("/api/auth/csrf/").json()["csrf_token"]}
        binding = self.client.get("/api/auth/me/").headers.get("X-Device-Session")
        if binding:
            self.headers["X-Device-Session"] = binding

    def write(self, path, payload, *, method="POST", content_type="application/json"):
        if method == "PATCH":
            return self.client.patch(path, payload, content_type=content_type, headers=self.headers)
        return self.client.post(path, payload, content_type=content_type, headers=self.headers)

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.json()["code"], code)
        self.assertTrue(response.json()["message"])

    def register(self, **fields):
        return self.write(REGISTER_URL, {"server": "服务器 A", "gpu_identifier": "GPU-C", **fields})

    def test_registration_and_list(self):
        """AC-1.2-01"""
        result = self.register(server=" 服务器 A\t", gpu_identifier=" GPU-C ", model="A40")
        self.assertEqual(result.status_code, 201)
        device = Device.objects.get()
        expected = {
            "id": device.pk,
            "server": "服务器 A",
            "gpu_identifier": "GPU-C",
            "model": "A40",
            "memory_gb": None,
        }
        self.assertEqual(result.json(), {"device": expected})
        self.assertEqual(Device.objects.count(), 1)
        self.assertEqual(Server.objects.get().name, "服务器 A")
        self.assertEqual(self.client.get(LIST_URL).json(), {"servers": ["服务器 A"], "devices": [expected]})

    def test_duplicate_retains_original(self):
        """AC-1.2-02、AC-1.2-06"""
        original_response = self.register(model="A40")
        original = original_response.json()["device"]
        duplicate = self.register(model="RTX 3090", memory_gb=24)
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json(), {
            "code": "DEVICE_ALREADY_REGISTERED",
            "message": "该服务器下的 GPU 已登记",
            "device": original,
        })
        device = Device.objects.get()
        self.assertEqual((device.pk, device.model, device.memory_gb), (original["id"], "A40", None))
        self.assertEqual(Server.objects.count(), 1)

    def test_fill_only_missing_details_on_original_device(self):
        """AC-1.2-03、AC-1.2-04"""
        original = self.register(model="A40").json()["device"]
        url = missing_url(original["id"])
        result = self.write(url, {"model": "RTX 3090", "memory_gb": 24}, method="PATCH")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {
            "device": {**original, "memory_gb": 24},
            "filled_fields": ["memory_gb"],
            "unchanged_fields": ["model"],
            "message": "已补填设备资料。型号没改，保留原值",
        })
        stored = Device.objects.get()
        self.assertEqual((stored.pk, stored.server.name, stored.gpu_identifier, stored.model, stored.memory_gb),
                         (original["id"], "服务器 A", "GPU-C", "A40", 24))

        repeated = self.write(url, {"model": "A40", "memory_gb": 24}, method="PATCH").json()
        self.assertEqual(repeated["filled_fields"], [])
        self.assertEqual(repeated["unchanged_fields"], [])
        conflict = self.write(url, {"memory_gb": 48}, method="PATCH").json()
        self.assertEqual(conflict["filled_fields"], [])
        self.assertEqual(conflict["unchanged_fields"], ["memory_gb"])
        self.assertEqual(conflict["device"]["memory_gb"], 24)

    def test_blank_details_are_skipped_and_both_missing_values_can_be_filled(self):
        original = self.register(model="", memory_gb=None).json()["device"]
        self.assertIsNone(original["model"])
        self.assertIsNone(original["memory_gb"])
        url = missing_url(original["id"])
        for payload in ({}, {"model": "", "memory_gb": None}):
            with self.subTest(payload=payload):
                result = self.write(url, payload, method="PATCH")
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["device"], original)
                self.assertEqual(result.json()["filled_fields"], [])
                self.assertEqual(result.json()["unchanged_fields"], [])

        result = self.write(url, {"model": "A40", "memory_gb": 1}, method="PATCH").json()
        self.assertEqual(result["device"], {**original, "model": "A40", "memory_gb": 1})
        self.assertEqual(result["filled_fields"], ["model", "memory_gb"])
        self.assertEqual(result["unchanged_fields"], [])

    def test_identity_is_independent_and_case_sensitive(self):
        for server, gpu in (("Server A", "GPU-C"), ("Server B", "GPU-C"),
                            ("server a", "GPU-C"), ("Server A", "gpu-c")):
            with self.subTest(server=server, gpu=gpu):
                result = self.register(server=server, gpu_identifier=gpu)
                self.assertEqual(result.status_code, 201)
                self.assertEqual(result.json()["device"]["server"], server)
                self.assertEqual(result.json()["device"]["gpu_identifier"], gpu)
        self.assertEqual(Server.objects.count(), 3)
        self.assertEqual(Device.objects.count(), 4)

    def test_database_rejects_duplicate_device_on_existing_server(self):
        server = Server.objects.create(name="服务器 A")
        original = Device.objects.create(server=server, gpu_identifier="GPU-C", model="A40")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Device.objects.create(server=server, gpu_identifier="GPU-C", model="RTX 3090")
        self.assertEqual(Device.objects.get(), original)

    def test_invalid_identity_or_specs_do_not_create_a_server_or_device(self):
        for field in ("server", "gpu_identifier", "model"):
            lines = (f"x{separator}y" for separator in "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029")
            for value in ("测" * 101, 7, "x\x00y", "\ud800", *lines):
                with self.subTest(field=field, value=value):
                    self.assert_error(self.register(**{field: value}), 400, "INVALID_INPUT")
        for field in ("server", "gpu_identifier"):
            for value in (None, "", " \t "):
                with self.subTest(field=field, value=value):
                    self.assert_error(self.register(**{field: value}), 400, "INVALID_INPUT")
        for value in (True, False, 0, -1, 0.5, 24.0, 2_147_483_648, "24", "", []):
            with self.subTest(memory_gb=value):
                self.assert_error(self.register(memory_gb=value), 400, "INVALID_INPUT")
        self.assertFalse(Server.objects.exists())
        self.assertFalse(Device.objects.exists())

        boundary = self.register(server="甲" * 100, gpu_identifier="乙" * 100, model="丙" * 100,
                                 memory_gb=2_147_483_647)
        self.assertEqual(boundary.status_code, 201)

    def test_invalid_patch_and_unknown_device(self):
        device = self.register().json()["device"]
        url = missing_url(device["id"])
        for payload in ({"model": 24, "memory_gb": 24}, {"model": "A40", "memory_gb": 0},
                        {"model": "RTX\u20283090", "memory_gb": 24}, {"model": "RTX\u20293090"},
                        {"server": "服务器 B", "memory_gb": 24}, {"gpu_identifier": "GPU-D"},
                        {"id": device["id"]}):
            with self.subTest(payload=payload):
                self.assert_error(self.write(url, payload, method="PATCH"), 400, "INVALID_INPUT")
        self.assertEqual(self.client.get(LIST_URL).json()["devices"], [device])
        for device_id in (0, device["id"] + 1, 2 ** 63):
            with self.subTest(device_id=device_id):
                response = self.write(missing_url(device_id), {"model": "A40"}, method="PATCH")
                self.assert_error(response, 404, "DEVICE_NOT_FOUND")

    def test_write_requires_json_objects(self):
        for body in ("{", "[]", "null"):
            with self.subTest(body=body):
                self.assert_error(self.write(REGISTER_URL, body), 400, "INVALID_INPUT")
        self.assert_error(self.write(REGISTER_URL, "{}", content_type="text/plain"), 400, "INVALID_INPUT")
        self.assert_error(self.register(roles=["admin"]), 400, "INVALID_INPUT")
        self.assertFalse(Server.objects.exists())

    def test_member_cannot_read_or_write_device_data(self):
        """AC-1.2-05"""
        original = self.register(model="A40").json()["device"]
        self.sign_in(self.member)
        self.assert_error(self.client.get(LIST_URL), 403, "FORBIDDEN")
        self.assert_error(self.register(server="服务器 B", memory_gb=24), 403, "FORBIDDEN")
        update = self.write(missing_url(original["id"]), {"memory_gb": 24}, method="PATCH")
        self.assert_error(update, 403, "FORBIDDEN")
        device = Device.objects.get()
        self.assertIsNone(device.memory_gb)
        self.assertEqual(Server.objects.count(), 1)

    def test_dual_role_and_server_side_role_changes(self):
        self.sign_in(self.dual)
        response = self.register()
        self.assertEqual(response.status_code, 201)
        device = response.json()["device"]
        result = self.write(missing_url(device["id"]), {"memory_gb": 24}, method="PATCH")
        self.assertEqual(result.status_code, 200)
        self.dual.groups.remove(Group.objects.get(name="admin"))
        self.assert_error(self.client.get(LIST_URL), 403, "FORBIDDEN")

    def test_device_writes_reject_replaced_or_missing_session_binding(self):
        original = self.register(model="A40").json()["device"]
        old_binding = self.headers["X-Device-Session"]
        url = missing_url(original["id"])
        for account in (self.dual, self.admin):
            with self.subTest(account=account.username):
                self.client.logout()
                self.sign_in(account)
                current_binding = self.headers.pop("X-Device-Session")
                self.assertNotEqual(old_binding, current_binding)
                for binding in (None, old_binding):
                    if binding is not None:
                        self.headers["X-Device-Session"] = binding
                    self.assert_error(self.register(server="服务器 B"), 409, "SESSION_CHANGED")
                    self.assert_error(self.write(url, {"memory_gb": 48}, method="PATCH"), 409, "SESSION_CHANGED")
                stale_list = self.client.get(LIST_URL, headers={"X-Device-Session": old_binding})
                self.assert_error(stale_list, 409, "SESSION_CHANGED")
                self.assertEqual(self.client.get(LIST_URL).json()["devices"], [original])
                self.assertEqual(Server.objects.count(), 1)
        self.headers["X-Device-Session"] = current_binding
        self.assertEqual(self.write(url, {"memory_gb": 24}, method="PATCH").status_code, 200)

    def test_login_binding_matches_new_admin_session_after_switch(self):
        old_binding = self.headers["X-Device-Session"]
        password = "story12-test-password"
        self.dual.set_password(password)
        self.dual.save(update_fields=["password"])
        switched = self.write("/api/auth/login/", {"username": self.dual.username, "password": password})
        self.assertEqual(switched.status_code, 200)
        binding = switched.headers["X-Device-Session"]
        self.assertNotEqual(binding, old_binding)
        self.assertEqual(binding, self.client.get("/api/auth/me/").headers["X-Device-Session"])
        self.headers["X-Device-Session"] = binding
        self.headers["X-CSRFToken"] = self.client.get("/api/auth/csrf/").json()["csrf_token"]
        self.assertEqual(self.register().status_code, 201)

    def test_anonymous_and_expired_sessions(self):
        session_key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        Session.objects.filter(session_key=session_key).update(
            expire_date=timezone.now() - timedelta(seconds=1),
        )
        for with_cookie, code in ((True, "SESSION_EXPIRED"), (False, "AUTH_REQUIRED")):
            with self.subTest(code=code):
                if not with_cookie:
                    self.client.cookies.pop(settings.SESSION_COOKIE_NAME)
                self.assert_error(self.client.get(LIST_URL), 401, code)
                self.assert_error(self.register(), 401, code)
                self.assert_error(self.write(missing_url(1), {}, method="PATCH"), 401, code)
        self.assertFalse(Device.objects.exists())

    def test_admin_writes_require_csrf_header(self):
        original = self.register().json()["device"]
        rejected = (
            self.client.post(REGISTER_URL, {"server": "B", "gpu_identifier": "GPU-B"},
                             content_type="application/json"),
            self.client.patch(missing_url(original["id"]), {"memory_gb": 24},
                              content_type="application/json"),
            self.client.post(REGISTER_URL, {
                "server": "B", "gpu_identifier": "GPU-B", "csrfmiddlewaretoken": self.headers["X-CSRFToken"],
            }),
        )
        for response in rejected:
            self.assert_error(response, 403, "CSRF_FAILED")
        self.assertEqual(Server.objects.count(), 1)
        self.assertIsNone(Device.objects.get().memory_gb)

    def test_device_creation_failure_rolls_back_new_server(self):
        with patch.object(Device.objects, "get_or_create", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                register_device(server="服务器 A", gpu_identifier="GPU-C", model=None, memory_gb=None)
        self.assertFalse(Server.objects.exists())


class DeviceConcurrencyTests(TransactionTestCase):
    def run_concurrently(self, operation, values):
        ready = Barrier(len(values), timeout=10)

        def worker(value):
            try:
                with connections["default"].cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pid = cursor.fetchone()[0]
                    cursor.execute("SET statement_timeout = 10000")
                ready.wait()
                return pid, operation(value)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(values)) as executor:
            results = list(executor.map(worker, values))
        self.assertEqual(len({pid for pid, _ in results}), len(values))
        return [result for _, result in results]

    def test_simultaneous_registration_returns_one_original(self):
        def register(model):
            return register_device(server="服务器 A", gpu_identifier="GPU-C", model=model, memory_gb=None)

        results = self.run_concurrently(register, ("A40", "RTX 3090"))
        self.assertEqual(sorted(created for _, created in results), [False, True])
        original = Device.objects.get()
        self.assertEqual(Server.objects.count(), 1)
        for device, _ in results:
            self.assertEqual((device.pk, device.model), (original.pk, original.model))

    def test_simultaneous_fills_keep_first_value(self):
        device, _ = register_device(server="服务器 A", gpu_identifier="GPU-C", model="A40", memory_gb=None)
        waiting_pid = Queue()

        def competing_fill():
            try:
                with connections["default"].cursor() as cursor:
                    cursor.execute("SET statement_timeout = 15000")
                    cursor.execute("SELECT pg_backend_pid()")
                    waiting_pid.put(cursor.fetchone()[0])
                return fill_missing_fields(device.pk, model=None, memory_gb=48)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic(), connections["default"].cursor() as cursor:
                first, filled, retained = fill_missing_fields(device.pk, model=None, memory_gb=24)
                self.assertEqual((first.memory_gb, filled, retained), (24, ["memory_gb"], []))
                competitor = executor.submit(competing_fill)
                pid = waiting_pid.get(timeout=5)
                deadline = monotonic() + 5
                blocked = False
                while not blocked and monotonic() < deadline:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                    blocked = cursor.fetchone()[0]
                    if not blocked:
                        sleep(0.02)
                self.assertTrue(blocked, "Expected the competing fill to wait on the first transaction")
            other, filled, retained = competitor.result(timeout=10)

        device.refresh_from_db()
        self.assertEqual((other.memory_gb, filled, retained), (24, [], ["memory_gb"]))
        self.assertEqual(device.memory_gb, 24)
