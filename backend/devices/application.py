from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID
import json

from django.conf import settings

from .search import (
    parse_memory,
    parse_start,
    positive_duration_digits,
)


APPLICATION_FIELDS = {"device_id", "min_memory_gb", "duration_minutes", "start_mode", "start_at", "request_id"}
CHANGE_FIELDS = (APPLICATION_FIELDS - {"start_mode"}) | {"version"}


class InvalidApplication(ValueError):
    def __init__(self, field_errors):
        super().__init__("请检查申请条件")
        self.field_errors = field_errors


def same_payload(left, right):
    # JSON booleans and numbers must not compare equal (Python's True == 1).
    return json.dumps(left, sort_keys=True, separators=(",", ":")) == json.dumps(
        right, sort_keys=True, separators=(",", ":"),
    )


@dataclass(frozen=True)
class Application:
    account_id: int
    device_id: int
    min_memory_gb: Decimal
    duration_minutes: int
    start_mode: str
    received_at: datetime
    start_at: datetime
    end_at: datetime
    request_id: UUID
    change_reservation_id: int | None = None


def valid_device_id(value):
    return type(value) is int and 1 <= value <= 9_223_372_036_854_775_807


def parse_request_id(value):
    if not isinstance(value, str):
        return None
    try:
        request_id = UUID(value)
    except ValueError:
        return None
    return request_id if str(request_id) == value.lower() else None


def normalize_application(payload, *, account_id, received_at, change_reservation_id=None, original_minimum=None):
    field_errors = {}

    device_id = payload.get("device_id")
    if not valid_device_id(device_id):
        field_errors["device_id"] = "设备编号须为有效的正整数"

    supplied_minimum = parse_memory(payload.get("min_memory_gb"))
    if supplied_minimum is None and (original_minimum is None or "min_memory_gb" in payload):
        field_errors["min_memory_gb"] = "最低总显存（GB）须为大于 0 的十进制数"
    memory = original_minimum if original_minimum is not None else supplied_minimum

    duration_digits = positive_duration_digits(payload.get("duration_minutes"))
    max_duration = settings.APPLICATION_MAX_DURATION_MINUTES
    changing = change_reservation_id is not None
    mode = "change" if changing else payload.get("start_mode")
    scheduled = mode == "scheduled" or changing
    if changing and not valid_device_id(payload.get("version")):
        field_errors["version"] = "请提供有效的预约版本"
    duration = int(duration_digits) if 0 < len(duration_digits) <= len(str(max_duration)) else None
    if duration is None or duration > max_duration:
        field_errors["duration_minutes"] = f"预计使用时长须为 1–{max_duration} 分钟的整数"
        if scheduled and duration_digits:
            field_errors["duration_minutes"] = "申请时长超限"

    request_id = None
    start = None
    if mode == "now" or scheduled:
        request_id = parse_request_id(payload.get("request_id"))
        if request_id is None:
            field_errors["request_id"] = "请提供有效的请求编号（UUID）"
    if mode == "now":
        start = received_at
        if "start_at" in payload:
            field_errors["start_at"] = "立即使用由服务端确定开始时间"
    elif scheduled:
        try:
            start = parse_start(payload.get("start_at"), received_at, preserve_offset=True)
        except ValueError as failure:
            field_errors["start_at"] = str(failure)
        if start is not None and start - received_at > settings.APPLICATION_ADVANCE_WINDOW:
            field_errors["start_at"] = "开始时间超出提前预约窗口"
    else:
        field_errors["start_mode"] = "请选择提前预约或立即使用"

    if field_errors:
        raise InvalidApplication(field_errors)

    try:
        end = start + timedelta(minutes=duration)
        end.astimezone(UTC)  # 核对结束时间可表示为 UTC，同时保留预约偏移。
    except OverflowError:
        raise InvalidApplication({"duration_minutes": "预计结束时间超出可申请的日期范围"}) from None

    return Application(
        account_id, device_id, memory, duration, mode, received_at, start, end, request_id, change_reservation_id,
    )
