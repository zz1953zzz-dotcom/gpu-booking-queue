"""Run the two PRD classroom scenarios with Django's HTTP client and a real disposable PostgreSQL test DB."""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
BEIJING = timezone(timedelta(hours=8))


def main():
    sys.path.insert(0, str(ROOT / "tools"))
    from course import LOCAL, NO_WINDOW, prepare, run
    folder = LOCAL / ("course-scenarios-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    folder.mkdir()
    python, _, _, pg, directory, env, started = prepare()
    try:
        env.update(PYTHONPATH=str(ROOT / "tests"), COURSE_SCENARIO_REPORT=str(folder),
                   POSTGRES_TEST_DB="test_gpu_scenarios_" + uuid4().hex[:12])
        with (folder / "test.log").open("wb") as log:
            subprocess.run([python, ROOT / "backend/manage.py", "test", "course_scenarios.Scenarios", "--noinput", "-v", "2"],
                           cwd=ROOT, env=env, check=True, stdout=log, stderr=log, creationflags=NO_WINDOW)
        print("PASS", folder)
    finally:
        if started:
            run([pg, "-D", directory, "-m", "fast", "-w", "stop"], creationflags=NO_WINDOW)


if __name__ == "__main__":
    main()
else:
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.test import Client, TransactionTestCase
    from devices.models import Device, DeviceUse, Reservation, Server

    def at(hour, minute=0):
        return datetime(2026, 12, 31, hour, minute, tzinfo=BEIJING)

    class Scenarios(TransactionTestCase):
        def setUp(self):
            self.member, self.member_client = self.session("scenario-member", "member")
            self.admin, self.admin_client = self.session("scenario-admin", "admin")
            for module in ("search", "maintenance", "maintenance_views", "intake", "views", "reservations"):
                self.enterContext(patch(f"devices.{module}.now", return_value=at(13)))

        def session(self, name, role):
            user = get_user_model().objects.create_user(name)
            user.groups.add(Group.objects.get_or_create(name=role)[0])
            client = Client(enforce_csrf_checks=True)
            client.force_login(user)
            csrf = client.get("/api/auth/csrf/").json()["csrf_token"]
            client.defaults.update(HTTP_X_CSRFTOKEN=csrf, HTTP_X_APPLICATION_ACCOUNT=str(user.pk))
            binding = client.get("/api/auth/me/").headers.get("X-Device-Session")
            if binding:
                client.defaults["HTTP_X_DEVICE_SESSION"] = binding
            return user, client

        def search(self, hour, duration):
            response = self.member_client.get("/api/devices/search/", {
                "min_memory_gb": "24", "start_mode": "scheduled", "start_at": at(hour).isoformat(),
                "duration_minutes": str(duration)})
            self.assertEqual(response.status_code, 200, response.content)
            return {row["gpu_identifier"]: row for row in response.json()["matches"]}

        def write_admin(self, method, path, body, expected):
            response = getattr(self.admin_client, method)(path, body, content_type="application/json")
            self.assertEqual(response.status_code, expected, response.content)
            return response.json()

        def check_interval(self, actual, start, end):
            self.assertEqual(datetime.fromisoformat(actual["start_at"]), start)
            self.assertEqual(datetime.fromisoformat(actual["end_at"]), end)

        def record(self, name, values):
            folder = os.environ.get("COURSE_SCENARIO_REPORT")
            if folder:
                data = dict(status="PASS", scope="真实 PostgreSQL、Django HTTP 测试客户端、固定业务时钟；自动化技术样例",
                            executed_at=datetime.now(BEIJING).isoformat(timespec="seconds"), **values)
                (Path(folder) / (name + ".json")).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

        def test_sm01_two_cards(self):
            server = Server.objects.create(name="课堂场景")
            a, b = [Device.objects.create(server=server, gpu_identifier=f"GPU-{letter}", memory_gb=24)
                    for letter in ("A", "B")]
            Reservation.objects.create(device=a, user=self.member, start_at=at(14, 30), end_at=at(15, 30))
            holder = get_user_model().objects.create_user("scenario-holder")
            DeviceUse.objects.create(device=b, user=holder, start_at=at(12), end_at=at(14))
            rows = self.search(14, 120)
            left, right = rows["GPU-A"]["availability"], rows["GPU-B"]["availability"]
            self.assertEqual(left["status"], "CONFLICT")
            overlap = next(x for x in left["reasons"] if x["code"] == "RESERVATION_OVERLAP")
            self.check_interval(overlap["overlap"], at(14, 30), at(15, 30))
            self.assertEqual(right["status"], "NEEDS_CONFIRMATION")
            missing = next(x for x in right["reasons"] if x["code"] == "ESTIMATE_MISSING")
            self.assertIsNone(missing["estimated_end_at"])
            self.assertEqual(missing["contact"]["user_id"], holder.pk)
            self.assertFalse(any("OVERLAP" in x["code"] for x in right["reasons"]))
            self.record("SM-01", {"query_local": "14:00–16:00，最低 24 GB", "GPU-A": left, "GPU-B": right})

        def test_sm02_maintenance_boundary(self):
            created = self.write_admin("post", "/api/devices/register/", {"server": "课堂场景", "gpu_identifier": "GPU-C"}, 201)
            device = created["device"]["id"]
            updated = self.write_admin("patch", f"/api/devices/{device}/missing/", {"model": "A40", "memory_gb": 24}, 200)
            initial = self.search(14, 120)["GPU-C"]
            for field in ("id", "server", "gpu_identifier", "model", "memory_gb"):
                self.assertEqual(initial[field], updated["device"][field])
            proposal = self.write_admin("post", "/api/maintenance/plans/", {
                "request_id": str(uuid4()), "device_id": device, "start_at": at(16).isoformat(), "end_at": at(18).isoformat(),
                "reason": "课堂维护演练", "adjustments": []}, 200)
            plan = proposal["id"]
            self.write_admin("post", f"/api/maintenance/plans/{plan}/activate/",
                             {"request_id": str(uuid4()), "expected_version": 1}, 200)
            detail = self.admin_client.get(f"/api/maintenance/plans/{plan}/")
            self.assertEqual(detail.status_code, 200, detail.content)
            refreshed = detail.json()
            self.assertEqual((refreshed["id"], refreshed["status"]), (plan, "ACTIVE"))
            self.assertEqual(refreshed["current"]["reason"], "课堂维护演练")
            self.check_interval(refreshed["current"], at(16), at(18))
            overlap, touch = self.search(17, 120)["GPU-C"]["availability"], self.search(18, 60)["GPU-C"]["availability"]
            issue = next(x for x in overlap["reasons"] if x["code"] == "MAINTENANCE")
            self.check_interval(issue["overlap"], at(17), at(18))
            self.assertEqual(touch["status"], "NO_KNOWN_CONFLICT")
            self.assertFalse(any(x["code"] == "MAINTENANCE" for x in touch["reasons"]))
            self.record("SM-02", {"device": initial["id"], "member_view": initial, "plan": refreshed["id"],
                                  "maintenance": refreshed["current"], "17_to_19": overlap, "18_to_19": touch})
