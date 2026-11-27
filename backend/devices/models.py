from django.conf import settings
from django.db import models


class IntakeEntry(models.Model):
    """One durable order across ordinary applications and whole maintenance batches."""
    application = models.OneToOneField("ScheduledApplication", null=True, on_delete=models.CASCADE)
    created_at = models.DateTimeField()


class IntakePeriod(models.Model):
    entry = models.ForeignKey(IntakeEntry, on_delete=models.CASCADE, related_name="periods")
    device_id = models.PositiveBigIntegerField()
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()

    class Meta:
        indexes = [models.Index(fields=["device_id", "start_at"], name="intake_device_period")]


class MaintenancePlan(models.Model):
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField()
    current_version = models.PositiveBigIntegerField(default=1)
    issue = models.OneToOneField("DeviceIssue", null=True, on_delete=models.PROTECT)
    activation_result = models.JSONField(null=True)


class MaintenanceVersion(models.Model):
    plan = models.ForeignKey(MaintenancePlan, on_delete=models.PROTECT, related_name="versions")
    number = models.PositiveBigIntegerField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    original_payload = models.JSONField()
    created_at = models.DateTimeField()
    device = models.ForeignKey("Device", on_delete=models.PROTECT)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    reason = models.TextField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["plan", "number"], name="maintenance_version_number"),
            models.UniqueConstraint(fields=["author", "request_id"], name="maintenance_save_request"),
            models.CheckConstraint(condition=models.Q(end_at__gt=models.F("start_at")), name="maintenance_version_period"),
        ]


class MaintenanceAdjustment(models.Model):
    version = models.ForeignKey(MaintenanceVersion, on_delete=models.PROTECT, related_name="adjustments")
    reservation = models.ForeignKey("Reservation", on_delete=models.PROTECT)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    original_version = models.PositiveBigIntegerField()
    before = models.JSONField()
    after = models.JSONField()
    requires_confirmation = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["version", "reservation"], name="maintenance_adjustment_original")]


class MaintenanceDecision(models.Model):
    version = models.ForeignKey(MaintenanceVersion, on_delete=models.PROTECT, related_name="decisions")
    member = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    revision = models.PositiveBigIntegerField(default=0)
    decision = models.CharField(max_length=12, default="PENDING")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["version", "member"], name="maintenance_member_decision")]


class MaintenanceDecisionHistory(models.Model):
    decision = models.ForeignKey(MaintenanceDecision, on_delete=models.PROTECT, related_name="history")
    revision = models.PositiveBigIntegerField()
    value = models.CharField(max_length=12)
    created_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["decision", "revision"], name="maintenance_decision_revision")]


class MaintenanceFeedback(models.Model):
    version = models.ForeignKey(MaintenanceVersion, on_delete=models.PROTECT, related_name="feedback")
    checked_at = models.DateTimeField()
    kind = models.CharField(max_length=16)
    result = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["version"], condition=models.Q(kind="DUE"), name="maintenance_due_once")]


class MaintenanceActivation(models.Model):
    plan = models.ForeignKey(MaintenancePlan, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    expected_version = models.PositiveBigIntegerField()
    original_payload = models.JSONField()
    entry = models.OneToOneField(IntakeEntry, on_delete=models.PROTECT, related_name="maintenance")
    received_at = models.DateTimeField()
    deadline = models.DateTimeField()
    result = models.JSONField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["actor", "request_id"], name="maintenance_activation_request")]


class Server(models.Model):
    name = models.CharField(max_length=100, unique=True, db_collation="C")


class Device(models.Model):
    queue_generation = models.PositiveBigIntegerField(default=0)
    server = models.ForeignKey(Server, on_delete=models.PROTECT)
    gpu_identifier = models.CharField(max_length=100, db_collation="C")
    model = models.CharField(max_length=100, null=True, blank=True)
    memory_gb = models.PositiveIntegerField(null=True, blank=True)
    administrator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["server", "gpu_identifier"], name="unique_device_per_server"),
            models.CheckConstraint(
                condition=models.Q(memory_gb__isnull=True) | models.Q(memory_gb__gte=1),
                name="device_memory_positive_or_null",
            ),
        ]


class GroupContact(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    value = models.CharField(max_length=254, blank=True)
    visible_to_group = models.BooleanField(default=False)


class Reservation(models.Model):
    class Status(models.TextChoices):
        CONFIRMED = "CONFIRMED", "已确认"
        CLOSED = "CLOSED", "已结案"
        CANCELLED = "CANCELLED", "已取消"
        STARTED = "STARTED", "使用中"
        EXPIRED = "EXPIRED", "逾期"
        UNABLE_TO_START = "UNABLE_TO_START", "未能开始"

    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    status = models.CharField(max_length=16, choices=Status, default=Status.CONFIRMED)
    person_visible_to_group = models.BooleanField(default=False)
    version = models.PositiveBigIntegerField(default=1)
    started_at = models.DateTimeField(null=True, blank=True)
    min_memory_gb = models.TextField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_result = models.JSONField(null=True, blank=True)
    registration_deadline = models.DateTimeField(null=True, blank=True)
    recovery_at = models.DateTimeField(null=True, blank=True)
    start_decided_at = models.DateTimeField(null=True, blank=True)
    start_reasons = models.JSONField(default=list, blank=True)

    class Meta:
        indexes = [models.Index(fields=["device", "status", "start_at"], name="reservation_device_period")]
        constraints = [
            models.CheckConstraint(condition=models.Q(end_at__gt=models.F("start_at")), name="reservation_period_order"),
            models.CheckConstraint(
                condition=(models.Q(status="CANCELLED", cancelled_at__isnull=False, cancellation_result__isnull=False)
                           | (~models.Q(status="CANCELLED")
                              & models.Q(cancelled_at__isnull=True, cancellation_result__isnull=True))),
                name="reservation_cancellation_result",
            ),
        ]


class ReservationCancellationMatch(models.Model):
    reservation = models.OneToOneField(Reservation, on_delete=models.PROTECT)
    created_at = models.DateTimeField()


class ScheduledApplication(models.Model):
    class Mode(models.TextChoices):
        SCHEDULED = "scheduled", "提前预约"
        NOW = "now", "立即使用"
        CHANGE = "change", "修改预约"

    class Status(models.TextChoices):
        PROCESSING = "PROCESSING", "处理中"
        CONFIRMED = "CONFIRMED", "已确认"
        REJECTED = "REJECTED", "已拒绝"

    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    start_mode = models.CharField(max_length=9, choices=Mode, default=Mode.SCHEDULED)
    original_payload = models.JSONField()
    # An original device ID can refer to a device missing at confirmation time.
    device_id = models.PositiveBigIntegerField()
    sequence = models.PositiveBigIntegerField()
    received_at = models.DateTimeField()
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    status = models.CharField(max_length=16, choices=Status, default=Status.PROCESSING)
    reservation = models.OneToOneField(Reservation, null=True, blank=True, on_delete=models.PROTECT)
    change_reservation = models.ForeignKey(
        Reservation, null=True, blank=True, on_delete=models.PROTECT, related_name="change_receipts",
    )
    usage = models.OneToOneField("DeviceUse", null=True, blank=True, on_delete=models.PROTECT)
    decided_at = models.DateTimeField(null=True, blank=True)
    result = models.JSONField(null=True, blank=True)
    processing_owner = models.UUIDField(null=True, blank=True)
    processing_generation = models.PositiveBigIntegerField(default=0)
    recovery_started_at = models.DateTimeField(null=True, blank=True)
    recovery_deadline = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["account", "request_id"], name="scheduled_application_request"),
            models.UniqueConstraint(fields=["device_id", "sequence"], name="scheduled_application_sequence"),
            models.CheckConstraint(condition=models.Q(end_at__gt=models.F("start_at")),
                                   name="scheduled_application_period"),
            models.CheckConstraint(
                condition=models.Q(start_mode="change", change_reservation__isnull=False)
                | (~models.Q(start_mode="change") & models.Q(change_reservation__isnull=True)),
                name="scheduled_application_change_source",
            ),
            models.CheckConstraint(
                condition=(models.Q(status="PROCESSING", reservation__isnull=True, usage__isnull=True,
                                    decided_at__isnull=True, result__isnull=True)
                           | (models.Q(status="CONFIRMED", decided_at__isnull=False, result__isnull=False)
                              & (models.Q(start_mode="scheduled", reservation__isnull=False, usage__isnull=True)
                                 | models.Q(start_mode="now", reservation__isnull=True, usage__isnull=False)
                                 | models.Q(start_mode="change", reservation__isnull=True, usage__isnull=True)))
                           | models.Q(status="REJECTED", reservation__isnull=True, usage__isnull=True,
                                      decided_at__isnull=False, result__isnull=False)),
                name="scheduled_application_result",
            ),
        ]
        indexes = [
            models.Index(fields=["device_id", "sequence"], condition=models.Q(status="PROCESSING"),
                         name="scheduled_application_pending"),
        ]


class ApplicationRecoveryFence(models.Model):
    # Deliberately no FK: establishing the restart clock must not wait for an
    # orphan transaction holding the application row or its business locks.
    application_id = models.PositiveBigIntegerField(primary_key=True)
    started_at = models.DateTimeField()
    deadline = models.DateTimeField()
    decided_at = models.DateTimeField(null=True, blank=True)
    result = models.JSONField(null=True, blank=True)


class DeviceUse(models.Model):
    allocation = models.OneToOneField(
        "ClaimAllocation", null=True, blank=True, on_delete=models.PROTECT, related_name="usage",
    )
    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    initial_confirmed_end_at = models.DateTimeField(null=True, blank=True)
    estimated_end_at = models.DateTimeField(null=True, blank=True)
    estimate_updated_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    release_pending_verification = models.BooleanField(default=False)
    verification_version = models.PositiveBigIntegerField(default=0)
    release_verified_at = models.DateTimeField(null=True, blank=True)
    reservation = models.OneToOneField(
        Reservation, null=True, blank=True, on_delete=models.PROTECT, related_name="usage",
    )

    class Meta:
        indexes = [models.Index(fields=["device", "start_at"], condition=models.Q(released_at__isnull=True),
                                name="unreleased_device_use")]
        constraints = [
            models.CheckConstraint(condition=models.Q(end_at__gt=models.F("start_at")), name="device_use_period_order"),
            models.CheckConstraint(
                condition=models.Q(estimated_end_at__isnull=True) | models.Q(estimate_updated_at__isnull=False),
                name="device_use_estimate_timestamp",
            ),
            models.CheckConstraint(
                condition=models.Q(released_at__isnull=True) | models.Q(released_at__gte=models.F("start_at")),
                name="device_use_release_order",
            ),
        ]


class DeviceUseExtension(models.Model):
    usage = models.ForeignKey(DeviceUse, on_delete=models.PROTECT, related_name="extensions")
    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    expected_end_at = models.DateTimeField()
    duration_minutes = models.PositiveBigIntegerField()
    received_at = models.DateTimeField()
    decided_at = models.DateTimeField()
    result = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["account", "request_id"], name="device_use_extension_request"),
            models.CheckConstraint(condition=models.Q(duration_minutes__gt=0), name="device_use_extension_positive"),
        ]


class Notification(models.Model):
    class Kind(models.TextChoices):
        PROXY_RELEASE = "PROXY_RELEASE", "管理员代登记"
        FAULT = "FAULT", "设备故障"
        USE_OVERDUE = "USE_OVERDUE", "用卡到期"
        RESERVATION_BLOCKED = "RESERVATION_BLOCKED", "预约交接受阻"
        ADMIN_BLOCKED = "ADMIN_BLOCKED", "受阻预约核对"
        ADMIN_OVERDUE = "ADMIN_OVERDUE", "到期未释放核实"

    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    usage = models.ForeignKey(DeviceUse, null=True, blank=True, on_delete=models.PROTECT)
    issue = models.ForeignKey("DeviceIssue", null=True, blank=True, on_delete=models.PROTECT)
    proxy_release = models.ForeignKey("ProxyRelease", null=True, blank=True, on_delete=models.PROTECT)
    reservation = models.ForeignKey(Reservation, null=True, blank=True, on_delete=models.PROTECT)
    kind = models.CharField(max_length=24, choices=Kind)
    trigger_at = models.DateTimeField()
    created_at = models.DateTimeField()
    # Identifies the immutable business fact, never a scan run or a contact snapshot.
    event_key = models.CharField(max_length=180)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["recipient", "event_key"], name="notification_recipient_event"),
            models.CheckConstraint(
                condition=(models.Q(issue__isnull=True, usage__isnull=False) & (
                    models.Q(kind__in=["RESERVATION_BLOCKED", "ADMIN_BLOCKED"], reservation__isnull=False)
                    | models.Q(kind__in=["USE_OVERDUE", "ADMIN_OVERDUE"], reservation__isnull=True)))
                | models.Q(kind="FAULT", issue__isnull=False, usage__isnull=True, reservation__isnull=True)
                | models.Q(kind="PROXY_RELEASE", proxy_release__isnull=False, usage__isnull=False, issue__isnull=True, reservation__isnull=True),
                name="notification_reservation_kind",
            ),
        ]
        indexes = [models.Index(fields=["recipient", "created_at"], name="notification_inbox")]


class DeviceUseReleaseMatch(models.Model):
    usage = models.OneToOneField(DeviceUse, on_delete=models.PROTECT, related_name="release_match")
    created_at = models.DateTimeField()
    ready_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ready_at__isnull=True) | models.Q(ready_at__gte=models.F("created_at")),
                name="device_use_release_match_ready_order",
            ),
        ]


class PendingAdminReminder(models.Model):
    """A triggered administrator event survives even when there is nobody to receive it."""
    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    usage = models.ForeignKey(DeviceUse, on_delete=models.PROTECT)
    reservation = models.ForeignKey(Reservation, null=True, blank=True, on_delete=models.PROTECT)
    kind = models.CharField(max_length=24, choices=Notification.Kind)
    event_key = models.CharField(max_length=180, unique=True)
    trigger_at = models.DateTimeField()
    recorded_at = models.DateTimeField()
    delivered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(kind="ADMIN_BLOCKED", reservation__isnull=False)
            | models.Q(kind="ADMIN_OVERDUE", reservation__isnull=True),
            name="pending_admin_reminder_kind",
        )]


class ReservationStartRequest(models.Model):
    class Status(models.TextChoices):
        PROCESSING = "PROCESSING", "处理中"
        CONFIRMED = "CONFIRMED", "已确认"
        REJECTED = "REJECTED", "已拒绝"

    reservation = models.ForeignKey(Reservation, on_delete=models.PROTECT, related_name="start_requests")
    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    original_payload = models.JSONField()
    registration_deadline = models.DateTimeField()
    received_at = models.DateTimeField()
    processing_deadline = models.DateTimeField()
    status = models.CharField(max_length=16, choices=Status, default=Status.PROCESSING)
    decided_at = models.DateTimeField(null=True, blank=True)
    result = models.JSONField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["account", "request_id"], name="reservation_start_request_id"),
            models.UniqueConstraint(
                fields=["reservation"], condition=models.Q(status="PROCESSING"), name="reservation_start_pending",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    received_at__lt=models.F("registration_deadline"),
                    processing_deadline__gt=models.F("received_at"),
                ),
                name="reservation_start_deadlines",
            ),
            models.CheckConstraint(
                condition=(models.Q(status="PROCESSING", decided_at__isnull=True, result__isnull=True)
                           | models.Q(
                               status__in=["CONFIRMED", "REJECTED"], decided_at__isnull=False, result__isnull=False,
                           )),
                name="reservation_start_result",
            ),
        ]


class ClaimHold(models.Model):
    class Status(models.TextChoices):
        READY = "READY", "待领取"
        PROCESSING = "PROCESSING", "领取处理中"
        CLOSED = "CLOSED", "已结案"

    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    visible_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    status = models.CharField(max_length=16, choices=Status, default=Status.READY)
    processing_started_at = models.DateTimeField(null=True, blank=True)
    processing_deadline_at = models.DateTimeField(null=True, blank=True)
    person_visible_to_group = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=["device", "status", "start_at"], name="claim_hold_device_period")]
        constraints = [
            models.CheckConstraint(condition=models.Q(end_at__gt=models.F("start_at")), name="claim_hold_period_order"),
            models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("visible_at")), name="claim_hold_window_order"),
            models.CheckConstraint(
                condition=~models.Q(status="PROCESSING") | models.Q(
                    processing_started_at__isnull=False,
                    processing_deadline_at__isnull=False,
                    processing_started_at__gte=models.F("visible_at"),
                    processing_started_at__lt=models.F("expires_at"),
                    processing_deadline_at__gt=models.F("processing_started_at"),
                ),
                name="claim_hold_processing_timestamps",
            ),
        ]


class DeviceIssue(models.Model):
    class Kind(models.TextChoices):
        MAINTENANCE = "MAINTENANCE", "维护"
        FAULT = "FAULT", "故障"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "已生效"
        INACTIVE = "INACTIVE", "未生效或已撤销"

    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    kind = models.CharField(max_length=16, choices=Kind, default=Kind.MAINTENANCE)
    status = models.CharField(max_length=16, choices=Status, default=Status.ACTIVE)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField(null=True, blank=True)
    recovered_at = models.DateTimeField(null=True, blank=True)
    detail = models.TextField(blank=True)
    reported_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="reported_device_issues")
    repaired_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="repaired_device_issues")
    repair_result = models.TextField(blank=True)
    queue_processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["device", "status", "start_at"], name="device_issue_period")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_at__isnull=False, end_at__gt=models.F("start_at"))
                | models.Q(kind="FAULT", end_at__isnull=True),
                name="device_issue_period_order",
            ),
        ]


class FaultRequest(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    target_issue = models.ForeignKey(DeviceIssue, null=True, blank=True, on_delete=models.PROTECT)
    original_payload = models.JSONField()
    http_status = models.PositiveSmallIntegerField()
    result = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["actor", "request_id"], name="fault_action_request")]


class DeviceWait(models.Model):
    effective_order = models.PositiveBigIntegerField(default=0)
    class Status(models.TextChoices):
        WAITING = "WAITING", "等待中"
        AFFECTED = "AFFECTED", "受影响"
        READY = "READY", "待领取"
        PROCESSING = "PROCESSING", "领取处理中"
        CLAIMED = "CLAIMED", "已领取"
        CLOSED = "CLOSED", "已结案"
        CANCELLED = "CANCELLED", "已取消"

    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    status = models.CharField(max_length=16, choices=Status, default=Status.WAITING)
    registered_at = models.DateTimeField(null=True, blank=True)
    sequence = models.PositiveBigIntegerField(null=True, blank=True)
    duration_minutes = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["device", "status"], name="device_wait_status")]


class WaitIssueImpact(models.Model):
    wait = models.ForeignKey(DeviceWait, on_delete=models.PROTECT, related_name="issue_impacts")
    issue = models.ForeignKey(DeviceIssue, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["wait", "issue"], name="wait_issue_impact_once")]


class WaitRequest(models.Model):
    """Immutable confirmation snapshot, separate from the wait's current state."""
    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    original_payload = models.JSONField()
    wait = models.OneToOneField(DeviceWait, null=True, blank=True, on_delete=models.PROTECT,
                               related_name="join_request")
    decided_at = models.DateTimeField()
    http_status = models.PositiveSmallIntegerField()
    result = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["account", "request_id"], name="wait_request_account_uuid"),
            models.CheckConstraint(
                condition=models.Q(http_status=201, wait__isnull=False)
                | models.Q(http_status=409, wait__isnull=True), name="wait_request_result_kind",
            ),
        ]


class MatchHandoff(models.Model):
    """候选快照及原来源发布结果；已发布的来源关联永久复用。"""
    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    release_event = models.OneToOneField(DeviceUseReleaseMatch, null=True, blank=True, on_delete=models.PROTECT)
    cancellation_event = models.OneToOneField(ReservationCancellationMatch, null=True, blank=True, on_delete=models.PROTECT)
    application_event = models.OneToOneField(ScheduledApplication, null=True, blank=True, on_delete=models.PROTECT)
    wait_cancellation_event = models.OneToOneField("WaitCancellation", null=True, blank=True, on_delete=models.PROTECT)
    candidate = models.ForeignKey(DeviceWait, null=True, blank=True, on_delete=models.PROTECT)
    checked_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveBigIntegerField(default=0)
    result = models.JSONField(default=dict)
    allocation = models.ForeignKey("ClaimAllocation", null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="handoffs")
    eligible_since = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=(
                models.Q(release_event__isnull=True, cancellation_event__isnull=True, application_event__isnull=True)
                | models.Q(release_event__isnull=True, cancellation_event__isnull=True, wait_cancellation_event__isnull=True)
                | models.Q(release_event__isnull=True, application_event__isnull=True, wait_cancellation_event__isnull=True)
                | models.Q(cancellation_event__isnull=True, application_event__isnull=True, wait_cancellation_event__isnull=True)),
                                   name="match_handoff_single_source"),
            models.UniqueConstraint(fields=["device"],
                                    condition=models.Q(release_event__isnull=True, cancellation_event__isnull=True,
                                                       application_event__isnull=True, wait_cancellation_event__isnull=True),
                                    name="match_handoff_scan_device"),
        ]


class WaitCancellation(models.Model):
    """Unique actual cancellation and durable post-commit matching source."""
    wait = models.OneToOneField(DeviceWait, on_delete=models.PROTECT, related_name="cancellation")
    cancelled_at = models.DateTimeField()


class WaitCancelRequest(models.Model):
    """Immutable account-scoped response, bound to its original round snapshot."""
    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    wait = models.ForeignKey(DeviceWait, on_delete=models.PROTECT)
    original_payload = models.JSONField()
    decided_at = models.DateTimeField(null=True, blank=True)
    http_status = models.PositiveSmallIntegerField()
    result = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["account", "request_id"], name="wait_cancel_account_uuid"),
            models.CheckConstraint(condition=models.Q(http_status__in=[200, 409]), name="wait_cancel_result_status"),
        ]


class ClaimAllocation(models.Model):
    """一次原子发布的领取机会；登记开始属于后续领取流程。"""
    wait = models.ForeignKey(DeviceWait, on_delete=models.PROTECT, related_name="allocations")
    hold = models.OneToOneField(ClaimHold, on_delete=models.PROTECT, related_name="allocation")
    visible_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    window_seconds = models.PositiveBigIntegerField()
    eligible_since = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True)
    received_at = models.DateTimeField(null=True, blank=True)
    processing_deadline = models.DateTimeField(null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=32, blank=True)
    result = models.JSONField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["wait"], condition=models.Q(active=True),
                                    name="claim_allocation_active_wait"),
            models.CheckConstraint(condition=models.Q(window_seconds__gt=0, expires_at__gt=models.F("visible_at")),
                                   name="claim_allocation_window"),
            models.CheckConstraint(condition=(models.Q(received_at__isnull=True, processing_deadline__isnull=True)
                | models.Q(received_at__isnull=False, processing_deadline__isnull=False,
                           received_at__gte=models.F("visible_at"), received_at__lt=models.F("expires_at"),
                           processing_deadline__gt=models.F("received_at"))), name="claim_allocation_processing"),
            models.CheckConstraint(condition=(models.Q(active=True, decided_at__isnull=True, result__isnull=True, outcome="")
                | models.Q(active=False, outcome="LEGACY_CLOSED", decided_at__isnull=True, result__isnull=False,
                           received_at__isnull=True, processing_deadline__isnull=True)
                | (models.Q(active=False, decided_at__isnull=False, result__isnull=False)
                   & ~models.Q(outcome__in=["", "LEGACY_CLOSED"]))),
                                   name="claim_allocation_result"),
        ]


class ClaimConflictSuppression(models.Model):
    """Causal conflict and real handoff opportunity, independent of scan/hold IDs."""
    wait = models.ForeignKey(DeviceWait, on_delete=models.PROTECT, related_name="claim_suppressions")
    created_at = models.DateTimeField()
    opportunity_key = models.JSONField()
    conflicts = models.JSONField()


class ClaimNotification(models.Model):
    """领取通知直接关联分配，不伪造用卡记录。"""
    allocation = models.OneToOneField(ClaimAllocation, on_delete=models.PROTECT, related_name="notification")
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    visible_at = models.DateTimeField()

class ReleaseVerification(models.Model):
    origin = models.CharField(max_length=20, default="EXPLICIT_MARK", choices=[("EXPLICIT_MARK", "EXPLICIT_MARK"), ("LEGACY_ADOPTED", "LEGACY_ADOPTED")])
    obstruction_from_at = models.DateTimeField()
    release_event = models.ForeignKey(DeviceUseReleaseMatch, null=True, on_delete=models.PROTECT)
    usage = models.ForeignKey(DeviceUse, on_delete=models.PROTECT, related_name="verifications")
    device = models.ForeignKey(Device, on_delete=models.PROTECT)
    version = models.PositiveBigIntegerField()
    marked_at = models.DateTimeField()
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="release_marks")
    reason = models.TextField()
    reservation_ids = models.JSONField(default=list)
    original_released_at = models.DateTimeField(null=True)
    completed_at = models.DateTimeField(null=True)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="release_verifications")
    evidence = models.TextField(blank=True)
    task_finished = models.BooleanField(null=True)
    gpu_free = models.BooleanField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["usage", "version"], name="release_verification_version")]


class ProxyRelease(models.Model):
    usage = models.OneToOneField(DeviceUse, on_delete=models.PROTECT, related_name="proxy_release")
    verification = models.ForeignKey(ReleaseVerification, on_delete=models.PROTECT)
    original_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="proxied_releases")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="performed_proxy_releases")
    evidence = models.TextField()
    released_at = models.DateTimeField()


class ReleaseVerificationRequest(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    usage = models.ForeignKey(DeviceUse, on_delete=models.PROTECT)
    operation = models.CharField(max_length=8)
    original_payload = models.JSONField()
    http_status = models.PositiveSmallIntegerField()
    result = models.JSONField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["actor", "request_id"], name="release_verification_request")]


class CoordinationPlan(models.Model):
    kind = models.CharField(max_length=16, choices=[("RESERVATION", "RESERVATION"), ("WAIT_ORDER", "WAIT_ORDER")])
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="coordination_created")
    coordinator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="coordination_assigned")
    coordinator_revision = models.PositiveBigIntegerField(default=1)
    current_version = models.PositiveBigIntegerField(default=1)
    applied_at = models.DateTimeField(null=True)


class CoordinationVersion(models.Model):
    plan = models.ForeignKey(CoordinationPlan, on_delete=models.PROTECT, related_name="versions")
    number = models.PositiveBigIntegerField()
    reason = models.TextField()
    before = models.JSONField()
    after = models.JSONField()
    affected_user_ids = models.JSONField()
    device = models.ForeignKey(Device, on_delete=models.PROTECT, null=True)
    queue_token = models.TextField(null=True)
    created_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["plan", "number"], name="coordination_version_number")]


class CoordinationDecision(models.Model):
    version = models.ForeignKey(CoordinationVersion, on_delete=models.PROTECT, related_name="decisions")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    decision = models.CharField(max_length=16, default="PENDING")
    revision = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["version", "user"], name="coordination_decision_user")]


class CoordinationDecisionHistory(models.Model):
    decision = models.ForeignKey(CoordinationDecision, on_delete=models.PROTECT, related_name="history")
    revision = models.PositiveBigIntegerField()
    value = models.CharField(max_length=16)
    created_at = models.DateTimeField()


class CoordinationRequest(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    plan = models.ForeignKey(CoordinationPlan, on_delete=models.PROTECT, null=True)
    operation = models.CharField(max_length=32)
    original_payload = models.JSONField()
    received_at = models.DateTimeField()
    deadline = models.DateTimeField(null=True)
    entry = models.OneToOneField(IntakeEntry, null=True, on_delete=models.PROTECT, related_name="coordination")
    http_status = models.PositiveSmallIntegerField(default=202)
    result = models.JSONField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["actor", "request_id"], name="coordination_actor_request")]


class CoordinationTransfer(models.Model):
    plan = models.ForeignKey(CoordinationPlan, on_delete=models.PROTECT, related_name="transfers")
    previous_id = models.PositiveBigIntegerField()
    coordinator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="coordination_transfers")
    revision = models.PositiveBigIntegerField()
    created_at = models.DateTimeField()
