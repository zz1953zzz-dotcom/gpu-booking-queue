from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import IntegrityError, connection, transaction
from django.test import Client, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext

from .availability import build_availability
from .models import ClaimHold, Device, DeviceIssue, DeviceUse, DeviceWait, GroupContact, Reservation, Server
from .test_search import SEARCH_URL


BEIJING = timezone(timedelta(hours=8))


def at(hour, minute=0):
    return datetime(2026, 12, 31, hour, minute, tzinfo=BEIJING)


def timestamp(value):
    return value.astimezone(UTC).isoformat()


def period(start, end):
    return {"start_at": timestamp(start), "end_at": timestamp(end) if end else None}


class DeviceAvailabilityTests(TransactionTestCase):
    def setUp(self):
        users = get_user_model().objects
        self.member = users.create_user("member")
        self.member.groups.add(Group.objects.create(name="member"))
        self.current = users.create_user("current", email="private-email@example.test")
        self.admin = users.create_user("device-admin", first_name="GPU 管理员")
        self.admin.groups.add(Group.objects.create(name="admin"))
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.member)
        self.server = Server.objects.create(name="风险查卡 服务器")
        self.device = self.make_device("GPU-A", administrator=self.admin)

    def make_device(self, gpu, **fields):
        return Device.objects.create(server=self.server, gpu_identifier=gpu, **({"memory_gb": 24} | fields))

    def query(self, *, queried_at=at(15, 5), start=at(15, 40), duration=30):
        self.assertTrue(connection.get_autocommit(), "查询必须读取已提交夹具")
        with patch("devices.search.now", return_value=queried_at.astimezone(UTC)) as clock:
            response = self.client.get(SEARCH_URL, {
                "min_memory_gb": "24", "duration_minutes": duration,
                "start_mode": "scheduled", "start_at": start.isoformat(),
            })
        clock.assert_called_once_with()
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def hold(self, **fields):
        return ClaimHold.objects.create(**({
            "device": self.device, "user": self.current, "start_at": at(15), "end_at": at(16),
            "visible_at": at(15), "expires_at": at(15, 10),
        } | fields))

    def test_status_priority_preserves_all_match_ids_and_reasons(self):
        """AC-1.4-01 至 05、11 至 14"""
        other = self.make_device("GPU-B")
        self.make_device("GPU-C", memory_gb=16)
        missing = self.make_device("GPU-D", memory_gb=None)
        expected_clear = {
            "status": "NO_KNOWN_CONFLICT", "label": "未发现已登记冲突", "waiting_count": 0, "reasons": [],
            "handoff_window": period(at(15, 40), at(16, 10)),
        }
        first_result = self.query()
        self.assertEqual([card["id"] for card in first_result["matches"]], [self.device.pk, other.pk])
        self.assertEqual([card["availability"] for card in first_result["matches"]], [expected_clear, expected_clear])
        self.assertEqual([card["id"] for card in first_result["missing_memory"]], [missing.pk])
        self.assertNotIn("availability", first_result["missing_memory"][0])

        with transaction.atomic():
            self.hold(person_visible_to_group=True)
            for ends_at in (at(17), at(18)):
                Reservation.objects.create(device=self.device, user=self.member, start_at=at(16), end_at=ends_at)
            Reservation.objects.create(device=self.device, user=self.member, start_at=at(16), end_at=at(18),
                                       status=Reservation.Status.CLOSED)
            DeviceWait.objects.bulk_create([
                DeviceWait(device=self.device, user=self.current), DeviceWait(device=self.device, user=self.member),
                DeviceWait(device=self.device, user=self.admin, status=DeviceWait.Status.READY),
            ])
            DeviceIssue.objects.create(device=self.device, start_at=at(15, 30), end_at=at(15, 50), detail="已发布维护")
            DeviceIssue.objects.create(device=self.device, start_at=at(15, 30), end_at=at(18),
                                       status=DeviceIssue.Status.INACTIVE)
            DeviceUse.objects.create(device=self.device, user=self.current, start_at=at(14), end_at=at(15))
            DeviceUse.objects.create(device=other, user=self.current, start_at=at(14), end_at=at(16))

        result = self.query()
        self.assertEqual([card["id"] for card in result["matches"]], [self.device.pk, other.pk])
        first, second = (card["availability"] for card in result["matches"])
        self.assertEqual((first["status"], first["label"], first["waiting_count"]), ("UNAVAILABLE", "设备不可用", 2))
        reasons = first["reasons"]
        self.assertEqual([reason["code"] for reason in reasons], [
            "MAINTENANCE", "RESERVATION_OVERLAP", "RESERVATION_OVERLAP", "HOLD_OVERLAP",
            "CONFIRMED_END_UNRELEASED", "ESTIMATE_MISSING",
        ])
        self.assertEqual(reasons[0]["detail"], "已发布维护")
        self.assertEqual(reasons[0]["overlap"], period(at(15, 40), at(15, 50)))
        self.assertEqual(reasons[2]["period"], period(at(16), at(18)))
        self.assertEqual(reasons[2]["overlap"], period(at(16), at(16, 10)))
        self.assertNotIn("person", reasons[2])
        self.assertEqual(reasons[3]["period"], period(at(15), at(16)))
        self.assertEqual(reasons[3]["overlap"], period(at(15, 40), at(16)))
        self.assertEqual(reasons[3]["person"], {"id": self.current.pk, "name": self.current.username})
        self.assertEqual(second["status"], "CONFLICT")
        self.assertEqual(second["reasons"][0]["code"], "USE_OVERLAP")
        self.assertEqual(second["reasons"][0]["overlap"], period(at(15, 40), at(16)))

        adjacent = self.query(start=at(16))["matches"][0]["availability"]
        self.assertEqual(adjacent["status"], "CONFLICT")
        self.assertEqual([reason["code"] for reason in adjacent["reasons"][:2]],
                         ["RESERVATION_OVERLAP", "RESERVATION_OVERLAP"])
        self.assertNotIn("HOLD_OVERLAP", [reason["code"] for reason in adjacent["reasons"]])
        before = self.query(start=at(15, 30))["matches"][0]["availability"]
        self.assertNotIn("RESERVATION_OVERLAP", [reason["code"] for reason in before["reasons"]])

    def test_fault_recovery_and_corresponding_contacts(self):
        """AC-1.4-06、07、21 至 27"""
        other = self.make_device("GPU-B")
        with transaction.atomic():
            GroupContact.objects.create(user=self.admin, value="@device-admin", visible_to_group=True)
            GroupContact.objects.create(user=self.current, value="hidden-current-number")
            fault = DeviceIssue.objects.create(device=self.device, kind=DeviceIssue.Kind.FAULT, start_at=at(14))
            DeviceIssue.objects.create(device=other, kind=DeviceIssue.Kind.FAULT, start_at=at(14))
            DeviceUse.objects.create(device=self.device, user=self.current, start_at=at(14), end_at=at(15))

        result = self.query(start=at(15, 8))
        first, second = (card["availability"]["reasons"] for card in result["matches"])
        self.assertEqual(first[0]["code"], "FAULT")
        self.assertEqual(first[0]["period"], period(at(14), None))
        self.assertEqual(first[0]["overlap"], period(at(15, 8), at(15, 38)))
        self.assertIn("恢复时间待确认", first[0]["message"])
        self.assertEqual(first[0]["contact"], {"user_id": self.admin.pk, "name": "GPU 管理员", "value": "@device-admin"})
        self.assertEqual(first[1]["contact"], {"user_id": self.current.pk, "name": "current", "value": None})
        self.assertIsNone(second[0]["contact"])
        self.assertNotIn("hidden-current-number", str(result))
        self.assertNotIn(self.current.email, str(result))
        self.admin.groups.clear()
        revoked = self.query(start=at(15, 8))["matches"][0]["availability"]["reasons"][0]
        self.assertIsNone(revoked["contact"])
        DeviceIssue.objects.filter(pk=fault.pk).update(end_at=at(15, 8))
        DeviceIssue.objects.create(device=self.device, kind=DeviceIssue.Kind.FAULT, start_at=at(15, 9))
        GroupContact.objects.filter(user=self.current).update(visible_to_group=True)
        restored = self.query(queried_at=at(15, 8), start=at(15, 8))["matches"][0]["availability"]
        self.assertEqual(restored["status"], "NEEDS_CONFIRMATION")
        self.assertEqual(restored["reasons"][0]["contact"]["value"], "hidden-current-number")
        GroupContact.objects.filter(user=self.current).delete()
        missing_contact = self.query()["matches"][0]["availability"]["reasons"][0]["contact"]
        self.assertEqual(missing_contact, {"user_id": self.current.pk, "name": "current", "value": None})

    def test_use_estimate_conditions_and_actual_release(self):
        """AC-1.4-08 至 10、15、16"""
        use = DeviceUse.objects.create(device=self.device, user=self.current, start_at=at(14), end_at=at(15),
                                       estimated_end_at=at(15, 10), estimate_updated_at=at(14, 50))
        result = self.query(start=at(15, 8))["matches"][0]["availability"]
        self.assertEqual(result["status"], "NEEDS_CONFIRMATION")
        self.assertEqual([reason["code"] for reason in result["reasons"]], [
            "CONFIRMED_END_UNRELEASED", "ESTIMATE_AFTER_START",
        ])
        for reason in result["reasons"]:
            self.assertEqual(reason["person"], {"id": self.current.pk, "name": "current"})
            self.assertEqual(reason["period"], period(at(14), at(15)))
            self.assertEqual(reason["estimated_end_at"], timestamp(at(15, 10)))
            self.assertEqual(reason["estimate_updated_at"], timestamp(at(14, 50)))

        DeviceUse.objects.filter(pk=use.pk).update(estimate_updated_at=at(13, 10))
        for query_time, expected in (
            (at(15, 10) - timedelta(microseconds=1), ["CONFIRMED_END_UNRELEASED"]),
            (at(15, 10), ["ESTIMATE_ELAPSED_UNRELEASED", "CONFIRMED_END_UNRELEASED", "ESTIMATE_STALE"]),
        ):
            result = self.query(queried_at=query_time, start=at(15, 10))["matches"][0]["availability"]
            self.assertEqual([reason["code"] for reason in result["reasons"]], expected)
        DeviceUse.objects.filter(pk=use.pk).update(estimated_end_at=None, estimate_updated_at=None)
        missing = self.query()["matches"][0]["availability"]["reasons"][1]
        self.assertEqual((missing["code"], missing["estimated_end_at"], missing["estimate_updated_at"]),
                         ("ESTIMATE_MISSING", None, None))
        DeviceUse.objects.filter(pk=use.pk).update(released_at=at(15, 5))
        before_release = self.query(queried_at=at(15, 5) - timedelta(microseconds=1))["matches"][0]["availability"]
        self.assertEqual([reason["code"] for reason in before_release["reasons"]], [
            "CONFIRMED_END_UNRELEASED", "ESTIMATE_MISSING",
        ])
        self.assertEqual(self.query()["matches"][0]["availability"]["status"], "NO_KNOWN_CONFLICT")

    @override_settings(ESTIMATE_STALE_MINUTES=45)
    def test_estimate_staleness_uses_configured_boundary(self):
        DeviceUse.objects.create(device=self.device, user=self.current, start_at=at(14), end_at=at(15),
                                 estimated_end_at=at(15, 10), estimate_updated_at=at(14, 20))
        for queried_at, stale in ((at(15, 5) - timedelta(microseconds=1), False), (at(15, 5), True)):
            with self.subTest(queried_at=queried_at):
                reasons = self.query(queried_at=queried_at)["matches"][0]["availability"]["reasons"]
                self.assertEqual(any(reason["code"] == "ESTIMATE_STALE" for reason in reasons), stale)

    def test_hold_effectiveness_at_query_time_and_processing_deadline(self):
        hold = self.hold()
        self.hold(visible_at=at(15, 30), expires_at=at(15, 50))
        self.hold(status=ClaimHold.Status.CLOSED)

        def codes(queried_at):
            return [reason["code"] for reason in self.query(queried_at=queried_at)["matches"][0]["availability"]["reasons"]]

        self.assertEqual(codes(at(15, 5)), ["HOLD_OVERLAP"])
        self.assertEqual(codes(at(15, 10)), [])
        hold.status = ClaimHold.Status.PROCESSING
        hold.processing_started_at = at(15, 10) - timedelta(seconds=10)
        hold.processing_deadline_at = hold.processing_started_at + timedelta(seconds=30)
        hold.save()
        self.assertEqual(codes(at(15, 10)), ["HOLD_OVERLAP"])
        self.assertEqual(codes(hold.processing_deadline_at - timedelta(microseconds=1)), ["HOLD_OVERLAP"])
        self.assertEqual(codes(hold.processing_deadline_at), [])

    def test_database_rejects_estimates_without_update_timestamp(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            DeviceUse.objects.create(device=self.device, user=self.current, start_at=at(14), end_at=at(15),
                                     estimated_end_at=at(15, 10))

    def test_database_rejects_invalid_hold_processing_timestamps(self):
        for start, deadline in (
            (None, None), (None, at(15, 10)), (at(15, 9), None),
            (at(14, 59), at(15, 10)), (at(15, 10), at(15, 11)), (at(15, 9), at(15, 9)),
        ):
            with self.subTest(start=start, deadline=deadline), self.assertRaises(IntegrityError), transaction.atomic():
                self.hold(status=ClaimHold.Status.PROCESSING, processing_started_at=start,
                          processing_deadline_at=deadline)

    def test_risk_queries_are_batched_across_all_matching_devices(self):
        DeviceUse.objects.create(device=self.device, user=self.current, start_at=at(14), end_at=at(15))
        with CaptureQueriesContext(connection) as base:
            self.query()
        for index in range(15):
            device = self.make_device(f"extra-{index}", administrator=self.admin)
            DeviceUse.objects.create(device=device, user=self.current, start_at=at(14), end_at=at(15))
            Reservation.objects.create(device=device, user=self.member, start_at=at(15), end_at=at(16))
        with CaptureQueriesContext(connection) as expanded:
            result = self.query()
        self.assertEqual(len(result["matches"]), 16)
        self.assertEqual(len(base), len(expanded))

    def test_inventory_and_facts_share_one_committed_snapshot(self):
        def publish_issue():
            try:
                with transaction.atomic():
                    Device.objects.filter(pk=self.device.pk).update(memory_gb=16)
                    DeviceIssue.objects.create(
                        device_id=self.device.pk, start_at=at(15, 30), end_at=at(16),
                    )
            finally:
                connection.close()

        def read_facts_after_commit(*args, **kwargs):
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(publish_issue).result(timeout=5)
            return build_availability(*args, **kwargs)

        with patch("devices.search.build_availability", side_effect=read_facts_after_commit):
            result = self.query()
        self.assertEqual([card["id"] for card in result["matches"]], [self.device.pk])
        self.assertEqual(result["matches"][0]["availability"]["status"], "NO_KNOWN_CONFLICT")
        self.assertTrue(DeviceIssue.objects.filter(device=self.device).exists())
        self.assertEqual(self.query()["matches"], [])
