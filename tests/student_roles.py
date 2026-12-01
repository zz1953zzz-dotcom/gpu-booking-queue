"""Run the PRD classroom exercises against the built UI and a disposable PostgreSQL database."""
import json
import os
import re
import secrets
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
BEIJING = timezone(timedelta(hours=8))
DAY = "2026-12-31"
ROOM = "课堂演练服务器"
REASON = "模拟课堂更换风扇"


def run_exercise():
    sys.path.insert(0, str(ROOT / "tools"))
    from course import LOCAL, NO_WINDOW, prepare, run
    folder = LOCAL / ("student-roles-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    folder.mkdir()
    python, _, npm, pg, directory, env, started = prepare()
    try:
        env.update(PYTHONPATH=os.pathsep.join(map(str, (ROOT / "tests", ROOT / "frontend/tests"))),
                   COURSE_STUDENT_REPORT=str(folder), POSTGRES_TEST_DB="test_gpu_roles_" + uuid4().hex[:12])
        run([npm, "--prefix", ROOT / "frontend", "run", "build"], env=env)
        with (folder / "test.log").open("wb") as log:
            result = subprocess.run([python, ROOT / "backend/manage.py", "test", "student_roles.Classroom",
                                     "--noinput", "-v", "2"], env=env, cwd=ROOT, stdout=log, stderr=log)
        print(folder, flush=True)
        if result.returncode:
            print((folder / "test.log").read_text("utf8", errors="replace")[-2600:])
            raise SystemExit(result.returncode)
    finally:
        if started:
            run([pg, "-D", directory, "-m", "fast", "-w", "stop"], creationflags=NO_WINDOW)


if __name__ == "__main__":
    run_exercise()
else:
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.db import connection
    from django.test import LiveServerTestCase, override_settings
    from django.urls import path, re_path
    from django.views.static import serve
    from playwright.sync_api import expect, sync_playwright
    from browser_search import set_filters, submit_search
    from config.urls import urlpatterns as api_urls
    from devices.models import Device, DeviceUse, Reservation, Server

    DIST = ROOT / "frontend/dist"
    urlpatterns = [*api_urls, path("", serve, {"path": "index.html", "document_root": DIST}),
                   re_path(r"^(?P<path>(?:assets|fonts)/.+)$", serve, {"document_root": DIST})]

    def now():
        return datetime.now(BEIJING).isoformat(timespec="milliseconds")

    def at(h, m=0):
        return datetime.fromisoformat(f"{DAY}T{h:02d}:{m:02d}:00+08:00")

    def save(path, data):
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")

    def navigate(page, name):
        toggle = page.get_by_role("button", name="展开导航", exact=True)
        if toggle.is_visible() and toggle.get_attribute("aria-expanded") == "false":
            toggle.click()
        page.get_by_role("navigation", name="系统主导航", exact=True).locator(f'a[href="#/{name}"]').click()

    def card_for(page, name):
        return page.locator(".search-devices > li").filter(
            has=page.get_by_role("heading", name=f"{ROOM} · {name}", exact=True))

    def term(region, label):
        return region.locator("dt").filter(has_text=re.compile("^" + re.escape(label) + "$")).locator("xpath=following-sibling::dd[1]").inner_text().strip()

    def open_reasons(card, keyboard=False):
        summary = card.locator(".availability-details summary")
        if keyboard:
            summary.focus()
            summary.press("Enter")
        else:
            summary.click()
        expect(card.locator(".availability-reasons")).to_be_visible()

    def extract_answer(card):
        # Only visible display text drives the role's answer. The scoring fixture is separate.
        text = card.inner_text()
        if "存在已登记冲突" in text and "重叠时段" in text:
            times = re.findall(r"\d{2}:\d{2}:\d{2}", term(card, "重叠时段"))
            return {"判断": "已有登记冲突", "依据": "重叠 " + "–".join(t[:5] for t in times),
                    "下一步": "换卡或改时段", "visible_text": text}
        if "信息需确认" in text and "未填写，需联系确认" in text:
            until = re.search(r"(\d{2}:\d{2}):\d{2}", term(card, "确认用卡至"))
            person = term(card, "当前使用者").split("（")[0].strip()
            return {"判断": "未显示已登记时段重叠，准时开机须确认" if "重叠时段" not in text else "页面同时列有重叠",
                    "依据": f"占用确认至 {until[1]}；预计结束未填写", "下一步": "联系当前使用者 " + person,
                    "visible_text": text}
        return {"判断": "页面依据不足", "依据": "", "下一步": "", "visible_text": text}

    @override_settings(ROOT_URLCONF=__name__, STATIC_URL="/assets/", STATIC_ROOT=DIST / "assets", MEDIA_URL="/test-media/")
    class Classroom(LiveServerTestCase):
        def setUp(self):
            db = connection.settings_dict["TEST"]["NAME"]
            with connection.cursor() as c:
                c.execute("SELECT current_database()")
                self.assertEqual(c.fetchone()[0], db)
            self.assertTrue(db.startswith("test_gpu_roles_"))
            self.out = Path(os.environ["COURSE_STUDENT_REPORT"])
            self.password = secrets.token_urlsafe(22)
            for mod in ("search", "maintenance", "maintenance_views", "intake", "views", "reservations"):
                self.enterContext(patch(f"devices.{mod}.now", return_value=at(13)))

        def start_browser(self):
            pw = self.enterContext(sync_playwright())
            self.browser = self.enterContext(pw.chromium.launch())

        def account(self, name, role):
            user = get_user_model().objects.create_user(name, password=self.password)
            user.groups.add(Group.objects.get_or_create(name=role)[0])
            return user

        def open_user(self, name, width=1366):
            context = self.enterContext(self.browser.new_context(
                timezone_id="Asia/Shanghai", viewport={"width": width, "height": 840}))
            page = context.new_page()
            page.set_default_timeout(7000)
            page.goto(self.live_server_url)
            page.get_by_label("账号", exact=True).fill(name)
            page.get_by_label("密码", exact=True).fill(self.password)
            page.get_by_role("button", name="登录", exact=True).click()
            expect(page.get_by_role("heading", name="当前账号", exact=True)).to_be_visible()
            return page

        def query(self, page, start, duration):
            set_filters(page, "24", str(duration), f"{DAY}T{start}")
            return submit_search(page).json()

        def test_six_separate_member_views(self):
            server = Server.objects.create(name=ROOM)
            a, b = [Device.objects.create(server=server, gpu_identifier="GPU-" + k, memory_gb=24) for k in "AB"]
            owner = self.account("sim-reservation-owner", "member")
            holder = self.account("sim-current-user", "member")
            Reservation.objects.create(device=a, user=owner, start_at=at(14, 30), end_at=at(15, 30))
            DeviceUse.objects.create(device=b, user=holder, start_at=at(12), end_at=at(14))
            settings = [(1440, "列表", "AB", False), (1366, "卡片", "BA", False),
                        (1280, "列表", "AB", True), (390, "卡片", "BA", False),
                        (768, "列表", "BA", True), (1440, "卡片", "AB", True)]
            for i in range(1, 7):
                self.account(f"sim-p{i:02d}", "member")
            self.start_browser()
            rows = []
            for i, (width, view, order, key) in enumerate(settings, 1):
                name = f"sim-p{i:02d}"
                page = self.open_user(name, width)
                stamp, wall = now(), time.perf_counter()
                navigate(page, "search")
                payload = self.query(page, "14:00", 120)
                self.assertEqual([r["gpu_identifier"] for r in sorted(payload["matches"], key=lambda r:r["gpu_identifier"])],
                                 ["GPU-A", "GPU-B"])
                trigger = page.get_by_role("button", name=view, exact=True)
                trigger.press("Enter") if key else trigger.click()
                answers = {}
                for letter in order:
                    region = card_for(page, "GPU-" + letter)
                    advice = region.locator(".availability-next-step")
                    summary = advice.inner_text().strip() if advice.is_visible() else ""
                    open_reasons(region, key)
                    answers[letter] = extract_answer(region)
                    answers[letter]["card_hint_before_expansion"] = summary
                elapsed = round(time.perf_counter() - wall, 3)
                finished = now()
                aa, bb = answers["A"], answers["B"]
                correct = (aa["判断"] == "已有登记冲突" and aa["依据"] == "重叠 14:30–15:30" and aa["下一步"] == "换卡或改时段"
                           and bb["判断"] == "未显示已登记时段重叠，准时开机须确认" and "14:00" in bb["依据"]
                           and bb["下一步"] == "联系当前使用者 " + holder.username)
                rows.append({"role": name, "width": width, "view": view, "order": order, "keyboard_details": key,
                             "started": stamp, "finished": finished, "seconds": elapsed, "answers": answers,
                             "extra_help_events": [], "both_correct": correct})
                if i in (1, 4):
                    page.screenshot(path=str(self.out/f"{name}.jpg"), type="jpeg", quality=72, full_page=True)
                page.context.close()
            record = {"scope": "同一 Codex 脚本六次角色演练；六个账号、六个独立浏览器上下文。登录后从打开查卡至输出两题文字判断计时。",
                      "human_participants": 0, "business_day": DAY, "browser": self.browser.version, "fixture": [a.pk,b.pk],
                      "rows": rows, "both_correct": sum(r["both_correct"] for r in rows),
                      "within_120_seconds": sum(r["seconds"]<=120 for r in rows),
                      "script_help_events": sum(len(r["extra_help_events"]) for r in rows)}
            save(self.out/"SM-01.json",record)
            self.assertEqual(record["both_correct"], 6)

        def test_maintenance_from_admin_to_member(self):
            admin_id, member_id = "sim-maint-admin", "sim-maint-member"
            self.account(admin_id, "admin")
            self.account(member_id, "member")
            self.start_browser()
            stamp, wall = now(), time.perf_counter()
            admin = self.open_user(admin_id)
            member = self.open_user(member_id)
            navigate(admin, "devices")
            admin.get_by_role("button", name="新增设备", exact=True).click()
            form = admin.get_by_role("form", name="登记设备", exact=True)
            form.get_by_label("所属服务器", exact=True).fill(ROOM)
            form.get_by_label("GPU 标识", exact=True).fill("GPU-C")
            with admin.expect_response(lambda r:r.url.endswith("/api/devices/register/")) as pending:
                form.get_by_role("button", name="登记设备", exact=True).click()
            self.assertEqual(pending.value.status, 201)
            device = pending.value.json()["device"]["id"]
            details = admin.locator(f"#device-{device}")
            if not details.is_visible():
                close = admin.get_by_role("button",name="关闭新增设备")
                if close.is_visible():
                    close.click()
                admin.get_by_role("row").filter(has_text="GPU-C").get_by_role("button").click()
            details.get_by_role("button",name="补填设备资料").click()
            fill = admin.get_by_role("form",name="补填设备资料",exact=True)
            fill.get_by_label("型号",exact=True).fill("A40")
            fill.get_by_label("总显存（GB）",exact=True).fill("24")
            with admin.expect_response(lambda r:r.url.endswith(f"/api/devices/{device}/missing/")) as pending:
                fill.get_by_role("button",name="保存",exact=True).click()
            self.assertEqual(pending.value.status, 200)
            admin_record = pending.value.json()["device"]
            expect(details).to_contain_text("A40")
            navigate(member, "search")
            seen = self.query(member, "14:00", 120)["matches"][0]
            row = card_for(member,"GPU-C")
            expect(row).to_contain_text("A40")
            self.assertEqual(term(row,"总显存（GB）"), "24")
            fields = ["id","server","gpu_identifier","model","memory_gb"]
            self.assertEqual([seen[k] for k in fields],[admin_record[k] for k in fields])
            navigate(admin, "maintenance")
            panel = admin.get_by_role("region",name="计划维护协调",exact=True)
            with admin.expect_response(lambda response: response.url.endswith("/api/devices/") and response.request.method == "GET") as refreshed_devices:
                panel.get_by_role("button", name="刷新方案列表", exact=True).click()
            self.assertEqual(refreshed_devices.value.status, 200)
            panel.get_by_label("维护 GPU",exact=True).select_option(str(device))
            panel.get_by_label("维护开始（北京时间）",exact=True).fill(DAY+"T16:00")
            panel.get_by_label("维护结束（北京时间）",exact=True).fill(DAY+"T18:00")
            panel.get_by_label("维护原因",exact=True).fill(REASON)
            with admin.expect_response(lambda r:r.url.endswith("/api/maintenance/plans/") and r.request.method=="POST") as pending:
                panel.get_by_role("button",name="保存挂起方案",exact=True).click()
            self.assertEqual(pending.value.status,200)
            plan = pending.value.json()["id"]
            with admin.expect_response(lambda r:r.url.endswith(f"/plans/{plan}/activate/")) as pending:
                panel.get_by_role("button",name="最新复检并整批生效",exact=True).click()
            self.assertEqual(pending.value.status,200)
            with admin.expect_response(lambda response: response.url.endswith("/api/maintenance/plans/") and response.request.method == "GET") as pending:
                admin.reload()
            self.assertEqual(pending.value.status, 200)
            current = next(item for item in pending.value.json()["plans"] if item["id"] == plan)
            active = panel.get_by_role("button",name=f"方案 {plan} · 第 1 版 · 已生效",exact=True)
            active.click()
            self.assertEqual(current["status"],"ACTIVE")
            expect(panel.get_by_text(re.compile(re.escape(REASON))).first).to_be_visible()
            self.assertEqual(current["current"]["reason"], REASON)
            for k, h in (("start_at",16),("end_at",18)):
                self.assertEqual(datetime.fromisoformat(current["current"][k]),at(h))
            overlap = self.query(member,"17:00",120)["matches"][0]["availability"]
            open_reasons(row)
            observed = term(row,"重叠时段")
            self.assertEqual(re.findall(r"(\d\d:\d\d):\d\d",observed),["17:00","18:00"])
            snap = row.inner_text()
            row.screenshot(path=str(self.out/"maintenance-overlap.jpg"),type="jpeg",quality=75)
            touch = self.query(member,"18:00",60)["matches"][0]["availability"]
            expect(row.get_by_text("未发现已登记冲突",exact=True)).to_be_visible()
            self.assertEqual(touch["status"],"NO_KNOWN_CONFLICT")
            self.assertFalse(any(x["code"]=="MAINTENANCE" for x in touch["reasons"]))
            elapsed = round(time.perf_counter()-wall,3)
            save(self.out/"SM-02.json",{"scope":"Codex 自动角色演练；计时包括两次登录，经过真实管理及组员界面。",
                 "human_participants":0,"browser":self.browser.version,"started":stamp,"finished":now(),"seconds":elapsed,
                 "device":device,"plan":plan,"admin_record":{k:admin_record[k] for k in fields},
                 "member_record":{k:seen[k] for k in fields},"current":current["current"],"refreshed_status":current["status"],
                 "overlap":overlap,"visible_overlap":snap,"touch":touch,"visible_touch":row.inner_text(),"three_steps_passed":True})
