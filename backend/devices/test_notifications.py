from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event, Thread
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import close_old_connections, connection, transaction
from django.test import Client, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext

from . import notifications, starts, uses
from .models import Device, DeviceUse, GroupContact, Notification, PendingAdminReminder, Reservation, Server


def at(hour, minute=0, second=0):
    return datetime(2026, 12, 31, hour, minute, second, tzinfo=UTC)


class NotificationTests(TransactionTestCase):
    def setUp(self):
        self.member_role = Group.objects.create(name="member")
        self.admin_role = Group.objects.create(name="admin")
        self.owner = self.user("owner", self.member_role)
        self.next = self.user("next", self.member_role)
        self.admin = self.user("admin", self.admin_role)
        self.fallback = self.user("fallback", self.admin_role)
        self.server = Server.objects.create(name="提醒测试")
        self.card = self.device("A", administrator=self.admin)
        self.usage = DeviceUse.objects.create(device=self.card, user=self.owner, start_at=at(14), end_at=at(16))
        self.clock = at(16)
        for target in ("devices.notifications.now", "devices.starts.now", "devices.views.now", "devices.uses.now"):
            self.enterContext(patch(target, side_effect=lambda: self.clock))

    def user(self, name, role):
        account = get_user_model().objects.create_user(name, password="Story29-Test-Password")
        account.groups.add(role)
        return account

    def device(self, identifier, **fields):
        return Device.objects.create(server=self.server, gpu_identifier=identifier, memory_gb=24, **fields)

    def reservation(self, **fields):
        return Reservation.objects.create(**({
            "device": self.card, "user": self.next, "start_at": at(16, 10), "end_at": at(16, 30),
        } | fields))

    def client_for(self, account):
        client = Client(enforce_csrf_checks=True)
        client.force_login(account)
        return client, {"X-Application-Account": str(account.pk)}

    def scan(self):
        starts.scan_starts()
        notifications.scan_reminders()

    def count(self, kind):
        return Notification.objects.filter(kind=kind).count()

    def test_ac01_02_10_end_boundary_preserves_use_and_exact_message(self):
        self.clock = at(15, 59, 59)
        self.scan()
        self.assertEqual(Notification.objects.count(), 0)
        self.clock = at(16)
        self.scan()
        self.scan()
        self.usage.refresh_from_db()
        self.assertIsNone(self.usage.released_at)
        self.assertEqual(self.usage.end_at, at(16))
        item = Notification.objects.get()
        self.assertEqual((item.kind, item.recipient_id, item.trigger_at, item.created_at),
                         ("USE_OVERDUE", self.owner.pk, at(16), at(16)))
        self.assertIn("确认时段已结束，尚未登记释放", notifications.notification_data(item, self.clock)["message"])

    def test_ac03_04_11_blocked_reservation_and_admin_keep_original_records(self):
        reservation = self.reservation()
        self.clock = at(16, 10)
        self.scan()
        reservation.refresh_from_db()
        self.assertEqual((reservation.status, reservation.start_at, reservation.end_at),
                         ("CONFIRMED", at(16, 10), at(16, 30)))
        self.assertEqual(self.count("RESERVATION_BLOCKED"), 1)
        admin = Notification.objects.get(kind="ADMIN_BLOCKED")
        self.assertEqual((admin.recipient_id, admin.reservation_id, admin.usage_id, admin.trigger_at),
                         (self.admin.pk, reservation.pk, self.usage.pk, reservation.start_at))
        self.assertEqual(self.count("ADMIN_OVERDUE"), 0)
        self.clock = at(16, 29)
        self.scan()
        self.assertEqual(Notification.objects.count(), 3)

    def test_ac05_last_obstacle_release_recovery_capped_at_original_end(self):
        reservation = self.reservation()
        self.clock = at(16, 10)
        self.scan()
        self.clock = at(16, 20)
        uses.release_use(self.usage.pk, account_id=self.owner.pk)
        self.scan()
        reservation.refresh_from_db()
        self.assertEqual((reservation.recovery_at, reservation.registration_deadline), (at(16, 20), at(16, 30)))
        self.assertTrue(starts.registration_data(reservation, self.clock)["can_start"])
        self.assertEqual(self.count("ADMIN_OVERDUE"), 0)

    def test_ac06_07_08_admin_delay_exact_boundary_and_early_release(self):
        self.clock = at(16, 14, 59)
        self.scan()
        self.assertEqual(self.count("ADMIN_OVERDUE"), 0)
        self.clock = at(16, 15)
        self.scan()
        item = Notification.objects.get(kind="ADMIN_OVERDUE")
        self.assertEqual((item.trigger_at, item.recipient_id), (at(16, 15), self.admin.pk))
        second_card = self.device("released", administrator=self.admin)
        second = DeviceUse.objects.create(device=second_card, user=self.owner, start_at=at(14), end_at=at(16))
        self.clock = at(16, 14)
        uses.release_use(second.pk, account_id=self.owner.pk)
        self.clock = at(16, 20)
        self.scan()
        self.assertFalse(Notification.objects.filter(usage=second).exists())

    @override_settings(UNRELEASED_ADMIN_REMINDER=timedelta(minutes=12))
    def test_independent_course_delay(self):
        self.clock = at(16, 11, 59)
        self.scan()
        self.assertEqual(self.count("ADMIN_OVERDUE"), 0)
        self.clock = at(16, 12)
        self.scan()
        self.assertEqual(self.count("ADMIN_OVERDUE"), 1)

    def test_valid_assigned_admin_and_missing_inactive_revoked_fallback(self):
        self.clock = at(16, 15)
        self.scan()
        self.assertEqual(set(Notification.objects.filter(kind="ADMIN_OVERDUE").values_list("recipient_id", flat=True)),
                         {self.admin.pk})
        for index, mode in enumerate(("missing", "inactive", "revoked")):
            with self.subTest(mode=mode):
                assigned = self.user(f"assigned{index}", self.admin_role)
                if mode == "inactive":
                    assigned.is_active = False
                    assigned.save(update_fields=["is_active"])
                if mode == "revoked":
                    assigned.groups.clear()
                card = self.device(mode, administrator=None if mode == "missing" else assigned)
                usage = DeviceUse.objects.create(device=card, user=self.owner, start_at=at(14), end_at=at(16))
                self.scan()
                actual = set(Notification.objects.filter(usage=usage, kind="ADMIN_OVERDUE")
                             .values_list("recipient_id", flat=True))
                expected = set(get_user_model().objects.filter(is_active=True, groups__name="admin")
                               .values_list("pk", flat=True))
                self.assertEqual(actual, expected)

    def test_no_admin_backfill_keeps_original_trigger_and_current_created_time(self):
        self.admin.groups.clear()
        self.fallback.groups.clear()
        self.clock = at(16, 20)
        self.scan()
        self.assertEqual(self.count("ADMIN_OVERDUE"), 0)
        self.fallback.groups.add(self.admin_role)
        self.clock = at(16, 25)
        self.scan()
        item = Notification.objects.get(kind="ADMIN_OVERDUE")
        self.assertEqual((item.recipient_id, item.trigger_at, item.created_at),
                         (self.fallback.pk, at(16, 15), at(16, 25)))

    def test_no_admin_fact_survives_reservation_expiry_and_usage_release(self):
        reservation = self.reservation()
        self.admin.groups.clear()
        self.fallback.groups.clear()
        self.clock = at(16, 10)
        self.scan()
        self.assertEqual(PendingAdminReminder.objects.get().trigger_at, at(16, 10))
        self.clock = at(16, 30)
        self.scan()
        reservation.refresh_from_db()
        self.assertEqual(reservation.status, "UNABLE_TO_START")
        uses.release_use(self.usage.pk, account_id=self.owner.pk)
        self.fallback.groups.add(self.admin_role)
        self.clock = at(16, 40)
        self.scan()
        item = Notification.objects.get(kind="ADMIN_BLOCKED")
        self.assertEqual((item.recipient_id, item.reservation_id, item.trigger_at, item.created_at),
                         (self.fallback.pk, reservation.pk, at(16, 10), at(16, 40)))
        self.assertFalse(PendingAdminReminder.objects.filter(delivered_at__isnull=True).exists())
        self.scan()
        self.assertEqual(self.count("ADMIN_BLOCKED"), 1)

    def test_ac09_12_three_recipient_record_entry_ids_and_read_only_get(self):
        reservation = self.reservation()
        self.clock = at(16, 10)
        self.scan()
        expected = [
            (self.owner, "USE_OVERDUE", "use", self.usage.pk, "release"),
            (self.next, "RESERVATION_BLOCKED", "reservation", reservation.pk, "reservation"),
            (self.admin, "ADMIN_BLOCKED", "handoff", self.usage.pk, "handoff_review"),
        ]
        before = list(Notification.objects.values())
        for account, kind, record_type, record_id, entry_type in expected:
            client, headers = self.client_for(account)
            listing = client.get("/api/notifications/", headers=headers)
            self.assertEqual(listing.status_code, 200)
            item = next(row for row in listing.json()["notifications"] if row["kind"] == kind)
            detail = client.get(f"/api/notifications/{item['id']}/", headers=headers)
            self.assertEqual(detail.status_code, 200)
            detail = detail.json()
            self.assertEqual(detail["record"], {"type": record_type, "id": record_id})
            self.assertEqual(detail["entry"]["type"], entry_type)
            self.assertEqual(detail["current_record"]["id"], record_id)
            self.assertEqual(detail["current_record"]["read_only"], account == self.admin)
        self.assertEqual(list(Notification.objects.values()), before)

    def test_auth_account_binding_foreign_notification_and_role_revocation(self):
        self.clock = at(16, 15)
        self.scan()
        item = Notification.objects.get(kind="ADMIN_OVERDUE")
        self.assertEqual(Client().get("/api/notifications/").status_code, 401)
        client, headers = self.client_for(self.owner)
        self.assertEqual(client.get(f"/api/notifications/{item.pk}/", headers=headers).status_code, 404)
        self.assertEqual(client.get("/api/notifications/", headers={"X-Application-Account": str(self.next.pk)}).status_code, 409)
        client, headers = self.client_for(self.admin)
        self.admin.groups.add(self.member_role)
        self.admin.groups.remove(self.admin_role)
        self.assertEqual(client.get(f"/api/notifications/{item.pk}/", headers=headers).status_code, 404)
        self.assertEqual(client.get("/api/notifications/", headers=headers).json()["notifications"], [])

    def test_contacts_are_live_after_withdrawal_replacement_and_deactivation(self):
        self.reservation()
        contact = GroupContact.objects.create(user=self.owner, value="私有旧值", visible_to_group=True)
        self.clock = at(16, 10)
        self.scan()
        item = Notification.objects.get(kind="RESERVATION_BLOCKED")
        client, headers = self.client_for(self.next)
        path = f"/api/notifications/{item.pk}/"
        self.assertEqual(client.get(path, headers=headers).json()["contact"]["value"], "私有旧值")
        contact.visible_to_group = False
        contact.save(update_fields=["visible_to_group"])
        response = client.get(path, headers=headers)
        self.assertIsNone(response.json()["contact"]["value"])
        self.assertNotContains(response, "私有旧值")
        contact.visible_to_group = True
        contact.value = "新值"
        contact.save()
        self.assertEqual(client.get(path, headers=headers).json()["contact"]["value"], "新值")
        self.owner.is_active = False
        self.owner.save(update_fields=["is_active"])
        self.assertIsNone(client.get(path, headers=headers).json()["contact"])

    def test_release_and_successful_extension_before_scan_use_latest_facts(self):
        self.clock = at(15, 59)
        status, result = uses.extend_use(self.usage.pk, account_id=self.owner.pk, received_at=self.clock, payload={
            "request_id": str(uuid4()), "expected_end_at": at(16).isoformat(), "duration_minutes": "30",
        })
        self.assertEqual(status, 200, result)
        self.clock = at(16, 15)
        self.scan()
        self.assertFalse(Notification.objects.exists())
        self.clock = at(16, 30)
        self.scan()
        self.assertEqual(Notification.objects.get().trigger_at, at(16, 30))
        uses.release_use(self.usage.pk, account_id=self.owner.pk)
        self.clock = at(16, 45)
        self.scan()
        self.assertEqual(self.count("ADMIN_OVERDUE"), 0)

    def test_parallel_scans_and_restart_backfill_are_idempotent(self):
        self.reservation()
        self.clock = at(16, 15)
        gate = Barrier(5)
        def worker():
            close_old_connections()
            try:
                gate.wait(timeout=10)
                notifications.scan_reminders()
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(lambda _: worker(), range(5)))
        call_command("scan_reservation_starts", once=True)
        call_command("scan_reservation_starts", once=True)
        self.assertEqual(Notification.objects.count(), 3)
        with patch("devices.management.commands.scan_reservation_starts.sleep", side_effect=KeyboardInterrupt):
            call_command("scan_reservation_starts")
        self.assertEqual(Notification.objects.count(), 3)

    def test_once_from_empty_notifications_creates_owner_and_delayed_admin(self):
        self.clock = at(16, 15)
        self.assertFalse(Notification.objects.exists())
        call_command("scan_reservation_starts", once=True)
        self.assertEqual(set(Notification.objects.values_list("recipient_id", "kind", "trigger_at")), {
            (self.owner.pk, "USE_OVERDUE", at(16)), (self.admin.pk, "ADMIN_OVERDUE", at(16, 15)),
        })

    def test_first_continuous_scan_from_empty_creates_blocked_recipients(self):
        self.reservation()
        self.clock = at(16, 10)
        self.assertFalse(Notification.objects.exists())
        with patch("devices.management.commands.scan_reservation_starts.sleep", side_effect=KeyboardInterrupt):
            call_command("scan_reservation_starts")
        self.assertEqual(set(Notification.objects.values_list("recipient_id", "kind", "trigger_at")), {
            (self.owner.pk, "USE_OVERDUE", at(16)),
            (self.next.pk, "RESERVATION_BLOCKED", at(16, 10)),
            (self.admin.pk, "ADMIN_BLOCKED", at(16, 10)),
        })

    def test_downtime_over_entire_reservation_command_backfills_linked_notices_and_dedupes(self):
        reservation = self.reservation()
        self.clock = at(16, 40)
        self.assertFalse(Notification.objects.exists())
        call_command("scan_reservation_starts", once=True)
        reservation.refresh_from_db()
        self.assertEqual(reservation.status, "UNABLE_TO_START")
        expected = {
            (self.owner.pk, "USE_OVERDUE", at(16)),
            (self.next.pk, "RESERVATION_BLOCKED", at(16, 10)),
            (self.admin.pk, "ADMIN_BLOCKED", at(16, 10)),
            (self.admin.pk, "ADMIN_OVERDUE", at(16, 15)),
        }
        self.assertEqual(set(Notification.objects.values_list("recipient_id", "kind", "trigger_at")), expected)
        item = Notification.objects.get(kind="ADMIN_BLOCKED")
        self.assertEqual(item.reservation_id, reservation.pk)
        detail = notifications.notification_data(item, self.clock, detail=True)
        self.assertEqual(detail["current_record"]["reservation"]["status"], "UNABLE_TO_START")
        first = list(Notification.objects.values())
        call_command("scan_reservation_starts", once=True)
        with patch("devices.management.commands.scan_reservation_starts.sleep", side_effect=KeyboardInterrupt):
            call_command("scan_reservation_starts")
        self.assertEqual(list(Notification.objects.values()), first)

    def test_ended_confirmed_reservation_backfill_requires_provable_owner_cause(self):
        confirmed = self.reservation()
        unrelated = self.reservation(status="UNABLE_TO_START", start_reasons=[{
            "code": "USE_NOT_RELEASED", "contact_user_id": self.admin.pk,
        }])
        cancelled = self.reservation(status="CLOSED", start_reasons=[{
            "code": "USE_NOT_RELEASED", "contact_user_id": self.owner.pk,
        }])
        self.clock = at(16, 40)
        notifications.scan_reminders()
        self.assertEqual(Notification.objects.get(kind="RESERVATION_BLOCKED").reservation_id, confirmed.pk)
        self.assertEqual(Notification.objects.get(kind="ADMIN_BLOCKED").reservation_id, confirmed.pk)
        self.assertFalse(Notification.objects.filter(reservation_id__in=[unrelated.pk, cancelled.pk]).exists())
        self.assertEqual(self.count("ADMIN_OVERDUE"), 1)

    def test_locked_unrelated_admin_does_not_delay_assigned_recipient(self):
        self.reservation()
        self.clock = at(16, 10)
        acquired, release = Event(), Event()
        def hold():
            close_old_connections()
            try:
                with transaction.atomic():
                    get_user_model().objects.select_for_update(no_key=True).get(pk=self.fallback.pk)
                    acquired.set()
                    release.wait(10)
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=1) as pool:
            holder = pool.submit(hold)
            self.assertTrue(acquired.wait(10))
            try:
                notifications.scan_reminders()
                self.assertEqual(set(Notification.objects.values_list("recipient_id", "kind")), {
                    (self.owner.pk, "USE_OVERDUE"), (self.next.pk, "RESERVATION_BLOCKED"),
                    (self.admin.pk, "ADMIN_BLOCKED"),
                })
            finally:
                release.set()
            holder.result(timeout=10)

    def test_list_batches_repeated_owner_contacts_with_constant_query_count(self):
        contact = GroupContact.objects.create(user=self.owner, value="batch-visible", visible_to_group=True)
        self.scan()
        client, headers = self.client_for(self.owner)
        with CaptureQueriesContext(connection) as first_queries:
            first = client.get("/api/notifications/", headers=headers)
        self.assertEqual(first.status_code, 200)
        for index in range(40):
            Notification.objects.create(recipient=self.owner, device=self.card, usage=self.usage,
                                        kind="USE_OVERDUE", event_key=f"batch-{index}",
                                        trigger_at=at(16), created_at=at(16))
        with CaptureQueriesContext(connection) as many_queries:
            many = client.get("/api/notifications/", headers=headers)
        self.assertEqual(len(first_queries), len(many_queries))
        self.assertEqual(len(many.json()["notifications"]), 41)
        self.assertTrue(all(item["contact"]["value"] == "batch-visible" for item in many.json()["notifications"]))
        self.assertEqual(sum('FROM "devices_groupcontact"' in query["sql"] for query in many_queries), 1)
        contact.visible_to_group = False
        contact.save(update_fields=["visible_to_group"])
        withdrawn = client.get("/api/notifications/", headers=headers)
        self.assertTrue(all(item["contact"]["value"] is None for item in withdrawn.json()["notifications"]))
        self.assertNotContains(withdrawn, "batch-visible")

    def test_locked_gpu_account_or_record_skips_card_then_rechecks_current_facts(self):
        other = self.user("unlocked-owner", self.member_role)
        second = self.device("unlocked", administrator=self.admin)
        DeviceUse.objects.create(device=second, user=other, start_at=at(14), end_at=at(16))
        for model, pk in ((Device, self.card.pk), (get_user_model(), self.owner.pk), (DeviceUse, self.usage.pk)):
            with self.subTest(model=model.__name__):
                Notification.objects.all().delete()
                acquired, release = Event(), Event()
                def hold():
                    close_old_connections()
                    try:
                        with transaction.atomic():
                            model.objects.select_for_update(no_key=True).get(pk=pk)
                            acquired.set()
                            release.wait(10)
                    finally:
                        close_old_connections()
                thread = Thread(target=hold)
                thread.start()
                self.assertTrue(acquired.wait(10))
                try:
                    notifications.scan_reminders()
                    self.assertFalse(Notification.objects.filter(device=self.card).exists())
                    self.assertEqual(Notification.objects.filter(device=second).count(), 1)
                finally:
                    release.set()
                    thread.join(10)
                notifications.scan_reminders()
                self.assertEqual(Notification.objects.filter(device=self.card).count(), 1)

    def test_failed_notification_write_rolls_back_whole_card_and_retry_is_safe(self):
        self.reservation()
        self.clock = at(16, 10)
        create = Notification.objects.get_or_create
        def fail_admin(**kwargs):
            if kwargs["defaults"]["kind"] == "ADMIN_BLOCKED":
                raise RuntimeError("simulated write failure")
            return create(**kwargs)
        with patch("devices.notifications.Notification.objects.get_or_create", side_effect=fail_admin):
            with self.assertRaises(RuntimeError):
                notifications.scan_reminders()
        self.assertEqual(Notification.objects.count(), 0)
        self.scan()
        self.assertEqual(Notification.objects.count(), 3)

    def test_real_release_and_extension_transactions_race_scan_and_rescan_latest_facts(self):
        for mode in ("release", "extend"):
            with self.subTest(mode=mode):
                card = self.device(f"race-{mode}", administrator=self.admin)
                usage = DeviceUse.objects.create(device=card, user=self.owner, start_at=at(14), end_at=at(16))
                written, commit = Event(), Event()
                def mutate():
                    close_old_connections()
                    try:
                        with transaction.atomic():
                            Device.objects.select_for_update(no_key=True).get(pk=card.pk)
                            if mode == "release":
                                uses.release_use(usage.pk, account_id=self.owner.pk)
                            else:
                                status, result = uses.extend_use(
                                    usage.pk, account_id=self.owner.pk, received_at=at(15, 59), payload={
                                        "request_id": str(uuid4()), "expected_end_at": at(16).isoformat(),
                                        "duration_minutes": "30",
                                    },
                                )
                                self.assertEqual(status, 200, result)
                            written.set()
                            if not commit.wait(10):
                                raise TimeoutError("scan did not release writer")
                    finally:
                        close_old_connections()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    writer = pool.submit(mutate)
                    self.assertTrue(written.wait(10))
                    try:
                        notifications.scan_reminders()
                        self.assertFalse(Notification.objects.filter(usage=usage).exists())
                    finally:
                        commit.set()
                    writer.result(timeout=10)
                notifications.scan_reminders()
                self.assertFalse(Notification.objects.filter(usage=usage).exists())
                usage.refresh_from_db()
                self.assertEqual(usage.end_at, at(16, 30) if mode == "extend" else at(16))
                self.assertEqual(usage.released_at, at(16) if mode == "release" else None)

    def test_supported_datetime_upper_bound_does_not_overflow_admin_delay(self):
        self.usage.end_at = datetime.max.replace(tzinfo=UTC) - timedelta(minutes=1)
        self.usage.save(update_fields=["end_at"])
        self.clock = datetime.max.replace(tzinfo=UTC)
        notifications.scan_reminders()
        self.assertEqual(self.count("USE_OVERDUE"), 1)
        self.assertEqual(self.count("ADMIN_OVERDUE"), 0)
