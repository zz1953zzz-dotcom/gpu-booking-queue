"""Verify prebuilt local assets and the real API with a fresh, network-restricted browser."""
import argparse
import hashlib
import json
import os
import subprocess
import time
import urllib.request
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from check import isolated_application
from course import LOCAL, NO_WINDOW, ROOT, free_port, prepare, run


def now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


@contextmanager
def built_site(node, env, report):
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    dist = ROOT / "frontend/dist"
    if not (dist / "index.html").is_file():
        raise RuntimeError("请先完整解压源码包或在 frontend 执行 npm run build。")
    with (report / "preview.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [node, str(ROOT / "frontend/node_modules/vite/bin/vite.js"), "preview",
             "--host", "127.0.0.1", "--port", str(port), "--strictPort"],
            cwd=ROOT / "frontend", env=env, stdout=log, stderr=log, creationflags=NO_WINDOW,
        )
        try:
            for _ in range(80):
                if process.poll() is not None:
                    raise RuntimeError("构建产物预览启动失败，见 preview.log。")
                try:
                    with urllib.request.urlopen(url, timeout=1) as response:
                        if response.read() != (dist / "index.html").read_bytes():
                            raise RuntimeError("首页内容与随包构建不一致。")
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                raise RuntimeError("构建产物预览启动超时。")
            yield url
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


@contextmanager
def release_site(python, caddy, env, report):
    """Serve the bundled dist and the real ASGI API on one loopback origin."""
    executable = Path(caddy).resolve(strict=True)
    version = subprocess.check_output([executable, "version"], text=True).strip()
    asgi_version = subprocess.check_output([python, "-m", "uvicorn", "--version"], text=True).strip()
    if version.split()[0] != "v2.11.9" or " 0.54.0 " not in asgi_version:
        raise RuntimeError("课程发布基线要求 Caddy 2.11.9 和 Uvicorn 0.54.0。")
    front, back = free_port(), free_port()
    while front == back:
        back = free_port()
    origin = f"http://127.0.0.1:{front}"
    private = dict(env, GPU_SITE_PORT=str(front), GPU_ASGI_PORT=str(back), APPLICATION_RECOVERY_AUTOSTART="0")
    dist = ROOT / "frontend/dist"
    config = ROOT / "ops/Caddyfile"
    commands = [
        ([python, "-m", "uvicorn", "config.asgi:application", "--host", "127.0.0.1", "--port", str(back),
          "--loop", "asyncio", "--http", "h11", "--workers", "1"], ROOT / "backend", "uvicorn.log"),
        ([executable, "run", "--config", config, "--adapter", "caddyfile"], dist, "caddy.log"),
    ]

    def stop(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)

    with ExitStack() as stack:
        children = []
        for command, cwd, name in commands:
            log = stack.enter_context((report / name).open("w", encoding="utf-8"))
            process = subprocess.Popen(command, cwd=cwd, env=private, stdout=log, stderr=log, creationflags=NO_WINDOW)
            children.append(process)
            stack.callback(stop, process)
        for _ in range(100):
            if any(process.poll() is not None for process in children):
                raise RuntimeError("发布服务启动失败，见 caddy.log 和 uvicorn.log。")
            try:
                with urllib.request.urlopen(origin, timeout=1) as res:
                    if res.read() != (dist / "index.html").read_bytes():
                        raise RuntimeError("发布首页与随包前端构建不同。")
                with urllib.request.urlopen(origin + "/api/auth/csrf/", timeout=1) as res:
                    if res.status == 200 and "application/json" in res.headers.get("Content-Type", ""):
                        break
            except OSError:
                time.sleep(.25)
        else:
            raise RuntimeError("同源发布未就绪。")
        yield origin, {"server": "Caddy / Uvicorn", "caddy": version, "uvicorn": asgi_version,
                       "config_sha256": hashlib.sha256(config.read_bytes()).hexdigest(),
                       "caddy_exe_sha256": hashlib.sha256(executable.read_bytes()).hexdigest()}


def exercise(origin, credential_file):
    with sync_playwright() as browser_tools:
        browser = browser_tools.chromium.launch()
        try:
            context = browser.new_context(service_workers="block", timezone_id="Asia/Shanghai")
            external = []
            responses = []

            def local_only(route):
                target = urlsplit(route.request.url)
                if f"{target.scheme}://{target.netloc}" == origin:
                    route.continue_()
                else:
                    external.append(target.hostname or target.scheme)
                    route.abort()

            context.route("**/*", local_only)
            page = context.new_page()
            session = context.new_cdp_session(page)
            session.send("Network.enable")
            session.send("Network.setCacheDisabled", {"cacheDisabled": True})
            page.on("response", lambda response: responses.append(
                {"path": urlsplit(response.url).path, "status": response.status}))
            page.goto(origin, wait_until="networkidle")
            page.get_by_label("账号", exact=True).fill("demo-member")
            credentials = json.loads(credential_file.read_text(encoding="utf-8"))
            page.get_by_label("密码", exact=True).fill(credentials["demo-member"])
            page.get_by_role("button", name="登录", exact=True).click()
            expect(page.get_by_role("heading", name="当前账号", exact=True)).to_be_visible()
            page.locator('nav a[href="#/search"]').click()
            form = page.get_by_role("form", name="按时段和显存查卡", exact=True)
            form.get_by_label("最低总显存（GB）", exact=True).fill("16")
            form.get_by_label("预计使用时长（分钟）", exact=True).fill("30")
            with page.expect_response(lambda r: urlsplit(r.url).path == "/api/devices/search/") as found:
                form.get_by_role("button", name="查卡", exact=True).click()
            assert found.value.status == 200
            expect(page.locator(".search-devices > li").first).to_be_visible()
            count = page.locator(".search-devices > li").count()
            page.evaluate("document.fonts.ready")
            assets = sorted({r["path"] for r in responses if r["status"] == 200 and
                             r["path"].lower().endswith((".css", ".js", ".ttf", ".woff2"))})
            assert all(any(v.endswith(ext) for v in assets) for ext in [".js", ".css"])
            assert any(v.lower().endswith((".ttf", ".woff2")) for v in assets)
            assert not external
            assert not any(r["status"] >= 500 for r in responses)
            return {"browser": browser.version, "visible_gpu_rows": count, "search_http_status": found.value.status,
                    "local_assets": assets, "nonlocal_requests": external,
                    "single_origin": origin, "cache_disabled": True, "service_workers_blocked": True,
                    "fresh_browser_context": True, "business_responses_mocked": False}
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--caddy", type=Path, help="Windows x64 Caddy 2.11.9 可执行文件的位置")
    args = parser.parse_args()
    report = LOCAL / ("offline-built-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    report.mkdir()
    result = {"status": "RUNNING", "started_at": now(), "scope": "已预装依赖的本机，浏览器仅准访问同源回环地址"}
    try:
        python, node, _, pg, data, env, started = prepare()
        try:
            if env.get("PLAYWRIGHT_BROWSERS_PATH"):
                os.environ["PLAYWRIGHT_BROWSERS_PATH"] = env["PLAYWRIGHT_BROWSERS_PATH"]
            with isolated_application(python, node, pg, env, report) as (_, credentials, private_env, db):
                if args.caddy:
                    with release_site(python, args.caddy, private_env, report) as (origin, stack_info):
                        result.update(stack_info)
                        result.update(exercise(origin, credentials))
                else:
                    with built_site(node, private_env, report) as origin:
                        result["server"] = "Vite preview / Django"
                        result.update(exercise(origin, credentials))
            result["isolated_database_cleaned_up"] = True
            result["index_sha256"] = hashlib.sha256((ROOT / "frontend/dist/index.html").read_bytes()).hexdigest()
            result["status"] = "PASS"
        finally:
            if started:
                run([pg, "-D", data, "-m", "fast", "-w", "stop"], creationflags=NO_WINDOW)
    except Exception as exc:
        result.update(status="FAIL", error=str(exc))
        raise
    finally:
        result["finished_at"] = now()
        (report / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("REPORT", report / "result.json", flush=True)


if __name__ == "__main__":
    main()