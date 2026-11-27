"""Executable real-process restart acceptance; uses a fresh POSTGRES_TEST_DB.

Run from the repository root with locked Python and the story environment.
"""
import json
import os
import subprocess
import sys
import psycopg
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.client import HTTPConnection
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ["APPLICATION_RECOVERY_AUTOSTART"] = "0"
import django
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import connection, transaction
from django.test import Client
from django.test.runner import DiscoverRunner
from django.utils.timezone import now
from devices.models import ApplicationRecoveryFence, Device, DeviceUse, Reservation, ScheduledApplication, Server


DEST = Path(os.environ["STORY210_EVIDENCE_DIR"])
DEST.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("STORY210_PORT", "43130"))
timeline = []
process = None
server_log = None
launches = 0


def note(event, **data):
    item = {"at": now().isoformat(), "event": event, **data}
    timeline.append(item)
    print(json.dumps({key: value for key, value in item.items() if key not in
                      {"applications", "fences", "reservations", "uses"}}, ensure_ascii=False, default=str), flush=True)


def wait_for(callback, seconds=10):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        value = callback()
        if value:
            return value
        sleep(0.05)
    raise AssertionError("Condition timed out")


def http(method, path, session=None, data=None):
    headers = {} if session is None else dict(session)
    if data is not None:
        headers["Content-Type"] = "application/json"
    client = HTTPConnection("127.0.0.1", PORT, timeout=45)
    try:
        client.request(method, path, None if data is None else json.dumps(data), headers)
        response = client.getresponse()
        body = response.read()
        return response.status, json.loads(body) if body else None
    finally:
        client.close()


def alive():
    try:
        return http("GET", "/api/auth/csrf/")[0] == 200
    except (OSError, ValueError):
        return False


def start(mode="runserver"):
    global process, server_log, launches
    launches += 1
    server_log = (DEST / f"server-{launches}-{mode}.log").open("w", encoding="utf-8")
    env = dict(os.environ, POSTGRES_DB=connection.settings_dict["NAME"], APPLICATION_RECOVERY_AUTOSTART="1")
    args = ([str(ROOT / "manage.py"), "runserver", f"127.0.0.1:{PORT}", "--noreload"] if mode == "runserver"
            else ["-m", "uvicorn", "config.asgi:application", "--host", "127.0.0.1", "--port", str(PORT)])
    process = subprocess.Popen([sys.executable, "-u", *args], cwd=ROOT, env=env, stdout=server_log,
                               stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    wait_for(alive, 12)
    note("server_started", pid=process.pid, mode=mode, database=env["POSTGRES_DB"])


def kill():
    global process
    if process is not None:
        pid = process.pid
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)
        process.wait(timeout=8)
        process = None
        server_log.close()
        note("server_killed", pid=pid)


def session(user):
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    token = client.get("/api/auth/csrf/").json()["csrf_token"]
    return {"Cookie": "; ".join(f"{value.key}={value.value}" for value in client.cookies.values()),
            "X-CSRFToken": token, "X-Application-Account": str(user.pk)}


def payload(device, **fields):
    return {"request_id": str(uuid4()), "device_id": device.pk, "start_mode": "scheduled",
            "min_memory_gb": "16", "duration_minutes": "30", "start_at": (now() + timedelta(hours=1)).isoformat(),
            **fields}


def saved(data):
    return ScheduledApplication.objects.filter(request_id=data["request_id"]).first()


def query(data, owner):
    return http("GET", f"/api/applications/{data['request_id']}/", owner)


def snapshot(event, **extra):
    note(event, applications=list(ScheduledApplication.objects.order_by("pk").values()),
         fences=list(ApplicationRecoveryFence.objects.values()), reservations=list(Reservation.objects.values()),
         uses=list(DeviceUse.objects.values()), **extra)


def main():
    runner = DiscoverRunner(interactive=False, verbosity=1)
    name = settings.DATABASES["default"]["TEST"]["NAME"]
    assert name and name != settings.DATABASES["default"]["NAME"]
    with connection.cursor() as cursor:
        cursor.execute("SELECT EXISTS(SELECT 1 FROM pg_database WHERE datname=%s)", [name])
        assert not cursor.fetchone()[0], "Use a new isolated database"
    old = runner.setup_databases()
    unrelated = psycopg.connect(**connection.get_connection_params(), autocommit=True)
    with unrelated.cursor() as cursor:
        cursor.execute("SELECT set_config('application_name', 'unrelated-review-control', false), pg_backend_pid()")
        unrelated_pid = cursor.fetchone()[1]
    try:
        member = Group.objects.create(name="member")
        users = [get_user_model().objects.create_user(f"process-{i}") for i in range(2)]
        for user in users:
            user.groups.add(member)
        sessions = [session(user) for user in users]
        server = Server.objects.create(name="restart")
        cards = [Device.objects.create(server=server, gpu_identifier=f"GPU-{i}", memory_gb=24) for i in range(4)]
        start()
        # Confirmed-but-lost responses remain the exact original snapshot after a true restart.
        original = payload(cards[0])
        status, receipt = http("POST", "/api/applications/", sessions[0], original)
        assert status == 200
        immediate = payload(cards[1], start_mode="now")
        del immediate["start_at"]
        status, use_receipt = http("POST", "/api/applications/", sessions[0], immediate)
        assert status == 200
        snapshot("responses_lost", scheduled=receipt, immediate=use_receipt)
        kill()
        start("asgi")
        assert query(original, sessions[0])[1]["result"] == receipt
        assert http("POST", f"/api/applications/{original['request_id']}/retry/", sessions[0], original) == (200, receipt)
        assert http("POST", "/api/applications/", sessions[0], immediate) == (200, use_receipt)
        snapshot("confirmed_replay_after_real_restart")
        with ThreadPoolExecutor(max_workers=3) as pool:
            # Kill both HTTP workers after durable intake while their GPU lock is blocked.
            first, second = payload(cards[2], start_at=(now() + timedelta(hours=2)).isoformat()), payload(cards[2])
            second["start_at"] = first["start_at"]
            with transaction.atomic():
                Device.objects.select_for_update().get(pk=cards[2].pk)
                pending = pool.submit(http, "POST", "/api/applications/", sessions[0], first)
                wait_for(lambda: saved(first))
                later = pool.submit(http, "POST", "/api/applications/", sessions[1], second)
                wait_for(lambda: saved(second))
                snapshot("two_requests_persisted_before_kill")
                kill()
                start("asgi")
                wait_for(lambda: query(first, sessions[0])[1]["recovery_deadline"])
                assert query(first, sessions[0])[1]["status"] == "PROCESSING"
                assert http("POST", f"/api/applications/{second['request_id']}/retry/", sessions[1], second)[0] == 202
                snapshot("asgi_restarted_original_order_pending")
            wait_for(lambda: saved(second).status == "REJECTED")
            assert saved(first).status == "CONFIRMED"
            assert saved(second).result["reason_code"] == "RESERVATION_OVERLAP"
            snapshot("original_first_request_won")
            # The independently running expiry scanner must close a GPU-lock waiter.
            timed = payload(cards[3], start_at=(now() + timedelta(hours=3)).isoformat())
            with transaction.atomic():
                Device.objects.select_for_update().get(pk=cards[3].pk)
                pool.submit(http, "POST", "/api/applications/", sessions[0], timed)
                wait_for(lambda: saved(timed))
                kill()
                start()
                wait_for(lambda: query(timed, sessions[0])[1]["recovery_deadline"])
                recovering = query(timed, sessions[0])[1]
                snapshot("timeout_window_started", recovery=recovering)
                wait_for(lambda: saved(timed).status == "REJECTED", 35)
                assert saved(timed).result["reason_code"] == "APPLICATION_PROCESSING_TIMEOUT"
                after = payload(cards[3], start_at=timed["start_at"])
                fresh = pool.submit(http, "POST", "/api/applications/", sessions[1], after)
                wait_for(lambda: saved(after))
                snapshot("old_timed_out_new_request_received")
            assert fresh.result(timeout=5)[0] == 200
            assert not Reservation.objects.filter(pk=saved(timed).reservation_id).exists()
            kill()
            start()
            assert query(timed, sessions[0])[1]["recovery_deadline"] == recovering["recovery_deadline"]
            assert query(timed, sessions[0])[1]["result"]["reason_code"] == "APPLICATION_PROCESSING_TIMEOUT"
            snapshot("deadline_survived_second_restart_later_request_confirmed")
            # Test an actual INSERT statement waiting inside a PostgreSQL trigger.
            card = Device.objects.create(server=server, gpu_identifier="write-wait", memory_gb=24)
            with connection.cursor() as cursor:
                cursor.execute("""CREATE FUNCTION recovery_process_wait() RETURNS trigger AS $$
                    BEGIN PERFORM pg_advisory_xact_lock(210999::bigint); RETURN NEW; END; $$ LANGUAGE plpgsql""")
                cursor.execute("CREATE TRIGGER recovery_process_wait BEFORE INSERT ON devices_reservation "
                               "FOR EACH ROW EXECUTE FUNCTION recovery_process_wait()")
                cursor.execute("SELECT pg_advisory_lock(210999::bigint)")
            blocked = payload(card, start_at=(now() + timedelta(hours=4)).isoformat())
            try:
                with transaction.atomic():
                    Device.objects.select_for_update().get(pk=card.pk)
                    pool.submit(http, "POST", "/api/applications/", sessions[0], blocked)
                    wait_for(lambda: saved(blocked))
                    kill()
                    start()
                    wait_for(lambda: saved(blocked).processing_generation == 2)
                def insert_is_waiting():
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                                       "WHERE datname=current_database() AND wait_event='advisory' "
                                       "AND query LIKE 'INSERT INTO \"devices_reservation\"%')")
                        return cursor.fetchone()[0]
                wait_for(insert_is_waiting)
                original_deadline = query(blocked, sessions[0])[1]["recovery_deadline"]
                snapshot("actual_insert_wait_started")
                kill()
                start()
                assert query(blocked, sessions[0])[1]["recovery_deadline"] == original_deadline
                snapshot("recovered_insert_wait_killed_again_deadline_unchanged")
                wait_for(lambda: query(blocked, sessions[0])[1]["status"] == "REJECTED", 35)
                assert query(blocked, sessions[0])[1]["result"]["reason_code"] == "APPLICATION_PROCESSING_TIMEOUT"
                assert ApplicationRecoveryFence.objects.get(application_id=saved(blocked).pk).result is not None
            finally:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(210999::bigint)")
                    cursor.execute("DROP TRIGGER recovery_process_wait ON devices_reservation")
                    cursor.execute("DROP FUNCTION recovery_process_wait()")
            sleep(0.4)
            wait_for(lambda: saved(blocked).status == "REJECTED")
            assert not Reservation.objects.filter(device=card).exists()
            snapshot("actual_insert_wait_timeout_no_late_reservation")
            with unrelated.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid(), 1")
                assert cursor.fetchone() == (unrelated_pid, 1)
            note("unrelated_database_session_preserved", backend_pid=unrelated_pid)
        note("PASS", launches=launches)
    finally:
        kill()
        unrelated.close()
        (DEST / "process-timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, default=str, indent=2),
                                                   encoding="utf-8")
        runner.teardown_databases(old)


if __name__ == "__main__":
    main()
