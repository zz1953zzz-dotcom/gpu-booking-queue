"""在已迁移的隔离 PostgreSQL 库中提交夹具，经真实会话和浏览器验收查卡风险。"""

import os
import sys
import warnings
from argparse import ArgumentParser
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from getpass import GetPassWarning, getpass
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from browser_login import open_account
from browser_search import BEIJING, SEARCH_URL, search_form, set_filters, submit_search


MEMBER = "story11-member"
ADMIN = "story11-admin"
FIXTURE_MEMORY_GB = 2_147_483_647


def seed_committed_facts(fixture_db):
    if not fixture_db.startswith("gpu_story14_") or fixture_db == "gpu_story14_":
        raise SystemExit("--fixture-db 须为以 gpu_story14_ 开头的隔离 PostgreSQL 库名。")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    django.setup()
    from django.contrib.auth import get_user_model
    from django.db import connection, transaction

    from devices.models import ClaimHold, Device, DeviceIssue, DeviceUse, DeviceWait, GroupContact, Reservation, Server

    if connection.vendor != "postgresql" or connection.settings_dict["NAME"] != fixture_db:
        raise SystemExit("当前 PostgreSQL 连接配置与 --fixture-db 不匹配。")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database()")
        if cursor.fetchone()[0] != fixture_db:
            raise SystemExit("当前已连接的数据库与 --fixture-db 不匹配。")

    now = datetime.now(UTC).replace(second=0, microsecond=0)
    start = now + timedelta(minutes=30)
    split = start + timedelta(minutes=20)
    end = start + timedelta(minutes=30)
    marker = uuid4().hex[:10]
    with transaction.atomic():
        users = get_user_model().objects
        member = users.get(username=MEMBER)
        admin = users.get(username=ADMIN, is_active=True, groups__name="admin")
        current = users.create_user(f"risk-user-{marker}", email=f"private-{marker}@example.test")
        contact = f"private-contact-{marker}"
        GroupContact.objects.create(user=current, value=contact, visible_to_group=False)
        public_user = users.create_user(f"risk-public-{marker}")
        public_contact = f"@risk-public-{marker}"
        GroupContact.objects.create(user=public_user, value=public_contact, visible_to_group=True)

        # 每次使用独立标记，允许复跑并保存原夹具作为验收依据。
        server = Server.objects.create(name=f"risk-{marker}")
        cards = {
            gpu: Device.objects.create(server=server, gpu_identifier=gpu, model="A40", memory_gb=memory,
                                       administrator=admin if gpu == "GPU-A" else None)
            for gpu, memory in (("GPU-A", FIXTURE_MEMORY_GB), ("GPU-B", FIXTURE_MEMORY_GB - 1),
                                ("GPU-C", FIXTURE_MEMORY_GB - 1), ("GPU-D", FIXTURE_MEMORY_GB - 1))
        }
        busy = cards["GPU-A"]
        ClaimHold.objects.create(device=busy, user=member, start_at=start - timedelta(minutes=40), end_at=split,
                                 visible_at=now - timedelta(minutes=5), expires_at=now + timedelta(minutes=10))
        Reservation.objects.create(device=busy, user=member, start_at=split, end_at=split + timedelta(hours=2))
        Reservation.objects.create(device=cards["GPU-C"], user=member, start_at=split, end_at=split + timedelta(hours=2))
        DeviceIssue.objects.create(device=busy, kind=DeviceIssue.Kind.FAULT, start_at=now - timedelta(hours=1),
                                   detail="设备故障登记")
        DeviceWait.objects.bulk_create([
            DeviceWait(device=busy, user=member), DeviceWait(device=busy, user=current),
            DeviceWait(device=busy, user=admin, status=DeviceWait.Status.READY),
        ])
        estimate = start + timedelta(minutes=5)
        updated = now - timedelta(hours=2)
        DeviceUse.objects.create(device=busy, user=current, start_at=now - timedelta(hours=1),
                                 end_at=now - timedelta(minutes=5), estimated_end_at=estimate,
                                 estimate_updated_at=updated)
        DeviceUse.objects.create(device=cards["GPU-B"], user=public_user, start_at=now - timedelta(hours=1),
                                 end_at=now - timedelta(minutes=5))

    return cards, current, contact, start, split, end, estimate, updated, public_user, public_contact


def display_time(value):
    return value.astimezone(BEIJING).strftime("%Y/%m/%d %H:%M:%S")


def run(browser, base_url, password, fixture):
    cards, current, hidden, start, split, end, estimate, updated, public_user, public_contact = fixture
    with browser.new_context(timezone_id="America/Los_Angeles") as context:
        page = context.new_page()
        open_account(page, base_url, MEMBER, password)
        set_filters(page, str(FIXTURE_MEMORY_GB), "30", start.astimezone(BEIJING).strftime("%Y-%m-%dT%H:%M"))
        result = submit_search(page).json()
        fixture_ids = {device.pk for device in cards.values()}
        assert fixture_ids.intersection(card["id"] for card in result["matches"]) == {cards["GPU-A"].pk}

        match_group = page.get_by_role("region", name="匹配设备", exact=True)
        busy_card = match_group.locator(f'[data-device-id="{cards["GPU-A"].pk}"]')
        expect(busy_card.get_by_text("设备不可用", exact=True)).to_be_visible()
        expect(busy_card.get_by_text("2 人", exact=True)).to_be_visible()
        hold = busy_card.locator('[data-reason="HOLD_OVERLAP"]')
        expect(hold).to_be_hidden()
        busy_card.get_by_text("查看原因与时段（北京时间）", exact=True).click()
        expect(hold.get_by_text(f"{display_time(start)} – {display_time(split)}", exact=True)).to_be_visible()
        expect(hold.get_by_text(f"{display_time(start - timedelta(minutes=40))} – {display_time(split)}", exact=True)).to_be_visible()
        reservation = busy_card.locator('[data-reason="RESERVATION_OVERLAP"]')
        expect(reservation.get_by_text(f"{display_time(split)} – {display_time(end)}", exact=True)).to_be_visible()
        use = busy_card.locator('[data-reason="ESTIMATE_AFTER_START"]')
        expect(use.get_by_text(f"{current.username}（ID {current.pk}）", exact=True)).to_be_visible()
        expect(use.get_by_text(display_time(estimate), exact=True)).to_be_visible()
        expect(use.get_by_text(display_time(updated), exact=True)).to_be_visible()
        expect(use.get_by_text(f"{current.username} · 待确认", exact=True)).to_be_visible()
        expect(busy_card.get_by_text("确认时段已结束且未释放", exact=True)).to_be_visible()
        fault = busy_card.locator('[data-reason="FAULT"]')
        expect(fault.get_by_text(f"{ADMIN} · 待确认", exact=True)).to_be_visible()
        expect(fault.get_by_text("设备故障，恢复时间待确认", exact=True)).to_be_visible()
        expect(fault.get_by_text("设备故障登记", exact=True)).to_be_visible()
        assert hidden not in str(result) and current.email not in str(result)
        print("通过故事 1.4 页面路径：保留匹配卡，逐项呈现北京时间、等待数和联系方式")

        set_filters(page, str(FIXTURE_MEMORY_GB - 1), "30", start.astimezone(BEIJING).strftime("%Y-%m-%dT%H:%M"))
        result = submit_search(page).json()
        assert fixture_ids.intersection(card["id"] for card in result["matches"]) == fixture_ids
        for gpu, label in (("GPU-A", "设备不可用"), ("GPU-B", "信息需确认"),
                           ("GPU-C", "存在已登记冲突"), ("GPU-D", "未发现已登记冲突")):
            card = match_group.locator(f'[data-device-id="{cards[gpu].pk}"]')
            expect(card.get_by_text(label, exact=True)).to_be_visible()
        waiting_card = match_group.locator(f'[data-device-id="{cards["GPU-B"].pk}"]')
        waiting_card.get_by_text("查看原因与时段（北京时间）", exact=True).click()
        missing = waiting_card.locator('[data-reason="ESTIMATE_MISSING"]')
        expect(missing.get_by_text("当前使用者", exact=True)).to_be_visible()
        expect(missing.get_by_text(f"{public_user.username} · {public_contact}", exact=True)).to_be_visible()
        print("通过：四种卡顶状态可同时显示，预计结束缺失详情显示已授权联系值")

        for code, field in (("FAULT", "period"), ("FAULT", "overlap"), ("RESERVATION_OVERLAP", "contact")):
            invalid = deepcopy(result)
            matched = next(card for card in invalid["matches"] if card["id"] == cards["GPU-A"].pk)
            reason = next(reason for reason in matched["availability"]["reasons"] if reason["code"] == code)
            if field == "contact":
                reason[field] = {"user_id": public_user.pk, "name": public_user.username, "value": public_contact}
            else:
                del reason[field]
            page.route(SEARCH_URL, lambda route: route.fulfill(json=invalid), times=1)
            submit_search(page, retry=(code, field) != ("FAULT", "period"))
            expect(search_form(page).get_by_text("查卡结果读取失败，请重试", exact=True)).to_be_visible()
            expect(match_group).to_have_count(0)
        submit_search(page, retry=True)
        expect(busy_card.get_by_text("设备不可用", exact=True)).to_be_visible()
        print("通过：拒绝显示损坏的风险详情，重试读取真实记录")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:5173")
    parser.add_argument("--fixture-db", required=True, help="明确指定用于写入验收夹具的隔离 PostgreSQL 库名")
    args = parser.parse_args()
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            password = getpass(f"{MEMBER} 的验收密码：")
        except (EOFError, GetPassWarning) as failure:
            raise SystemExit("请在支持隐藏密码输入的终端运行浏览器验收。") from failure
    fixture = seed_committed_facts(args.fixture_db)
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        print(f"Chromium {browser.version}")
        run(browser, args.url.rstrip("/"), password, fixture)
