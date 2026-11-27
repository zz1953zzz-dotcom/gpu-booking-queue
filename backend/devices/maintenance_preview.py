"""A hypothetical maintenance impact, computed without business writes or locks."""
import re
from datetime import UTC, datetime

from django.db import connection, transaction
from django.db.models import F

from . import search
from .availability import current_use_at, handoff_pending_at, optional_timestamp, period_data, person_data, valid_hold_at
from .models import ClaimHold, Device, DeviceUse, DeviceWait, Reservation


FIELDS = {"device_id", "start_at", "end_at", "reason", "adjustments"}
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)\Z")


class InvalidPreview(ValueError):
    def __init__(self, field, message):
        super().__init__("请检查预览条件")
        self.field_errors = {field: message}


def positive_id(value, field):
    if type(value) is not int or not 1 <= value <= 9_223_372_036_854_775_807:
        raise InvalidPreview(field, "请选择有效的正整数编号")
    return value


def period(payload, prefix=""):
    values = []
    for field in ("start_at", "end_at"):
        value = payload.get(field)
        try:
            if not isinstance(value, str) or not TIMESTAMP.fullmatch(value):
                raise ValueError()
            values.append(datetime.fromisoformat(value).astimezone(UTC))
        except (ValueError, OverflowError):
            raise InvalidPreview(prefix + field, "请输入带时区的有效时间") from None
    if values[1] <= values[0]:
        raise InvalidPreview(prefix + "end_at", "结束时间须晚于开始时间")
    return values


def validate(payload):
    if not isinstance(payload, dict) or payload.keys() - FIELDS:
        raise InvalidPreview("request", "包含不支持的字段")
    device_id = positive_id(payload.get("device_id"), "device_id")
    start, end = period(payload)
    reason = payload.get("reason")
    if not isinstance(reason, str):
        raise InvalidPreview("reason", "请填写维护原因")
    reason = reason.strip()
    try:
        reason.encode("utf-8")
    except UnicodeEncodeError:
        raise InvalidPreview("reason", "原因含无效字符") from None
    if not 1 <= len(reason) <= 1000 or "\x00" in reason:
        raise InvalidPreview("reason", "原因须为 1–1000 字符且不含 NUL")
    adjustments = payload.get("adjustments", [])
    if not isinstance(adjustments, list):
        raise InvalidPreview("adjustments", "拟调整须为列表")
    parsed, seen = [], set()
    for index, item in enumerate(adjustments):
        prefix = f"adjustments.{index}."
        if not isinstance(item, dict) or item.keys() - {"reservation_id", "device_id", "start_at", "end_at"}:
            raise InvalidPreview(prefix + "request", "拟调整包含不支持的字段")
        reservation_id = positive_id(item.get("reservation_id"), prefix + "reservation_id")
        if reservation_id in seen:
            raise InvalidPreview(prefix + "reservation_id", "同一预约不能重复拟调整")
        seen.add(reservation_id)
        destination = positive_id(item["device_id"], prefix + "device_id") if "device_id" in item else device_id
        after_start, after_end = period(item, prefix)
        parsed.append((reservation_id, destination, after_start, after_end))
    return device_id, start, end, reason, parsed


def record_data(record):
    return {"id": record.pk, "device_id": record.device_id, "person": person_data(record.user),
            **period_data(record.start_at, record.end_at)}


def use_data(record):
    return {**record_data(record), **{field: optional_timestamp(getattr(record, field)) for field in (
        "released_at", "estimated_end_at", "estimate_updated_at", "release_verified_at")},
        "release_pending_verification": record.release_pending_verification}


def compute(payload, device_data):
    device_id, start, end, reason, adjustments = validate(payload)
    # A nested atomic block cannot establish a fresh read-only RR snapshot. Refuse it.
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError("Maintenance preview requires a top-level transaction")
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        checked_at = search.now()
        device = Device.objects.select_related("server").get(pk=device_id)

        def overlaps(records, serializer=record_data):
            return [{**serializer(record), "overlap": period_data(max(start, record.start_at), min(end, record.end_at))}
                    for record in records.select_related("user").order_by("start_at", "pk")]

        reservations = overlaps(Reservation.objects.filter(
            device_id=device_id, status=Reservation.Status.CONFIRMED, start_at__lt=end, end_at__gt=start,
        ), lambda record: {**record_data(record), "version": record.version, "status": record.status})
        uses = overlaps(DeviceUse.objects.filter(
            current_use_at(checked_at), device_id=device_id, start_at__lt=end, end_at__gt=start,
        ), use_data)
        holds = overlaps(ClaimHold.objects.filter(
            valid_hold_at(checked_at), device_id=device_id, start_at__lt=end, end_at__gt=start,
        ).select_related("allocation"), lambda record: {
            **record_data(record), "status": record.status,
            **{field: optional_timestamp(getattr(record, field)) for field in (
                "visible_at", "expires_at", "processing_started_at", "processing_deadline_at")},
            "allocation_id": getattr(getattr(record, "allocation", None), "pk", None),
        })
        waits = [{"id": record.pk, "device_id": record.device_id, "person": person_data(record.user),
                  "status": record.status, "registered_at": optional_timestamp(record.registered_at),
                  "sequence": record.sequence, "duration_minutes": record.duration_minutes}
                 for record in DeviceWait.objects.filter(device_id=device_id, status=DeviceWait.Status.WAITING)
                 .select_related("user").order_by("effective_order", F("registered_at").asc(nulls_last=True),
                                                   F("sequence").asc(nulls_last=True), "pk")]
        changes = []
        originals = {record.pk: record for record in Reservation.objects.filter(
            pk__in=[row[0] for row in adjustments], device_id=device_id, status=Reservation.Status.CONFIRMED,
        ).select_related("user", "device__server")} if adjustments else {}
        destinations = {device_id: device}
        destinations.update({record.pk: record for record in Device.objects.filter(
            pk__in={row[1] for row in adjustments} - {device_id},
        ).select_related("server")})
        for index, (reservation_id, destination, after_start, after_end) in enumerate(adjustments):
            # Retain request order, including original-before-destination 404 priority.
            if reservation_id not in originals:
                raise Reservation.DoesNotExist(f"拟调整 {index + 1}（预约 {reservation_id}）：找不到本卡已确认预约")
            if destination not in destinations:
                raise Device.DoesNotExist()
            record = originals[reservation_id]
            after_device = destinations[destination]
            changes.append({"reservation_id": record.pk, "person": person_data(record.user),
                            "before": {"device": device_data(record.device), "version": record.version,
                                       **period_data(record.start_at, record.end_at)},
                            "after": {"device": device_data(after_device), **period_data(after_start, after_end)}})
        blockers = [{**use_data(record), "reasons": [
            *(["USE_NOT_RELEASED"] if record.released_at is None or record.released_at > checked_at else []),
            *(["RELEASE_PENDING_VERIFICATION"] if record.release_pending_verification else []),
        ]} for record in DeviceUse.objects.filter(handoff_pending_at(checked_at), device_id=device_id)
                    .select_related("user").order_by("start_at", "pk")]
        return {"server_time": checked_at.isoformat(), "preview_only": True, "device": device_data(device),
                "maintenance": {**period_data(start, end), "reason": reason}, "reservations": reservations,
                "uses": uses, "holds": holds, "waiting": waits, "adjustments": changes, "handoff_blockers": blockers}
