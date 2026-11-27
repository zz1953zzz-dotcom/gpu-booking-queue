import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import connection

from .availability import build_availability
from .models import Device


MEMORY_PATTERN = re.compile(r"\+?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
DURATION_PATTERN = re.compile(r"\+?[0-9]+")
START_PATTERN = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ][0-9]{2}:[0-9]{2}"
    r"(?::[0-9]{2}(?:[.,][0-9]{1,6})?)?(?:Z|[+-](?:[01][0-9]|2[0-3])(?::?[0-5][0-9])?)"
)
NOTICE_MESSAGES = {
    "NO_DEVICES": "暂无已登记 GPU，请联系管理员",
    "NO_MEMORY_MATCH": "未找到总显存满足要求的已登记 GPU，请修改筛选条件",
    "DURATION_LIMIT": "预计使用时长超出申请限制",
    "ADVANCE_WINDOW": "开始时间超出提前预约窗口",
}


class InvalidSearch(ValueError):
    def __init__(self, field_errors):
        super().__init__("请检查查询条件")
        self.field_errors = field_errors


def parse_memory(value):
    if isinstance(value, str) and MEMORY_PATTERN.fullmatch(value):
        memory = Decimal(value)
        if memory > 0:
            return memory
    return None


def positive_duration_digits(value):
    if isinstance(value, str) and DURATION_PATTERN.fullmatch(value):
        return value.lstrip("+0")
    return ""


def parse_start(value, earliest, *, preserve_offset=False):
    if not isinstance(value, str) or not START_PATTERN.fullmatch(value):
        raise ValueError("请输入带时区的完整开始时间")
    try:
        start = datetime.fromisoformat(value)
        start_utc = start.astimezone(UTC)
    except ValueError:
        raise ValueError("请输入带时区的完整开始时间") from None
    except OverflowError:
        raise ValueError("开始时间超出可查询的日期范围") from None
    if start_utc < earliest:
        raise ValueError("请重新选择开始时间")
    return start if preserve_offset else start_utc


def now():
    # As the first SELECT in the search transaction, use the database clock in its snapshot.
    with connection.cursor() as cursor:
        cursor.execute("SELECT clock_timestamp()")
        return cursor.fetchone()[0]


def search_devices(params, serialize):
    queried_at = now()
    field_errors = {}

    memory = parse_memory(params.get("min_memory_gb"))
    if memory is None:
        field_errors["min_memory_gb"] = "最低总显存（GB）须为大于 0 的十进制数"

    duration = None
    duration_digits = positive_duration_digits(params.get("duration_minutes"))
    if not duration_digits:
        field_errors["duration_minutes"] = "预计使用时长（分钟）须为大于 0 的整数"
    elif len(duration_digits) > 10:  # No supported datetime interval spans 10 billion minutes.
        field_errors["duration_minutes"] = "预计结束时间超出可查询的日期范围"
    else:
        duration = int(duration_digits)

    mode = params.get("start_mode")
    start = None
    if mode == "now":
        start = queried_at
    elif mode == "scheduled":
        try:
            start = parse_start(params.get("start_at", ""), queried_at)
        except ValueError as failure:
            field_errors["start_at"] = str(failure)
    else:
        field_errors["start_mode"] = "请选择立即开始或指定开始"

    if start is not None and duration is not None:
        try:
            end = start + timedelta(minutes=duration)
        except OverflowError:
            field_errors["duration_minutes"] = "预计结束时间超出可查询的日期范围"
    if field_errors:
        raise InvalidSearch(field_errors)

    candidates, missing_memory = [], []
    has_known_memory = False
    devices = Device.objects.select_related("server").order_by("server__name", "gpu_identifier")
    for device in devices:
        if device.memory_gb is None:
            missing_memory.append(serialize(device))
        else:
            has_known_memory = True
            if device.memory_gb >= memory:
                candidates.append(device)

    availability = build_availability(candidates, queried_at=queried_at, start=start, end=end)
    matches = [{**serialize(device), "availability": availability[device.pk]} for device in candidates]

    codes = []
    if not has_known_memory and not missing_memory:
        codes.append("NO_DEVICES")
    if has_known_memory and not matches:
        codes.append("NO_MEMORY_MATCH")
    if duration > settings.APPLICATION_MAX_DURATION_MINUTES:
        codes.append("DURATION_LIMIT")
    if start - queried_at > settings.APPLICATION_ADVANCE_WINDOW:
        codes.append("ADVANCE_WINDOW")

    return {
        "queried_at": queried_at.isoformat(),
        "start_at": start.isoformat(),
        "end_at": end.isoformat(),
        "matches": matches,
        "missing_memory": missing_memory,
        "notices": [{"code": code, "message": NOTICE_MESSAGES[code]} for code in codes],
    }
