"""NFR-003: 10 signed-in Chromium pages, 20 searches each, three rounds."""

import asyncio
import json
import math
import os
from argparse import ArgumentParser
from datetime import UTC, datetime
from getpass import getpass
from itertools import islice
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.async_api import async_playwright


WORKERS, REQUESTS, ROUNDS = 10, 20, 3
BEIJING = ZoneInfo("Asia/Shanghai")
LABELS = {
    "UNAVAILABLE": "设备不可用", "CONFLICT": "存在已登记冲突",
    "NEEDS_CONFIRMATION": "信息需确认", "NO_KNOWN_CONFLICT": "未发现已登记冲突",
}
MEASURE_SEARCH = r"""
(sample) => new Promise((resolve) => {
  const panel = document.querySelector('.search-panel')
  const form = panel.querySelector('form')
  const fetchPage = window.fetch
  const cards = () => Array.from(panel.querySelector('#search-matches')
    ?.parentElement.querySelectorAll('[data-device-id]') ?? [])
  const valueFor = (element, label) => Array.from(element.querySelectorAll('dt'))
    .find(term => term.textContent.trim() === label)?.nextElementSibling?.textContent.trim() ?? null
  let started, responded, status, resultResponse, timer
  let completed = false
  const observer = new MutationObserver(() => {
    if (started === undefined) return
    if (panel.querySelector('.search-times')?.querySelectorAll('time').length === 3) {
      const complete = cards().every(card => {
        const state = card.querySelector('.availability-status')
        return state?.textContent.trim() && /^\d+ 人$/.test(valueFor(card, '等待中') ?? '')
          && (state.dataset.status === 'NO_KNOWN_CONFLICT' || card.querySelector('details [data-reason]'))
      })
      finish(complete ? 'rendered' : 'failed')
    } else if (panel.querySelector('[role="alert"]') || !panel.getClientRects().length) {
      finish('failed')
    }
  })
  const dispatchTimeout = setTimeout(() => finish('failed'), 1000)
  observer.observe(panel.parentElement, {childList: true, subtree: true, attributes: true})
  window.fetch = (url, ...options) => {
    if (new URL(url, location.href).pathname !== '/api/devices/search/') {
      return fetchPage.call(window, url, ...options)
    }
    started = performance.now()
    clearTimeout(dispatchTimeout)
    timer = setTimeout(() => finish('timeout'), 5000)
    return fetchPage.call(window, url, ...options).then(response => {
      responded = performance.timeOrigin + performance.now()
      status = response.status
      if (sample && response.ok) resultResponse = response.clone()
      return response
    })
  }

  async function finish(outcome) {
    if (completed) return
    completed = true
    const ms = started === undefined ? null : performance.now() - started
    window.fetch = fetchPage
    clearTimeout(timer)
    clearTimeout(dispatchTimeout)
    observer.disconnect()
    const renderedCards = cards()
    const ids = renderedCards.map(card => Number(card.dataset.deviceId))
    const sampleDom = sample && outcome === 'rendered' ? renderedCards.map(card => {
      const details = card.querySelector('details')
      if (details) details.open = true
      const state = card.querySelector('.availability-status')
      const reasons = Array.from(card.querySelectorAll('[data-reason]'), item => ({
        code: item.dataset.reason,
        message: item.querySelector('h5')?.textContent.trim() ?? null,
        overlap: valueFor(item, '重叠时段'),
        visible: !!item.getClientRects().length,
      }))
      if (details) details.open = false
      return {device_id: Number(card.dataset.deviceId), status: state.dataset.status,
        label: state.textContent.trim(), waiting: valueFor(card, '等待中'), reasons}
    }) : []
    const payload = outcome === 'rendered' && resultResponse
      ? await resultResponse.json().catch(() => null) : null
    const queryTime = panel.querySelector('.search-times time')?.getAttribute('datetime') ?? null
    const dispatched = started === undefined ? null : performance.timeOrigin + started
    resolve({outcome, ms, status: status ?? null, ids, queried_at: queryTime,
      dispatched_epoch_ms: dispatched, response_epoch_ms: responded ?? null, payload, sampleDom})
  }

  form.querySelector('button[type="submit"]').click()
})
"""


async def signed_in_page(browser, base_url, username, password):
    context = await browser.new_context(timezone_id="Asia/Shanghai")
    page = await context.new_page()
    await page.goto(base_url)
    await page.get_by_label("账号", exact=True).fill(username)
    await page.get_by_label("密码", exact=True).fill(password)
    await page.get_by_role("button", name="登录", exact=True).click()
    await page.get_by_role("region", name="按时段和显存查卡", exact=True).wait_for()
    return page


def summarize_sample(payload, sample_dom, spot_checks):
    if payload is None:
        return [], ["抽查响应不可读"]
    devices = {card["id"]: card["availability"] for card in payload["matches"]}
    rendered = {card["device_id"]: card for card in sample_dom}
    observed, mismatches = [], []
    for expected in spot_checks:
        card = devices.get(expected["device_id"])
        if card is None:
            mismatches.append(f"缺少设备 {expected['device_id']}")
            continue
        reasons = [
            {
                "code": reason["code"],
                "message": reason["message"],
                "overlap": {
                    key: datetime.fromisoformat(value).astimezone(UTC).isoformat()
                    for key, value in reason["overlap"].items()
                } if reason.get("overlap") else None,
            }
            for reason in card["reasons"]
        ]
        actual = {
            "device_id": expected["device_id"],
            "status": card["status"],
            "waiting_count": card["waiting_count"],
            "reasons": sorted(reasons, key=lambda item: item["code"]),
        }
        expected = {**expected, "reasons": sorted(expected["reasons"], key=lambda item: item["code"])}
        if actual != expected:
            mismatches.append(f"设备 {actual['device_id']} 的 API 状态、等待人数、原因或重叠区间与预期不符")
        dom_card = rendered.get(expected["device_id"])
        expected_dom = {
            "device_id": expected["device_id"], "status": expected["status"], "label": LABELS[expected["status"]],
            "waiting": f"{expected['waiting_count']} 人",
            "reasons": [
                {**reason, "overlap": " – ".join(
                    datetime.fromisoformat(reason["overlap"][field]).astimezone(BEIJING).strftime("%Y/%m/%d %H:%M:%S")
                    for field in ("start_at", "end_at")
                ) if reason["overlap"] else None, "visible": True}
                for reason in expected["reasons"]
            ],
        }
        if dom_card is not None:
            dom_card = {**dom_card, "reasons": sorted(dom_card["reasons"], key=lambda item: item["code"])}
        if dom_card != expected_dom:
            mismatches.append(f"设备 {actual['device_id']} 的卡顶、等待人数、详情或重叠区间显示与预期不符")
        observed.append({"api": actual, "dom": dom_card})
    return observed, mismatches


async def run_user(page, username, worker, cases, barrier):
    output = []
    for index in range(REQUESTS):
        case = cases[(worker + index) % len(cases)]
        sample = worker == 0 and index < len(cases)
        try:
            await page.get_by_label("最低总显存（GB）", exact=True).fill(case["min_memory_gb"], timeout=7000)
            await page.get_by_label("开始方式", exact=True).select_option("scheduled", timeout=7000)
            await page.get_by_label("开始时间（北京时间）", exact=True).fill(case["start_at"], timeout=7000)
            await page.get_by_label("预计使用时长（分钟）", exact=True).fill(case["duration_minutes"], timeout=7000)
            setup_error = None
        except Exception as failure:
            setup_error = str(failure)
        await barrier.wait()
        try:
            if setup_error:
                raise RuntimeError(setup_error)
            result = await asyncio.wait_for(page.evaluate(MEASURE_SEARCH, sample), timeout=7)
            if result["ms"] is not None and result["ms"] >= 5000:
                result["outcome"] = "timeout"
            if result["outcome"] == "rendered" and result["status"] != 200:
                result["outcome"] = "failed"
            payload = result.pop("payload")
            sample_dom = result.pop("sampleDom")
            if result["outcome"] == "rendered" and sorted(result["ids"]) != sorted(case["expected_ids"]):
                result["outcome"] = "failed"
                result["error"] = "可见候选设备 ID 与预期不符"
            if sample:
                result["sample"], result["mismatches"] = summarize_sample(payload, sample_dom, case["spot_checks"])
        except Exception as failure:
            result = {"outcome": "failed", "error": str(failure), "ms": None, "status": None}
        output.append({"user": username, "request": index + 1, "case": case["name"], **result})
    return output


def summarize_round(requests):
    successful = sorted(item["ms"] for item in requests if item["outcome"] == "rendered")
    p95 = successful[math.ceil(0.95 * len(successful)) - 1] if successful else None
    overlapping_batches, dispatch_spreads = 0, []
    for index in range(1, REQUESTS + 1):
        batch = [item for item in requests if item["request"] == index]
        if len({item["user"] for item in batch}) != WORKERS or not all(
            item.get("dispatched_epoch_ms") is not None and item.get("response_epoch_ms") is not None
            for item in batch
        ):
            continue
        starts = [item["dispatched_epoch_ms"] for item in batch]
        dispatch_spreads.append(max(starts) - min(starts))
        if max(starts) < min(item["response_epoch_ms"] for item in batch):
            overlapping_batches += 1
    return {
        "requests": len(requests),
        "p95_ms": p95,
        "max_ms": successful[-1] if successful else None,
        "timeouts": sum(item["outcome"] == "timeout" for item in requests),
        "failed": sum(item["outcome"] == "failed" for item in requests),
        "sampled_cards": sum(len(item.get("sample", [])) for item in requests),
        "mismatches": sum(len(item.get("mismatches", [])) for item in requests),
        "overlapping_batches": overlapping_batches,
        "max_dispatch_spread_ms": max(dispatch_spreads, default=None),
    }


async def run(args, password):
    fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
    cases = fixture["query_cases"]
    accounts = list(islice(fixture["member_accounts"], WORKERS))
    if len(set(accounts)) != WORKERS:
        raise ValueError("压测需要 10 个独立的组员账号")
    evidence = {
        "started_at": datetime.now().astimezone().isoformat(),
        "environment": fixture["environment"],
        "data_counts": fixture["data_counts"],
        "seeded_at": fixture["seeded_at"],
        "hold_expires_at": fixture["hold_expires_at"],
        "measurement": "Chromium performance.now: fetch dispatch to rendered result DOM; P95 nearest rank",
        "query_cases": cases,
        "rounds": [],
    }
    async with async_playwright() as playwright, await playwright.chromium.launch(
        args=["--disable-background-timer-throttling", "--disable-renderer-backgrounding"],
    ) as browser:
        evidence["environment"]["chromium"] = browser.version
        pages = await asyncio.gather(*(
            signed_in_page(browser, args.url, name, password)
            for name in accounts
        ))
        for number in range(1, ROUNDS + 1):
            barrier = asyncio.Barrier(WORKERS)
            chunks = await asyncio.gather(*(
                run_user(page, name, worker, cases, barrier)
                for worker, (page, name) in enumerate(zip(pages, accounts))
            ))
            requests = [request for chunk in chunks for request in chunk]
            summary = summarize_round(requests)
            evidence["rounds"].append({"round": number, "summary": summary, "requests": requests})
            print(json.dumps({"round": number, **summary}, ensure_ascii=False), flush=True)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(evidence, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    if any(
        summary["requests"] != WORKERS * REQUESTS or summary["p95_ms"] is None
        or summary["p95_ms"] > 2000 or summary["timeouts"] or summary["failed"]
        or summary["mismatches"] or not summary["sampled_cards"] or summary["overlapping_batches"] != REQUESTS
        for summary in (item["summary"] for item in evidence["rounds"])
    ):
        raise SystemExit("NFR-003 未通过，逐请求证据已保存")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:5173/")
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    test_password = os.getenv("STORY14_TEST_PASSWORD") or getpass("隔离压测组员账号的测试密码：")
    asyncio.run(run(arguments, test_password))
