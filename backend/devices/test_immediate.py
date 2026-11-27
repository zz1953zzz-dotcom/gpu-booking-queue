from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from queue import Queue
from threading import Barrier, Event
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import DatabaseError, connection, connections, transaction
from django.test import Client, TransactionTestCase, override_settings

from . import reservations
from .models import ClaimHold, Device, DeviceIssue, DeviceUse, DeviceWait, GroupContact, Reservation, ScheduledApplication, Server


QUERY = datetime(2026, 12, 31, 2, 0, tzinfo=UTC)
RECEIVED = QUERY + timedelta(minutes=6)
AT_15 = QUERY.replace(hour=7)
AT_1505 = AT_15 + timedelta(minutes=5)
AT_16 = AT_15 + timedelta(hours=1)


class ImmediateUseTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(connection.vendor, "postgresql")
        self.assertFalse(connection.in_atomic_block)
        members = Group.objects.create(name="member")
        self.users = [get_user_model().objects.create_user(f"immediate-{i}") for i in range(2)]
        for user in self.users:
            user.groups.add(members)
        server = Server.objects.create(name="服务器 A")
        self.cards = [Device.objects.create(server=server, gpu_identifier=f"GPU-{i}", memory_gb=24) for i in range(2)]
        self.client_accounts = [self.session(user) for user in self.users]
        self.receive_clock = self.enterContext(patch("devices.views.now", return_value=RECEIVED))
        self.check_clock = self.enterContext(patch("devices.reservations.now", return_value=RECEIVED))

    def session(self, user):
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
        return client, {"X-CSRFToken": csrf, "X-Application-Account": str(user.pk)}

    def payload(self, device=None, **overrides):
        return {
            "request_id": str(uuid4()), "device_id": (device or self.cards[0]).pk,
            "min_memory_gb": "16.5", "duration_minutes": "120", "start_mode": "now", **overrides,
        }

    def post(self, payload, member=0):
        client, headers = self.client_accounts[member]
        response = client.post("/api/applications/", payload, content_type="application/json", headers=headers)
        return response.status_code, response.json()

    def worker_post(self, payload, member=0):
        try:
            return self.post(payload, member)
        finally:
            connections.close_all()

    def previous_use(self, **overrides):
        return DeviceUse.objects.create(**({
            "device": self.cards[0], "user": self.users[1],
            "start_at": RECEIVED - timedelta(hours=2), "end_at": RECEIVED - timedelta(hours=1),
        } | overrides))

    def assert_rejected(self, payload, response, reason):
        status, result = response
        self.assertEqual((status, result["code"], result["reason_code"]), (409, "USE_REJECTED", reason))
        receipt = ScheduledApplication.objects.get(request_id=payload["request_id"])
        self.assertEqual(receipt.result, result)
        self.assertIsNone(receipt.usage_id)
        self.assertEqual(receipt.status, ScheduledApplication.Status.REJECTED)
        return result

    def test_receipt_and_usage_keep_actual_request_time(self):
        self.previous_use(released_at=RECEIVED, release_verified_at=RECEIVED)
        payload = self.payload()
        with patch("devices.search.now", return_value=QUERY):
            query = self.client_accounts[0][0].get("/api/devices/search/", {
                key: payload[key] for key in ("min_memory_gb", "duration_minutes", "start_mode")
            }).json()
        self.assertEqual(query["start_at"], QUERY.isoformat())
        self.check_clock.return_value = RECEIVED + timedelta(seconds=15)

        status, result = self.post(payload)
        self.assertEqual((status, result["code"]), (200, "USE_CONFIRMED"))
        usage = result["usage"]
        self.assertEqual(usage["status"], "IN_USE")
        self.assertEqual(usage["start_at"], RECEIVED.isoformat())
        self.assertEqual(usage["end_at"], (RECEIVED + timedelta(hours=2)).isoformat())
        receipt = ScheduledApplication.objects.get(request_id=payload["request_id"])
        self.assertEqual(receipt.original_payload, payload)
        self.assertEqual(receipt.received_at, RECEIVED)
        self.assertEqual(receipt.usage_id, usage["id"])
        self.assertEqual(receipt.usage.user_id, self.users[0].pk)
        self.assertEqual(receipt.usage.start_at, RECEIVED)
        self.assertIsNone(receipt.usage.released_at)
        self.assertIsNone(receipt.reservation_id)
        self.assertEqual(receipt.result, result)
        self.assertEqual(DeviceUse.objects.filter(released_at__isnull=True).count(), 1)
        self.receive_clock.assert_called_once_with()

    def test_handoff_ignores_estimates_and_respects_contact_visibility(self):
        previous = self.previous_use()
        payload = self.payload()
        result = self.assert_rejected(payload, self.post(payload), "USE_NOT_RELEASED")
        self.assertEqual(result["conflicts"], [])
        self.assertIsNone(result["contact"]["value"])
        previous.estimated_end_at = RECEIVED + timedelta(hours=1)
        previous.estimate_updated_at = RECEIVED - timedelta(days=1)
        previous.save()
        contact = GroupContact.objects.create(user=previous.user, value="组内不可见", visible_to_group=False)
        payload = self.payload()
        result = self.assert_rejected(payload, self.post(payload), "USE_NOT_RELEASED")
        self.assertEqual(result["conflicts"], [])
        self.assertIsNone(result["contact"]["value"])
        previous.released_at = RECEIVED - timedelta(minutes=1)
        previous.release_pending_verification = True
        previous.save()
        contact.value = " 可联系原用卡人 "
        contact.visible_to_group = True
        contact.save()
        payload = self.payload()
        result = self.assert_rejected(payload, self.post(payload), "RELEASE_PENDING_VERIFICATION")
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["contact"], {
            "user_id": previous.user_id, "name": previous.user.username, "value": "可联系原用卡人",
        })
        self.assertEqual(DeviceUse.objects.count(), 1)

    def test_release_or_verification_during_gpu_row_lock_requires_new_request(self):
        admitted = Queue()
        settle = reservations.settle
        lock_time = RECEIVED + timedelta(seconds=1)
        self.check_clock.return_value = lock_time

        def expose_connection(intake, memory):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                admitted.put(cursor.fetchone()[0])
            return settle(intake, memory)

        with ThreadPoolExecutor(max_workers=1) as pool, patch("devices.reservations.settle", side_effect=expose_connection):
            for is_verification in (False, True):
                with self.subTest(verification=is_verification):
                    previous = self.previous_use(
                        released_at=RECEIVED - timedelta(minutes=1) if is_verification else None,
                        release_pending_verification=is_verification,
                    )
                    payload = self.payload()
                    with transaction.atomic():
                        Device.objects.select_for_update().get(pk=self.cards[0].pk)
                        future = pool.submit(self.worker_post, payload)
                        waiting_pid = admitted.get(timeout=5)
                        with connection.cursor() as cursor:
                            cursor.execute("SELECT pg_backend_pid()")
                            holder = cursor.fetchone()[0]
                            deadline = monotonic() + 5
                            while monotonic() < deadline:
                                cursor.execute("SELECT pg_blocking_pids(%s)", [waiting_pid])
                                if holder in cursor.fetchone()[0]:
                                    break
                                sleep(0.01)
                            else:
                                self.fail("立即申请未在独立连接上等待 GPU 行锁")
                        if is_verification:
                            previous.release_pending_verification = False
                            previous.release_verified_at = lock_time
                        else:
                            previous.released_at = lock_time
                        previous.save()
                    result = self.assert_rejected(payload, future.result(timeout=5), "HANDOFF_AFTER_RECEIPT")
                    self.assertEqual(result["message"], "请重新提交立即使用申请")
                    self.assertEqual(result["conflicts"], [])
                    previous.delete()

    def test_valid_hold_returns_exact_intersection(self):
        self.receive_clock.return_value = self.check_clock.return_value = AT_1505
        ClaimHold.objects.create(
            device=self.cards[0], user=self.users[1], start_at=AT_15, end_at=AT_16,
            visible_at=AT_15, expires_at=AT_15 + timedelta(minutes=10),
        )
        payload = self.payload(duration_minutes="30")
        result = self.assert_rejected(payload, self.post(payload), "HOLD_OVERLAP")
        self.assertEqual(result["conflicts"][0]["overlap"], {
            "start_at": AT_1505.isoformat(), "end_at": (AT_1505 + timedelta(minutes=30)).isoformat(),
        })
        self.assertEqual(ClaimHold.objects.count(), 1)

    def test_own_cross_card_use_released_during_wait_clips_actual_intersection(self):
        released = RECEIVED + timedelta(minutes=5)
        self.check_clock.return_value = released
        use = self.previous_use(
            device=self.cards[1], user=self.users[0], end_at=RECEIVED + timedelta(hours=1), released_at=released,
        )
        payload = self.payload()
        result = self.assert_rejected(payload, self.post(payload), "OWN_USE_OVERLAP")
        self.assertEqual(result["conflicts"][0]["overlap"], {
            "start_at": RECEIVED.isoformat(), "end_at": released.isoformat(),
        })
        self.assertEqual(DeviceUse.objects.count(), 1)
        use.released_at = RECEIVED
        use.save(update_fields=["released_at"])
        self.assertEqual(self.post(self.payload())[0], 200)

    def test_hold_timeout_during_wait_clips_at_ready_or_processing_deadline(self):
        self.receive_clock.return_value = AT_1505
        expiry = AT_15 + timedelta(minutes=10)
        processing_deadline = AT_15 + timedelta(minutes=12)
        self.check_clock.return_value = processing_deadline
        hold = ClaimHold.objects.create(
            device=self.cards[0], user=self.users[1], start_at=AT_15, end_at=AT_16,
            visible_at=AT_15, expires_at=expiry,
        )
        for label, cutoff, processing_started_at in (
            ("待领取", expiry, None),
            ("接收前开始领取", processing_deadline, AT_1505 - timedelta(minutes=1)),
            ("接收后开始领取", processing_deadline, AT_1505 + timedelta(minutes=1)),
        ):
            with self.subTest(label=label):
                if processing_started_at is not None:
                    hold.status = ClaimHold.Status.PROCESSING
                    hold.processing_started_at = processing_started_at
                    hold.processing_deadline_at = processing_deadline
                    hold.save()
                payload = self.payload(duration_minutes="30")
                result = self.assert_rejected(payload, self.post(payload), "HOLD_OVERLAP")
                self.assertEqual(result["conflicts"][0]["overlap"], {
                    "start_at": AT_1505.isoformat(), "end_at": cutoff.isoformat(),
                })
        self.assertFalse(DeviceUse.objects.exists())

    def test_gap_starts_at_confirmation_skips_oversized_wait_and_preserves_order(self):
        self.receive_clock.return_value = AT_15
        self.check_clock.return_value = AT_1505
        next_booking = AT_1505 + timedelta(hours=1)
        Reservation.objects.create(
            device=self.cards[0], user=self.users[1], start_at=next_booking, end_at=next_booking + timedelta(hours=1),
        )
        DeviceWait.objects.create(device=self.cards[0], user=self.users[1])  # 1.4 兼容夹具
        older = DeviceWait.objects.create(
            device=self.cards[0], user=self.users[1], registered_at=AT_15, sequence=1, duration_minutes=90,
        )
        newer = DeviceWait.objects.create(
            device=self.cards[0], user=self.users[0], registered_at=AT_15, sequence=2, duration_minutes=50,
        )
        waits_before = list(DeviceWait.objects.order_by("pk").values())
        payload = self.payload(duration_minutes="90")
        result = self.assert_rejected(payload, self.post(payload), "WAITING_PRIORITY")
        self.assertTrue(result["waiting_option"])
        self.assertEqual([conflict["code"] for conflict in result["conflicts"]], ["RESERVATION_OVERLAP"])
        self.assertEqual(list(DeviceWait.objects.order_by("pk").values()), waits_before)
        self.assertFalse(DeviceUse.objects.exists())
        self.assertFalse(ClaimHold.objects.exists())

        newer.duration_minutes = 51
        newer.save(update_fields=["duration_minutes"])
        self.assertEqual(self.post(self.payload(duration_minutes="30"))[0], 200)
        self.assertEqual(DeviceWait.objects.count(), 3)
        older.refresh_from_db()
        self.assertEqual((older.status, older.sequence), (DeviceWait.Status.WAITING, 1))

    @override_settings(CLAIM_WINDOW=timedelta(minutes=12))
    def test_gap_uses_configured_claim_window(self):
        entry = DeviceWait.objects.create(
            device=self.cards[0], user=self.users[1], registered_at=QUERY, sequence=1, duration_minutes=30,
        )
        next_booking = RECEIVED + timedelta(minutes=42)
        Reservation.objects.create(
            device=self.cards[0], user=self.users[1], start_at=next_booking, end_at=next_booking + timedelta(hours=1),
        )
        payload = self.payload(duration_minutes="30")
        self.assert_rejected(payload, self.post(payload), "WAITING_PRIORITY")
        entry.duration_minutes = 31
        entry.save(update_fields=["duration_minutes"])
        self.assertEqual(self.post(self.payload(duration_minutes="30"))[0], 200)

    def test_queue_registration_cutoff_uses_receipt_and_priority_preserves_applicant_conflict(self):
        self.check_clock.return_value = RECEIVED + timedelta(minutes=1)
        entry = DeviceWait.objects.create(
            device=self.cards[0], user=self.users[1], registered_at=self.check_clock.return_value,
            sequence=1, duration_minutes=30,
        )
        Reservation.objects.create(
            device=self.cards[1], user=self.users[0], start_at=RECEIVED, end_at=RECEIVED + timedelta(hours=1),
        )
        payload = self.payload()
        self.assert_rejected(payload, self.post(payload), "OWN_RESERVATION_OVERLAP")
        entry.registered_at = RECEIVED
        entry.save(update_fields=["registered_at"])
        payload = self.payload()
        result = self.assert_rejected(payload, self.post(payload), "WAITING_PRIORITY")
        self.assertEqual([conflict["code"] for conflict in result["conflicts"]], ["OWN_RESERVATION_OVERLAP"])
        self.assertFalse(DeviceUse.objects.exists())

    def test_gap_ends_at_maintenance_before_later_reservation(self):
        maintenance = RECEIVED + timedelta(minutes=40)
        DeviceIssue.objects.create(
            device=self.cards[0], start_at=maintenance, end_at=maintenance + timedelta(minutes=10),
        )
        Reservation.objects.create(
            device=self.cards[0], user=self.users[1], start_at=RECEIVED + timedelta(hours=1),
            end_at=RECEIVED + timedelta(hours=2),
        )
        entry = DeviceWait.objects.create(
            device=self.cards[0], user=self.users[1], registered_at=RECEIVED, sequence=1, duration_minutes=30,
        )
        payload = self.payload(duration_minutes="30")
        self.assert_rejected(payload, self.post(payload), "WAITING_PRIORITY")
        entry.duration_minutes = 31
        entry.save(update_fields=["duration_minutes"])
        payload = self.payload(duration_minutes="90")
        self.assert_rejected(payload, self.post(payload), "MAINTENANCE")
        with override_settings(CLAIM_WINDOW=timedelta.max):
            self.assertEqual(self.post(self.payload(duration_minutes="30"))[0], 200)

    def test_full_immediate_window_elapsed_at_final_check(self):
        self.check_clock.return_value = RECEIVED + timedelta(minutes=1)
        payload = self.payload(duration_minutes="1")
        self.assert_rejected(payload, self.post(payload), "USE_PERIOD_ELAPSED")
        self.assertFalse(DeviceUse.objects.exists())
        self.check_clock.return_value -= timedelta(microseconds=1)
        self.assertEqual(self.post(self.payload(duration_minutes="1"))[0], 200)

    def scheduled_before_immediate(self, *, pause_intake, reject):
        self.receive_clock.return_value = self.check_clock.return_value = AT_15
        first = self.payload(start_mode="scheduled", start_at=AT_1505.isoformat(), duration_minutes="30")
        later = self.payload(duration_minutes="30")
        first_entered, later_entered, release = Event(), Event(), Event()
        record_intake, settle, wait = reservations.record_intake, reservations.settle, reservations.wait_for_earlier_requests

        def pause_first(item, other_arg, original):
            if str(item.request_id) == first["request_id"]:
                first_entered.set()
                if not release.wait(5):
                    raise TimeoutError("预约测试未解除屏障")
            return original(item, other_arg)

        def observe_wait(intake):
            if str(intake.request_id) == later["request_id"]:
                later_entered.set()
            return wait(intake)

        target = "record_intake" if pause_intake else "settle"
        original = record_intake if pause_intake else settle
        if reject:
            Reservation.objects.create(
                device=self.cards[1], user=self.users[0], start_at=AT_1505, end_at=AT_16,
            )
        with (
            ThreadPoolExecutor(max_workers=2) as pool,
            patch(f"devices.reservations.{target}", side_effect=lambda item, arg: pause_first(item, arg, original)),
            patch("devices.reservations.wait_for_earlier_requests", side_effect=observe_wait),
        ):
            first_result = pool.submit(self.worker_post, first, 0)
            try:
                self.assertTrue(first_entered.wait(5))
                later_result = pool.submit(self.worker_post, later, 1)
                if pause_intake:
                    self.assertFalse(later_entered.wait(0.2))
                else:
                    self.assertTrue(later_entered.wait(5))
                    self.assertTrue(ScheduledApplication.objects.filter(
                        request_id=later["request_id"], status=ScheduledApplication.Status.PROCESSING,
                    ).exists())
                self.assertFalse(later_result.done())
            finally:
                release.set()
            first_status, first_body = first_result.result(timeout=5)
            actual_result = later_result.result(timeout=5)
        if reject:
            self.assertEqual((first_status, first_body["reason_code"]), (409, "OWN_RESERVATION_OVERLAP"))
            self.assertEqual(actual_result[1]["code"], "USE_CONFIRMED")
        else:
            self.assertEqual((first_status, first_body["code"]), (200, "RESERVATION_CONFIRMED"))
            result = self.assert_rejected(later, actual_result, "RESERVATION_OVERLAP")
            self.assertEqual(result["conflicts"][0]["overlap"], {
                "start_at": AT_1505.isoformat(), "end_at": (AT_15 + timedelta(minutes=30)).isoformat(),
            })
        self.assertEqual((first_body["sequence"], actual_result[1]["sequence"]), (1, 2))

    def test_earlier_scheduled_intake_finishes_before_immediate(self):
        self.scheduled_before_immediate(pause_intake=True, reject=False)

    def test_earlier_scheduled_recheck_rejects_then_immediate_rechecks(self):
        self.scheduled_before_immediate(pause_intake=False, reject=True)

    def race_immediate(self, *, cross_card):
        start = Barrier(2)
        second_card = self.cards[int(cross_card)]
        first, second = self.payload(), self.payload(second_card)

        def run(payload, account):
            start.wait(timeout=5)
            return self.worker_post(payload, account)

        if cross_card:
            self.client_accounts[1] = self.session(self.users[0])
        with ThreadPoolExecutor(max_workers=2) as pool:
            left = pool.submit(run, first, 0)
            right = pool.submit(run, second, 1)
            outcomes = (left.result(timeout=5), right.result(timeout=5))
        self.assertEqual(sorted(status for status, _ in outcomes), [200, 409])
        loser = next(body for status, body in outcomes if status == 409)
        self.assertEqual(loser["reason_code"], "OWN_USE_OVERLAP" if cross_card else "USE_NOT_RELEASED")
        self.assertEqual(DeviceUse.objects.count(), 1)

    def test_concurrent_immediate_same_card_confirms_once(self):
        self.race_immediate(cross_card=False)

    def test_concurrent_immediate_same_account_cross_card_confirms_once(self):
        self.race_immediate(cross_card=True)

    def test_failed_receipt_write_rolls_back_usage_and_allows_later_request(self):
        original = ScheduledApplication.save

        def fail_confirmed(entry, *args, **kwargs):
            if entry.status == ScheduledApplication.Status.CONFIRMED:
                self.assertTrue(DeviceUse.objects.filter(pk=entry.usage_id).exists())
                raise DatabaseError("验收：确认回执写入失败")
            return original(entry, *args, **kwargs)

        payload = self.payload()
        with (
            patch.object(ScheduledApplication, "save", autospec=True, side_effect=fail_confirmed),
            self.assertLogs("devices.reservations", "ERROR"),
        ):
            self.assert_rejected(payload, self.post(payload), "CONFIRMATION_WRITE_FAILED")
        self.assertFalse(DeviceUse.objects.exists())
        self.assertEqual(self.post(self.payload())[0], 200)

    def test_same_account_uuid_cannot_be_reused_between_modes(self):
        now_payload = self.payload()
        self.assertEqual(self.post(now_payload)[0], 200)
        scheduled = self.payload(start_mode="scheduled", request_id=now_payload["request_id"], start_at=AT_16.isoformat())
        status, result = self.post(scheduled)
        self.assertEqual((status, result["code"]), (409, "REQUEST_ID_ALREADY_USED"))
        self.assertEqual(self.post(scheduled, member=1)[0], 200)
