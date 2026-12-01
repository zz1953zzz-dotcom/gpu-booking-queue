"""Record a live NFR-004 handoff using the settings the operator actually saved."""
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql

from course import LOCAL, NO_WINDOW, ROOT, prepare, run
from private_cluster import matches_private_directory


CONFIG = ROOT / "backend/config/course.toml"


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def digest(value):
    return hashlib.sha256(value).hexdigest()


def require_text(prompt):
    while True:
        value = input(prompt).strip()
        if value:
            return value
        print("请填写现场观察值。")


def demo_requests(start):
    log = LOCAL / "service-0.log"
    if not log.is_file():
        return []
    raw = log.read_bytes()
    size = start["initial_log_bytes"]
    if size and digest(raw[:size]) == start["initial_log_sha256"]:
        raw = raw[size:]
    records = []
    pattern = rb'(?:\[([^\]\r\n]+)\]\s+)?"(POST|GET) (/api/(?:auth/login|devices/search)/)(?:\?[^"\s]*)? HTTP/[\d.]+" (200)\b'
    for match in re.finditer(pattern, raw):
        stamp, method, path, status = match.groups()
        records.append({"logged_at": (stamp or b"").decode("ascii", "replace"),
                        "method": method.decode(), "path": path.decode(), "http_status": int(status)})
    return records


def observe_gpu(start, env):
    options = db_options(env)
    while True:
        identifier = require_text("刚才查到的 GPU 标识：")
        memory = require_text("页面显示的单卡总显存（只填 GB 数值）：")
        try:
            reported = Decimal(memory)
            if not reported.is_finite() or reported <= 0:
                raise InvalidOperation
        except InvalidOperation:
            print("显存须为大于 0 的数字。")
            continue
        with psycopg.connect(dbname="gpu_course_demo", **options) as conn:
            rows = conn.execute(
                "SELECT d.id, d.gpu_identifier, d.memory_gb, s.name FROM devices_device d "
                "JOIN devices_server s ON s.id=d.server_id WHERE d.gpu_identifier=%s AND d.memory_gb=%s",
                (identifier, reported),
            ).fetchall()
        requests = demo_requests(start)
        login_seen = False
        for request in requests:
            if request["path"] == "/api/auth/login/" and request["method"] == "POST":
                login_seen = True
            if login_seen and request["path"] == "/api/devices/search/" and rows:
                return {"entered_identifier": identifier, "entered_memory_gb": str(reported),
                        "matching_devices": [{"id": d, "identifier": gpu, "memory_gb": str(gb), "server": server}
                                             for d, gpu, gb, server in rows],
                        "http_sequence": requests, "recorded_at": timestamp()}
        print("尚未同时核对到本场登录、查卡及匹配的设备资料。请用本工程启动的页面重新登录、查卡，再输入实际值。")


def db_options(env):
    return {"host": env["POSTGRES_HOST"], "port": env["POSTGRES_PORT"], "user": env["POSTGRES_USER"],
            "password": env["POSTGRES_PASSWORD"]}


@contextmanager
def phase_database(env, expected_directory, evidence):
    """Only create and remove this invocation's random fixture DB in the private cluster."""
    name = "story33_config_" + uuid4().hex[:16]
    with psycopg.connect(dbname="postgres", autocommit=True, **db_options(env)) as admin:
        location = admin.pgconn.exec_(b"SHOW data_directory")
        if location.ntuples != 1 or not matches_private_directory(location.get_value(0, 0), expected_directory):
            raise RuntimeError("当前数据库不属于本工程的演示集群。")
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            private = dict(env, POSTGRES_DB=name, APPLICATION_RECOVERY_AUTOSTART="0", PYTHONPATH=str(ROOT / "backend"),
                           PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
            private.pop("PYTHONOPTIMIZE", None)
            yield private
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            evidence["temporary_database_removed"] = True


def expected_config(initial, minutes):
    decoded = tomllib.loads(initial.decode("utf-8-sig"))
    if decoded.get("claim_window_minutes") != 10:
        raise ValueError("启动时的配置已偏离交付的 10 分钟起点。请从新的解压副本开始。")
    return dict(decoded, claim_window_minutes=minutes)


def capture_phase(index, minutes, initial, python, env, report, outcome):
    while True:
        if index > 1:
            input(f"请用编辑器把 backend/config/course.toml 的 claim_window_minutes 保存为 {minutes}，然后按回车验证：")
        current = CONFIG.read_bytes()
        try:
            actual = tomllib.loads(current.decode("utf-8-sig"))
        except (UnicodeError, ValueError):
            actual = {}
        if actual == expected_config(initial, minutes):
            break
        outcome["attempts"].append({"phase": index, "at": timestamp(), "expected_minutes": minutes,
                                    "actual_minutes": actual.get("claim_window_minutes"),
                                    "matches_expected_configuration": False})
        write_json(report / "result.json", outcome)
        print(f"文件尚未满足本阶段要求。请把领取窗口设为 {minutes}，其余配置恢复原值。")
        if index == 1:
            input("修正初始文件后按回车继续：")
    (report / f"phase-{index}.toml").write_bytes(current)
    patch = difflib.unified_diff(initial.decode("utf-8-sig").splitlines(True), current.decode("utf-8-sig").splitlines(True),
                                 fromfile="course-start.toml", tofile=f"phase-{index}.toml")
    (report / f"phase-{index}.diff").write_text("".join(patch), encoding="utf-8")
    completed = subprocess.run(
        [python, ROOT / "tools/claim_config/config_phase.py", ROOT / "backend", str(minutes), str(index),
         json.dumps(outcome["phases"], ensure_ascii=True)], cwd=ROOT / "backend", env=env,
        capture_output=True, encoding="utf-8", errors="replace", timeout=120, creationflags=NO_WINDOW,
    )
    if completed.returncode:
        (report / f"phase-{index}-error.log").write_text(completed.stderr, encoding="utf-8")
        raise RuntimeError(f"第 {index} 阶段业务断言失败，见同目录的错误日志。")
    data = json.loads(completed.stdout.strip().splitlines()[-1])
    if CONFIG.read_bytes() != current:
        raise RuntimeError("测试期间配置发生变化，请保留本场记录后从新副本复测。")
    if (data["window_seconds"] != minutes * 60 or data["skip_41"] != (minutes == 12)
            or data["old_allocations_unchanged"] != [old["allocation_id"] for old in outcome["phases"]]):
        raise RuntimeError("窗口、41/42 分钟边界或旧通知截止时间不符合 PRD。")
    write_json(report / f"phase-{index}.json", data)
    result = {key: data[key] for key in ("allocation_id", "visible_at", "expires_at", "window_seconds",
                                         "old_allocations_unchanged", "skip_41")}
    result.update(phase=index, recorded_at=timestamp(), configured_minutes=minutes, config_sha256=digest(current))
    outcome["phases"].append(result)
    write_json(report / "result.json", outcome)
    print(f"阶段 {index} 通过。新分配 {data['allocation_id']} 的窗口为 {data['window_seconds']} 秒。", flush=True)


def main():
    report = Path(sys.argv[1]).resolve(strict=True)
    if report.parent != LOCAL.resolve() or not re.fullmatch(r"handoff-\d{8}-\d{6}-[a-f0-9]{8}", report.name):
        raise ValueError("请通过工程根目录的 05-独立接手.cmd 启动。")
    start = json.loads((report / "start.json").read_text(encoding="utf-8-sig"))
    initial = (report / "course-start.toml").read_bytes()
    if (report / "result.json").exists():
        raise RuntimeError("本场已经有采集记录，请使用新场次。")
    origin = datetime.fromisoformat(start["started_at"])
    outcome = {**start, "technical_status": "INCOMPLETE", "human_result": "未核定", "phases": [], "attempts": [],
               "initial_config_sha256": digest(initial), "temporary_database_removed": False,
               "documents": ["README.md", "tests/README.md", "docs/真人接手与使用者记录.md"]}
    if not sys.stdin.isatty():
        outcome["mode"] = "rehearsal"
    write_json(report / "result.json", outcome)
    try:
        expected_config(initial, 10)
        outcome["operator_code"] = require_text("参与者代号（例如 P01，无需实名）：")
        python, _, _, pg, directory, env, started = prepare()
        try:
            outcome["device_lookup"] = observe_gpu(start, env)
            write_json(report / "result.json", outcome)
            with phase_database(env, directory, outcome) as private:
                with (report / "migrations.log").open("wb") as log:
                    subprocess.run([python, ROOT / "backend/manage.py", "migrate", "--noinput"], cwd=ROOT,
                                   env=private, stdout=log, stderr=log, check=True, timeout=120, creationflags=NO_WINDOW)
                for index, minutes in enumerate((10, 12, 10), start=1):
                    capture_phase(index, minutes, initial, python, private, report, outcome)
            outcome["configuration_values_restored"] = tomllib.loads(CONFIG.read_text("utf-8-sig")) == expected_config(initial, 10)
            outcome["configuration_bytes_restored"] = CONFIG.read_bytes() == initial
            if not outcome["configuration_values_restored"]:
                raise RuntimeError("最终配置仍有差异。")
            outcome["technical_status"] = "PASS"
        finally:
            if started:
                run([pg, "-D", directory, "-m", "fast", "-w", "stop"], creationflags=NO_WINDOW)
        attested = require_text("未参与开发且全程仅依靠随包文档独立完成？填写 y 或 n：").lower()
        outcome["operator_attests_independence"] = attested == "y"
        outcome["help_and_documentation_notes"] = require_text("记录额外协助、失败或文档问题；无则填写“无”：")
        elapsed = (datetime.now().astimezone() - origin).total_seconds()
        outcome["elapsed_seconds"] = round(elapsed, 2)
        if outcome["mode"] == "rehearsal":
            outcome["human_result"] = "技术彩排，未采集真人成绩"
        elif attested != "y" or not start["clean_runtime_at_start"] or not 0 <= elapsed <= 3600:
            outcome["human_result"] = "本场未满足全部真人条件，核对独立性、干净目录及实际用时"
        else:
            outcome["human_result"] = "现场记录满足时间及步骤，操作者自报独立，身份和求助情况由现场人员核对"
        outcome["status"] = "COMPLETED"
    except (Exception, KeyboardInterrupt) as exc:
        outcome["interruption"] = type(exc).__name__ + ": " + str(exc)
        raise
    finally:
        outcome["finished_at"] = timestamp()
        write_json(report / "result.json", outcome)
        print("记录文件", report / "result.json", flush=True)
    print(outcome["human_result"], flush=True)


if __name__ == "__main__":
    main()
