from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.test import Client, TestCase
from django.utils.timezone import now

from .application import Application
from .reservations import record_intake
from .models import ClaimHold, Device, DeviceUse, Reservation, ScheduledApplication, Server


APPLICATION_URL = "/api/applications/"
SEARCH_URL = "/api/devices/search/"
QUERY_TIME = datetime(2026, 12, 31, 5, tzinfo=UTC)
RECEIVED_TIME = QUERY_TIME + timedelta(minutes=6)
OCCUPANCY_MODELS = (Reservation, DeviceUse, ClaimHold)


class DeviceApplicationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        member = Group.objects.create(name="member")
        admin = Group.objects.create(name="admin")
        users = get_user_model().objects
        cls.member = users.create_user("application-member")
        cls.member.groups.add(member)
        cls.admin = users.create_user("application-admin")
        cls.admin.groups.add(admin)
        cls.dual = users.create_user("application-dual")
        cls.dual.groups.add(member, admin)
        cls.device = Device.objects.create(
            server=Server.objects.create(name="服务器 A"), gpu_identifier="GPU-A", memory_gb=24,
        )
        period = {"start_at": QUERY_TIME, "end_at": QUERY_TIME + timedelta(hours=1)}
        for model in (Reservation, DeviceUse):
            model.objects.create(device=cls.device, user=cls.member, **period)
        ClaimHold.objects.create(
            device=cls.device, user=cls.member, visible_at=QUERY_TIME,
            expires_at=RECEIVED_TIME + timedelta(minutes=1), **period,
        )

    def setUp(self):
        self.client = self.client_for(self.member)

    def client_for(self, user):
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        return client

    def payload(self, **overrides):
        return {"device_id": self.device.pk, "min_memory_gb": "16.5", "duration_minutes": "120",
                "start_mode": "now", "request_id": str(uuid4()), **overrides}

    def post_application(self, payload, *, client=None, account=None, csrf=True):
        client = self.client if client is None else client
        headers = {}
        if account is not None:
            headers["X-Application-Account"] = str(account.pk)
        if csrf:
            token = client.get("/api/auth/csrf/").json()["csrf_token"]
            headers["X-CSRFToken"] = token if csrf is True else csrf
        return client.post(APPLICATION_URL, payload, content_type="application/json", headers=headers)

    def occupancy(self):
        return [list(model.objects.order_by("pk").values()) for model in OCCUPANCY_MODELS]

    def test_immediate_recheck_uses_new_time_and_session_account_without_occupancy_changes(self):
        """AC-2.1-02、03。"""
        payload = self.payload()
        filters = {key: value for key, value in payload.items() if key not in {"device_id", "request_id"}}
        with patch("devices.search.now", return_value=QUERY_TIME):
            query = self.client.get(SEARCH_URL, filters).json()
        self.assertEqual(query["start_at"], QUERY_TIME.isoformat())
        self.assertEqual(query["matches"][0]["id"], self.device.pk)
        before = self.occupancy()

        for user in (self.member, self.dual):
            with self.subTest(user=user.username):
                client = self.client_for(user)
                with (
                    patch("devices.views.now", return_value=RECEIVED_TIME) as clock,
                    patch("devices.reservations.now", return_value=RECEIVED_TIME),
                    patch("devices.reservations.record_intake", wraps=record_intake) as intake,
                ):
                    response = self.post_application(payload, client=client, account=user)
                    self.assertEqual((response.status_code, response.json()["code"]), (409, "USE_REJECTED"))
                clock.assert_called_once_with()
                intake.assert_called_once_with(Application(
                    user.pk, self.device.pk, Decimal("16.5"), 120, "now", RECEIVED_TIME,
                    RECEIVED_TIME, datetime(2026, 12, 31, 7, 6, tzinfo=UTC), UUID(payload["request_id"]),
                ), payload)
        self.assertEqual(self.occupancy(), before)

    @patch("devices.reservations.now", return_value=RECEIVED_TIME)
    @patch("devices.views.now", return_value=RECEIVED_TIME)
    def test_scheduled_recheck_preserves_offset_and_cross_year_end(self, clock, _checked):
        """AC-2.1-01。"""
        start = "2026-12-31T23:30+05:30"
        payload = self.payload(start_mode="scheduled", start_at=start, request_id=str(uuid4()))
        response = self.post_application(payload, account=self.member)
        self.assertEqual((response.status_code, response.json()["code"]), (200, "RESERVATION_CONFIRMED"))
        record = ScheduledApplication.objects.get(request_id=payload["request_id"])
        self.assertEqual(record.original_payload, payload)
        self.assertEqual(record.received_at, RECEIVED_TIME)
        self.assertEqual(record.reservation.start_at, datetime.fromisoformat(start))
        self.assertEqual(record.reservation.end_at, datetime.fromisoformat("2027-01-01T01:30+05:30"))
        clock.assert_called_once_with()

    @patch("devices.reservations.record_intake")
    def test_session_csrf_role_and_account_denials_never_reach_intake(self, intake):
        """AC-2.1-03。"""
        admin = self.client_for(self.admin)
        expired = self.client_for(self.member)
        key = expired.cookies[settings.SESSION_COOKIE_NAME].value
        Session.objects.filter(session_key=key).update(expire_date=now() - timedelta(days=1))
        before = self.occupancy()
        for client, account, csrf, status, code in (
            (self.client, self.member, False, 403, "CSRF_FAILED"),
            (self.client, self.member, "A" * 64, 403, "CSRF_FAILED"),
            (Client(enforce_csrf_checks=True), self.member, True, 401, "AUTH_REQUIRED"),
            (expired, self.member, True, 401, "SESSION_EXPIRED"),
            (admin, self.admin, True, 403, "FORBIDDEN"),
            (self.client, self.dual, True, 409, "SESSION_CHANGED"),
            (self.client, None, True, 409, "SESSION_CHANGED"),
        ):
            with self.subTest(code=code, account=account, csrf=csrf):
                response = self.post_application(self.payload(), client=client, account=account, csrf=csrf)
                self.assertEqual((response.status_code, response.json()["code"]), (status, code))
                if code == "SESSION_EXPIRED":
                    self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        self.assertEqual(self.occupancy(), before)
        intake.assert_not_called()

    @patch("devices.reservations.now", return_value=RECEIVED_TIME)
    @patch("devices.views.now", return_value=RECEIVED_TIME)
    def test_application_limits_are_inclusive_and_use_submission_clock(self, clock, _checked):
        latest = RECEIVED_TIME + timedelta(days=7)
        Reservation.objects.all().delete()
        DeviceUse.objects.all().delete()
        ClaimHold.objects.all().delete()
        for start, duration in ((RECEIVED_TIME, "1"), (latest, "480")):
            payload = self.payload(start_mode="scheduled", start_at=start.isoformat(), duration_minutes=duration,
                                   request_id=str(uuid4()))
            response = self.post_application(payload, account=self.member)
            self.assertEqual((response.status_code, response.json()["code"]), (200, "RESERVATION_CONFIRMED"))
        self.assertEqual(clock.call_count, 2)

        for start in (RECEIVED_TIME - timedelta(microseconds=1), latest + timedelta(microseconds=1)):
            payload = self.payload(start_mode="scheduled", start_at=start.isoformat(), duration_minutes="481",
                                   request_id=str(uuid4()))
            response = self.post_application(payload, account=self.member)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(set(response.json()["field_errors"]), {"start_at", "duration_minutes"})
            self.assertEqual(response.json()["field_errors"]["duration_minutes"], "申请时长超限")
        self.assertEqual(ScheduledApplication.objects.count(), 2)

    @patch("devices.reservations.record_intake")
    def test_json_types_and_start_mode_specific_fields(self, intake):
        invalid = (
            ("device_id", False), ("device_id", "1"), ("device_id", 0),
            ("min_memory_gb", 16.5), ("min_memory_gb", "1e3"), ("min_memory_gb", "0.0"),
            ("duration_minutes", 120), ("duration_minutes", "0"), ("duration_minutes", "9" * 5000),
            ("start_mode", []), ("start_at", None), ("request_id", None), ("request_id", "not-uuid"),
        )
        for field, value in invalid:
            with self.subTest(field=field, value=str(value)[:25]):
                response = self.post_application(self.payload(**{field: value}), account=self.member)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["code"], "INVALID_INPUT")
                self.assertEqual(set(response.json()["field_errors"]), {field})
        for start in (None, "2026-12-31T14:00", "2026-12-31T14:00+08:60"):
            response = self.post_application(
                self.payload(start_mode="scheduled", start_at=start, request_id=str(uuid4())), account=self.member,
            )
            self.assertEqual(response.status_code, 400)
            self.assertEqual(set(response.json()["field_errors"]), {"start_at"})
        response = self.post_application(self.payload(account_id=self.dual.pk), account=self.member)
        self.assertEqual((response.status_code, response.json()["code"]), (400, "INVALID_INPUT"))
        intake.assert_not_called()
