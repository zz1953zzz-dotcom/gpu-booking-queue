"""经 Vite 开发代理复跑故事 1.3 的查卡、权限、时段和重试。"""

import re
import warnings
from argparse import ArgumentParser
from datetime import datetime, timedelta, timezone
from getpass import GetPassWarning, getpass
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from browser_devices import REGISTER_PATH, edit_memory, fill_registration
from browser_login import ROLES, end_session_without_removing_original_cookie, open_account, wait_for_login


SEARCH_PATH = "/api/devices/search/"
SEARCH_URL = f"**{SEARCH_PATH}?*"
SEARCH_TITLE = "按时段和显存查卡"
BEIJING = timezone(timedelta(hours=8))


def is_search(response):
    return urlsplit(response.url).path == SEARCH_PATH


def search_form(page):
    return page.get_by_role("form", name=SEARCH_TITLE, exact=True)


def set_filters(page, memory, duration, start=""):
    form = search_form(page)
    form.get_by_label("最低总显存（GB）", exact=True).fill(memory)
    form.get_by_label("预计使用时长（分钟）", exact=True).fill(duration)
    form.get_by_label("开始方式", exact=True).select_option("scheduled" if start else "now")
    if start:
        form.get_by_label("开始时间（北京时间）", exact=True).fill(start)


def submit_search(page, *, retry=False, status=200):
    with page.expect_response(is_search) as observed:
        search_form(page).get_by_role("button", name="重试查卡" if retry else "查卡", exact=True).click()
    response = observed.value
    assert response.status == status, response.text()
    assert "x-csrftoken" not in response.request.headers
    assert "x-device-session" not in response.request.headers
    return response


def register_device(admin, server, gpu, model, memory):
    submit = fill_registration(admin, server, gpu, model, memory)
    with admin.expect_response(lambda response: response.url.endswith(REGISTER_PATH)) as outcome:
        submit.click()
    assert outcome.value.status == 201, outcome.value.text()
    return outcome.value.json()["device"]


def device_profile(card):
    return {key: value for key, value in card.items() if key != "availability"}


def check_empty_registry(member):
    set_filters(member, "16.5", "60")
    actual = submit_search(member).json()
    if any(notice["code"] == "NO_DEVICES" for notice in actual["notices"]):
        assert actual["matches"] == actual["missing_memory"] == []
        print("通过 AC-1.3-09：空设备库实际返回联系管理员提示")
    else:
        assert actual["matches"] or actual["missing_memory"] or any(
            notice["code"] == "NO_MEMORY_MATCH" for notice in actual["notices"]
        ), "查询既未返回已登记设备的证据，也未返回 NO_DEVICES"
        # 允许在已有验收夹具的库上复跑。空库的真实查询由 Django 测试验证。
        member.route(SEARCH_URL, lambda route: route.fulfill(json={
            **actual, "matches": [], "missing_memory": [],
            "notices": [{"code": "NO_DEVICES", "message": "暂无已登记 GPU，请联系管理员"}],
        }), times=1)
        submit_search(member)
        print("通过 AC-1.3-09 页面：已有登记资料，注入空库响应验证联系管理员提示")
    expect(member.get_by_text("暂无已登记 GPU，请联系管理员", exact=True)).to_be_visible()


def check_matches_and_recheck(member, admin):
    server = f"search-{uuid4().hex[:10]}"
    device_a = register_device(admin, server, "GPU-A", "A40", "24")
    device_b = register_device(admin, server, "GPU-B", "T4", "16")
    device_c = register_device(admin, server, "GPU-C", "RTX A5000", "")

    expect(member.get_by_role("region", name="设备管理", exact=True)).to_have_count(0)
    set_filters(member, "16.5", "60")
    before = submit_search(member).json()
    matches = member.get_by_role("region", name="匹配设备", exact=True)
    missing = member.get_by_role("region", name="资料待补充", exact=True)
    expect(matches.get_by_role("heading", name=f"{server} · GPU-A", exact=True)).to_be_visible()
    expect(matches.get_by_role("heading", name=f"{server} · GPU-B", exact=True)).to_have_count(0)
    expect(missing.get_by_role("heading", name=f"{server} · GPU-C", exact=True)).to_be_visible()
    assert [device_profile(card) for card in before["matches"] if card["server"] == server] == [device_a]
    assert [card for card in before["missing_memory"] if card["server"] == server] == [device_c]

    set_filters(member, "2147483648", "60")
    expect(matches).to_have_count(0)
    expect(missing).to_have_count(0)
    expect(member.get_by_role("heading", name="查询时段（北京时间）", exact=True)).to_have_count(0)
    no_match = submit_search(member).json()
    assert no_match["matches"] == [] and device_c in no_match["missing_memory"]
    expect(member.get_by_text(re.compile("请修改筛选条件"))).to_be_visible()
    expect(missing.get_by_role("heading", name=f"{server} · GPU-C", exact=True)).to_be_visible()
    print("通过 AC-1.3-10：已知显存不足时显示修改条件，同时保留待补充设备")

    set_filters(admin, "24", "60")
    assert device_c in submit_search(admin).json()["missing_memory"]
    save = edit_memory(admin, device_c["id"], "24")
    with admin.expect_response(lambda response: response.url.endswith(f"/{device_c['id']}/missing/")) as filled:
        save.click()
    updated = {**device_c, "memory_gb": 24}
    assert filled.value.status == 200 and filled.value.json()["device"] == updated

    set_filters(member, "24", "60")
    after = submit_search(member).json()
    profiles = [device_profile(card) for card in after["matches"]]
    assert updated in profiles and device_b not in profiles
    assert device_c not in after["missing_memory"]
    found = matches.locator(f'[data-device-id="{device_c["id"]}"]')
    expect(found.get_by_role("heading", name=f"{server} · GPU-C", exact=True)).to_be_visible()
    expect(found.get_by_text("RTX A5000", exact=True)).to_be_visible()
    expect(found.get_by_text("24", exact=True)).to_be_visible()
    print("通过 AC-1.3-01 至 03：16.5 GB 门槛、独立管理员补填、组员重查保留设备原 ID 和资料")


def check_times(member):
    set_filters(member, "24", "60")
    first_response = submit_search(member)
    first = first_response.json()
    queried_at = datetime.fromisoformat(first["queried_at"])
    year = queried_at.astimezone(BEIJING).year + 1
    set_filters(member, "24", "120", f"{year}-12-31T23:30")
    response = submit_search(member)
    result = response.json()
    assert parse_qs(urlsplit(response.request.url).query)["start_at"] == [f"{year}-12-31T23:30+08:00"]
    assert datetime.fromisoformat(result["start_at"]).astimezone(BEIJING) == datetime(year, 12, 31, 23, 30, tzinfo=BEIJING)
    assert datetime.fromisoformat(result["end_at"]).astimezone(BEIJING) == datetime(year + 1, 1, 1, 1, 30, tzinfo=BEIJING)
    expect(member.get_by_text(f"{year}/12/31 23:30:00", exact=True)).to_be_visible()
    expect(member.get_by_text(f"{year + 1}/01/01 01:30:00", exact=True)).to_be_visible()
    print("通过 AC-1.3-04：浏览器所在时区不同，指定开始仍以北京时间提交和显示，结束正确跨年")

    past = (queried_at.astimezone(BEIJING) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M")
    set_filters(member, "24", "120", past)
    invalid = submit_search(member, status=400).json()
    assert invalid["code"] == "INVALID_INPUT"
    assert set(invalid["field_errors"]) == {"start_at"}
    form = search_form(member)
    memory = form.get_by_label("最低总显存（GB）", exact=True)
    start = form.get_by_label("开始时间（北京时间）", exact=True)
    expect(start).to_have_attribute("aria-invalid", "true")
    expect(form.get_by_text("请重新选择开始时间", exact=True)).to_be_visible()

    legal_start = f"{year}-12-31T23:30"
    set_filters(member, "0", "120", legal_start)
    invalid = submit_search(member, status=400).json()
    assert invalid["code"] == "INVALID_INPUT"
    assert set(invalid["field_errors"]) == {"min_memory_gb"}
    expect(memory).to_have_attribute("aria-invalid", "true")
    expect(form.get_by_text(invalid["field_errors"]["min_memory_gb"], exact=True)).to_be_visible()
    expect(memory).to_have_value("0")
    expect(start).to_have_value(legal_start)
    expect(form.get_by_label("开始方式", exact=True)).to_have_value("scheduled")
    expect(form.get_by_label("预计使用时长（分钟）", exact=True)).to_have_value("120")
    print("通过 AC-1.3-05、06：过去时间与零显存显示字段错误，四项筛选条件均保留")

    set_filters(member, "24", "481")
    response = submit_search(member)
    later = response.json()
    assert "start_at" not in parse_qs(urlsplit(response.request.url).query)
    assert later["start_at"] == later["queried_at"]
    assert first["start_at"] == first["queried_at"]
    assert datetime.fromisoformat(later["start_at"]) > queried_at
    assert datetime.fromisoformat(later["end_at"]) - datetime.fromisoformat(later["start_at"]) == timedelta(minutes=481)
    expect(member.get_by_text("预计使用时长超出申请限制", exact=True)).to_be_visible()
    expect(member.get_by_role("heading", name="查询时段（北京时间）", exact=True)).to_be_visible()

    far = (queried_at.astimezone(BEIJING) + timedelta(days=8)).strftime("%Y-%m-%dT%H:%M")
    set_filters(member, "24", "120", far)
    future = submit_search(member).json()
    assert datetime.fromisoformat(future["start_at"]).astimezone(BEIJING).strftime("%Y-%m-%dT%H:%M") == far
    assert datetime.fromisoformat(future["end_at"]) - datetime.fromisoformat(future["start_at"]) == timedelta(minutes=120)
    expect(member.get_by_text("开始时间超出提前预约窗口", exact=True)).to_be_visible()
    print("通过 AC-1.3-07、08、11 至 13：超限返回完整时段和提示，重查以服务端新时刻开始")


def check_retry(member):
    set_filters(member, "16.5", "90")
    query = search_form(member)
    member.route(SEARCH_URL, lambda route: route.abort("failed"), times=1)
    query.get_by_role("button", name="查卡", exact=True).click()
    expect(query.get_by_text("网络连接失败，请重试", exact=True)).to_be_visible()
    expect(query.get_by_label("最低总显存（GB）", exact=True)).to_have_value("16.5")
    expect(query.get_by_label("预计使用时长（分钟）", exact=True)).to_have_value("90")

    member.route(SEARCH_URL, lambda route: route.fulfill(json={}), times=1)
    submit_search(member, retry=True)
    expect(query.get_by_text("查卡结果读取失败，请重试", exact=True)).to_be_visible()
    submit_search(member, retry=True)
    expect(query.get_by_role("alert")).to_have_count(0)
    expect(member.get_by_role("heading", name="查询时段（北京时间）", exact=True)).to_be_visible()
    print("通过：连接失败或响应缺字段均保留条件，后续可成功重试")


def check_duplicate_device_ids(member):
    original = submit_search(member).json()
    matched = original["matches"][0]
    missing = {**device_profile(matched), "memory_gb": None}
    retry = False
    for matches, missing_memory in (([matched, matched], []), ([], [missing, missing]), ([matched], [missing])):
        member.route(SEARCH_URL, lambda route: route.fulfill(json={
            **original, "matches": matches, "missing_memory": missing_memory,
        }), times=1)
        submit_search(member, retry=retry)
        expect(search_form(member).get_by_text("查卡结果读取失败，请重试", exact=True)).to_be_visible()
        expect(member.locator(".search-panel [data-device-id]")).to_have_count(0)
        retry = True
    submit_search(member, retry=True)
    expect(search_form(member).get_by_role("alert")).to_have_count(0)
    print("通过：同组或跨组的重复设备 ID 均拒绝显示")


def check_search_during_revalidation(member):
    panel = member.get_by_role("region", name=SEARCH_TITLE, exact=True, include_hidden=True)
    processing = panel.get_by_text("正在查卡…", exact=True)
    results = panel.get_by_role("heading", name="查询时段（北京时间）", exact=True)
    set_filters(member, "24", "30")
    for succeeds in (True, False):
        member.evaluate("""() => {
          const nativeFetch = window.fetch
          delete window.releaseSearch
          delete window.releaseSearchAccount
          window.fetch = async (url, options) => {
            if (url.startsWith('/api/devices/search/?')) {
              await new Promise(resolve => { window.releaseSearch = resolve })
            } else if (url === '/api/auth/me/') {
              const response = await nativeFetch(url, options)
              await new Promise(resolve => { window.releaseSearchAccount = resolve })
              return response
            }
            return nativeFetch(url, options)
          }
          window.restoreSearchFetch = () => { window.fetch = nativeFetch }
        }""")
        if not succeeds:
            member.route(SEARCH_URL, lambda route: route.abort("failed"), times=1)
        search_form(member).get_by_role("button", name="查卡", exact=True).click()
        member.wait_for_function("typeof window.releaseSearch === 'function'")
        expect(processing).to_be_visible()

        member.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        member.wait_for_function("typeof window.releaseSearchAccount === 'function'")
        expect(panel).to_be_hidden()
        if succeeds:
            with member.expect_response(is_search) as result:
                member.evaluate("window.releaseSearch()")
            assert result.value.status == 200
        else:
            member.evaluate("window.releaseSearch()")
        expect(processing).to_have_count(0)
        expect(panel).to_be_hidden()

        member.evaluate("window.releaseSearchAccount(); window.restoreSearchFetch()")
        expect(panel).to_be_visible()
        if succeeds:
            expect(results).to_be_visible()
        else:
            expect(search_form(member).get_by_text("网络连接失败，请重试", exact=True)).to_be_visible()
            submit_search(member, retry=True)
            expect(results).to_be_visible()
    print("通过：确认原会话期间完成的查询和网络错误，在恢复后均能继续查看")


def check_expired_member_search(browser, member, base_url):
    end_session_without_removing_original_cookie(browser, member.context, base_url)
    with member.expect_response(lambda response: response.url.endswith("/api/auth/me/")) as revalidation:
        expired = submit_search(member, status=401).json()
    assert expired["code"] == "SESSION_EXPIRED"
    assert revalidation.value.status == 401
    wait_for_login(member)
    expect(member.get_by_text("登录已失效，请重新登录", exact=True)).to_be_visible()
    expect(member.locator(".search-panel")).to_have_count(0)
    print("通过：原组员会话失效后，查卡触发身份确认并返回登录页")


def run(browser, base_url, passwords):
    with browser.new_context(timezone_id="America/Los_Angeles") as member_context, browser.new_context() as admin_context:
        member = member_context.new_page()
        admin = admin_context.new_page()
        member.goto(base_url)
        expect(member.get_by_role("heading", name="账号登录", exact=True)).to_be_visible()
        expect(member.get_by_role("region", name=SEARCH_TITLE, exact=True)).to_have_count(0)
        open_account(member, base_url, "story11-member", passwords["story11-member"])
        open_account(admin, base_url, "story11-admin", passwords["story11-admin"])
        check_empty_registry(member)
        check_matches_and_recheck(member, admin)
        check_times(member)
        check_retry(member)
        check_duplicate_device_ids(member)
        check_search_during_revalidation(member)
        check_expired_member_search(browser, member, base_url)

    with browser.new_context() as dual_context:
        dual = dual_context.new_page()
        open_account(dual, base_url, "story11-dual", passwords["story11-dual"])
        set_filters(dual, "24", "30")
        submit_search(dual)
        expect(dual.get_by_role("region", name="设备管理", exact=True)).to_be_visible()
        print("通过：兼任账号可查卡且仍可管理设备")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:5173")
    args = parser.parse_args()
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            passwords = {username: getpass(f"{username} 的验收密码：") for username in ROLES}
        except (EOFError, GetPassWarning) as failure:
            raise SystemExit("请在支持隐藏密码输入的终端运行浏览器验收。") from failure
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        print(f"Chromium {browser.version}")
        run(browser, args.url.rstrip("/"), passwords)
