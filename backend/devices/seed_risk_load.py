"""Prepare the committed NFR-003 dataset in an empty, named PostgreSQL database."""

import json
import os
import platform
from argparse import ArgumentParser
from datetime import UTC, datetime, timedelta
from getpass import getpass
from pathlib import Path
from zoneinfo import ZoneInfo


MEMORY_GB = (48, 32, 24, 16, 24, 16, 16, 24, 8, 8, 16, 16, 16, 16, 24, 16)
BEIJING = ZoneInfo("Asia/Shanghai")
EXPECTED_MESSAGES = {
    "MAINTENANCE": "设备维护",
    "FAULT": "设备故障，恢复时间待确认",
    "RESERVATION_OVERLAP": "与已确认预约重叠",
    "HOLD_OVERLAP": "与有效领取预留重叠",
    "CONFIRMED_END_UNRELEASED": "确认时段已结束且未释放",
    "ESTIMATE_AFTER_START": "预计结束晚于查询开始",
}


def query_cases(devices, anchor):
    def at(minutes):
        return anchor + timedelta(minutes=minutes)

    def reason(code, start=None, end=None):
        overlap = None if start is None else {"start_at": at(start).isoformat(), "end_at": at(end).isoformat()}
        return {"code": code, "message": EXPECTED_MESSAGES[code], "overlap": overlap}

    def card(index, status, *reasons, waiting=0):
        return {"device_id": devices[index].pk, "status": status, "waiting_count": waiting, "reasons": reasons}

    def scenario(name, start, duration, memory, *checks):
        return {
            "name": name,
            "start_at": at(start).astimezone(BEIJING).isoformat(timespec="minutes")[:16],
            "duration_minutes": str(duration),
            "min_memory_gb": str(memory),
            "expected_ids": [device.pk for device in devices if device.memory_gb >= memory],
            "spot_checks": checks,
        }

    return [
        scenario("maintenance_and_other_reasons", 0, 120, 24,
                 card(0, "UNAVAILABLE", reason("MAINTENANCE", 60, 120), reason("RESERVATION_OVERLAP", 30, 60),
                      reason("ESTIMATE_AFTER_START")),
                 card(1, "CONFLICT", reason("HOLD_OVERLAP", 0, 20), reason("RESERVATION_OVERLAP", 20, 100), waiting=2),
                 card(2, "NEEDS_CONFIRMATION", reason("CONFIRMED_END_UNRELEASED"), reason("ESTIMATE_AFTER_START"))),
        scenario("partial_overlaps", 10, 40, 32,
                 card(0, "CONFLICT", reason("RESERVATION_OVERLAP", 30, 50), reason("ESTIMATE_AFTER_START")),
                 card(1, "CONFLICT", reason("HOLD_OVERLAP", 10, 20), reason("RESERVATION_OVERLAP", 20, 50), waiting=2)),
        scenario("decimal_threshold_and_fault", 30, 60, 15.5,
                 card(3, "UNAVAILABLE", reason("FAULT", 30, 90))),
        scenario("no_known_conflict", 130, 30, 48,
                 card(0, "NO_KNOWN_CONFLICT")),
        scenario("unreleased_after_estimate", 30, 90, 24,
                 card(2, "NEEDS_CONFIRMATION", reason("CONFIRMED_END_UNRELEASED")),
                 card(4, "NO_KNOWN_CONFLICT")),
    ]


def seed(args, password):
    import django
    from django.contrib.auth import get_user_model
    from django.contrib.auth.hashers import make_password
    from django.contrib.auth.models import Group
    from django.db import connection, transaction
    from django.utils.timezone import now

    from .models import ClaimHold, Device, DeviceIssue, DeviceUse, DeviceWait, GroupContact, Reservation, Server

    user_model = get_user_model()
    if connection.vendor != "postgresql" or not args.database.startswith("gpu_story14_"):
        raise ValueError("请指定 gpu_story14_ 开头的隔离 PostgreSQL 数据库")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_database(), current_setting('server_version'), "
            "current_setting('shared_buffers'), current_setting('max_connections'), "
            "current_setting('work_mem'), current_setting('transaction_isolation')"
        )
        name, version, buffers, max_connections, work_mem, isolation = cursor.fetchone()
    if name != args.database or user_model.objects.exists() or Device.objects.exists() or Server.objects.exists():
        raise ValueError("连接必须指向指定的空白隔离数据库")

    created_at = now().replace(microsecond=0)
    anchor = created_at.replace(second=0) + timedelta(hours=2)

    def at(minutes):
        return anchor + timedelta(minutes=minutes)

    with transaction.atomic():
        member = Group.objects.create(name="member")
        admin = Group.objects.create(name="admin")
        password_hash = make_password(password)
        users = user_model.objects.bulk_create([
            user_model(username=f"story14-load-{number + 1:02}", password=password_hash)
            for number in range(30)
        ])
        member.user_set.add(*users)
        admin.user_set.add(users[29])
        GroupContact.objects.bulk_create([
            GroupContact(user=users[10], value="用卡测试联系点", visible_to_group=True),
            GroupContact(user=users[29], value="设备测试联系点", visible_to_group=True),
        ])
        servers = Server.objects.bulk_create([Server(name=f"load-server-{i + 1}") for i in range(4)])
        devices = Device.objects.bulk_create([
            Device(server=servers[i // 4], gpu_identifier=f"GPU-{i + 1:02}", model="压测 GPU",
                   memory_gb=memory, administrator=users[29])
            for i, memory in enumerate(MEMORY_GB)
        ])
        Reservation.objects.bulk_create([
            Reservation(device=devices[0], user=users[11], start_at=at(30), end_at=at(60),
                        person_visible_to_group=True),
            Reservation(device=devices[1], user=users[12], start_at=at(20), end_at=at(100),
                        person_visible_to_group=True),
        ] + [
            Reservation(device=devices[i % 16], user=users[i % 29],
                        start_at=at(-24000 - i * 60), end_at=at(-23970 - i * 60))
            for i in range(598)
        ])
        DeviceUse.objects.bulk_create([
            DeviceUse(device=devices[0], user=users[10], start_at=created_at - timedelta(hours=1),
                      end_at=at(0), estimated_end_at=at(20), estimate_updated_at=created_at - timedelta(minutes=15)),
            DeviceUse(device=devices[2], user=users[13], start_at=created_at - timedelta(hours=1),
                      end_at=created_at - timedelta(minutes=5), estimated_end_at=at(15),
                      estimate_updated_at=created_at - timedelta(minutes=15)),
        ] + [
            DeviceUse(device=devices[i % 16], user=users[i % 29],
                      start_at=at(-60000 - i * 60), end_at=at(-59970 - i * 60), released_at=at(-59970 - i * 60))
            for i in range(398)
        ])
        ClaimHold.objects.create(device=devices[1], user=users[14], start_at=created_at, end_at=at(20),
                                 visible_at=created_at, expires_at=created_at + timedelta(minutes=10),
                                 person_visible_to_group=True)
        DeviceIssue.objects.bulk_create([
            DeviceIssue(device=devices[0], start_at=at(60), end_at=at(120), detail="维护压测案例"),
            DeviceIssue(device=devices[3], kind=DeviceIssue.Kind.FAULT,
                        start_at=created_at - timedelta(minutes=15), detail="故障压测案例"),
        ])
        DeviceWait.objects.bulk_create([
            DeviceWait(device=devices[1], user=users[14], status=DeviceWait.Status.READY),
            DeviceWait(device=devices[1], user=users[15]),
            DeviceWait(device=devices[1], user=users[16]),
        ] + [
            DeviceWait(device=devices[(i % 11) + 5], user=users[person])
            for i, person in enumerate((*range(14), 17, 18, 19))
        ])

        payload = {
            "environment": {
                "os": platform.platform(),
                "processor": os.getenv("PROCESSOR_IDENTIFIER") or platform.processor(),
                "logical_processors": os.cpu_count(),
                "cpu_model": args.cpu_model,
                "physical_memory_gib": args.memory_gib,
                "python": platform.python_version(),
                "django": django.get_version(),
                "frontend": args.frontend,
                "backend": args.backend,
                "postgresql": {"version": version, "shared_buffers": buffers, "max_connections": max_connections,
                               "work_mem": work_mem, "default_isolation": isolation},
            },
            "seeded_at": created_at.astimezone(UTC).isoformat(),
            "hold_expires_at": (created_at + timedelta(minutes=10)).isoformat(),
            "data_counts": {
                "accounts": user_model.objects.count(), "servers": Server.objects.count(),
                "gpus": Device.objects.count(), "reservations": Reservation.objects.count(),
                "device_uses": DeviceUse.objects.count(), "waiting_records": DeviceWait.objects.count(),
                "holds": ClaimHold.objects.count(), "device_issues": DeviceIssue.objects.count(),
            },
            "member_accounts": [user.username for user in users[:10]],
            "query_cases": query_cases(devices, anchor),
        }
        args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload["data_counts"], ensure_ascii=False))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cpu-model", default="")
    parser.add_argument("--memory-gib", type=float)
    parser.add_argument("--frontend", default="Vite preview")
    parser.add_argument("--backend", default="Django runserver")
    arguments = parser.parse_args()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    django.setup()
    test_password = os.getenv("STORY14_TEST_PASSWORD") or getpass("为隔离压测组员账号设置测试密码：")
    seed(arguments, test_password)
