"""Real Chromium component acceptance with mocked read-only API, no backend required."""
import json
import os
from pathlib import Path

os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH', 'D:/软件工程/GPU实测环境/browsers')
OUT = Path(__file__).parent
HTML = '''<html lang="zh-CN"><meta charset="utf-8"><div id="app"></div>
<script type="module">
import {createApp, reactive, h} from '/node_modules/.vite/deps/vue.js?v=091fd986';
import Panel from '/src/ReservationPanel.vue';
import '/src/style.css';
window.state = reactive({accountId:1, revision:0, sessionPending:false, notificationTarget:null});
createApp({render:()=>h(Panel,{...window.state,key:window.state.accountId})}).mount('#app');
</script></html>'''

def record(i, gpu):
    return dict(id=i, device_id=i, server='server-A', gpu_identifier=gpu,
                start_at='2026-12-09T08:00:00Z', end_at='2026-12-09T09:00:00Z',
                version=1, status='CONFIRMED', can_edit=True, can_cancel=True,
                cancelled_at=None, min_memory_gb='24', can_start=True,
                start_pending=False, registration_deadline=None, recovery_at=None,
                start_blockers=[], start_reasons=[], usage=None)

rows = [record(1, 'GPU-01'), record(2, 'GPU-02'), record(3, 'GPU-01')]
requests = []
mode = {'value': 'normal'}
held = []

def api(route):
    requests.append({'url': route.request.url, 'method': route.request.method})
    if mode['value'] == 'hold':
        held.append(route)
    elif mode['value'] == 'error':
        route.abort('failed')
    else:
        data = [] if mode['value'] == 'empty' else rows
        reply(route, data)

def reply(route, data):
    route.fulfill(json=dict(reservations=data, devices=[], server_time='2026-12-07T08:00:00Z',
                           start_processing_seconds=30))

def run_check():
    from playwright.sync_api import sync_playwright, expect

    metadata = OUT.parent / 'frontend/node_modules/.vite/deps/_metadata.json'
    try:
        browser_hash = json.loads(metadata.read_text(encoding='utf-8'))['browserHash']
        if not isinstance(browser_hash, str) or not browser_hash:
            raise ValueError('browserHash must be a nonempty string')
    except (OSError, ValueError, KeyError, TypeError) as failure:
        raise RuntimeError(
            'Vite dependency cache is not prepared. In frontend, run npm ci if needed, '
            'then npm run dev -- --port 5198 and open http://127.0.0.1:5198/ '
            'to prepare dependencies. Keep that server running, then rerun this script. '
            f'Expected readable metadata with browserHash at {metadata}'
        ) from failure
    html = HTML.replace('091fd986', browser_hash)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1000, 'height': 900})
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.route('**/__filter_check', lambda route: route.fulfill(content_type='text/html', body=html))
        page.route('**/api/**', api)
        page.goto('http://127.0.0.1:5198/__filter_check')
        panel = page.get_by_role('region', name='我的预约')
        field = panel.get_by_role('searchbox', name='按 GPU 标识筛选预约')
        items = panel.locator('.reservation-list > li')
        expect(items).to_have_count(3)
        expect(panel.get_by_role('button', name='修改预约', exact=True)).to_have_count(3)
        initial = list(requests)
        storage = page.evaluate('JSON.stringify([Object.entries(localStorage),Object.entries(sessionStorage)])')
        for value in [' gpu-01 ', '01']:
            field.fill(value)
            expect(items).to_have_count(2)
            assert items.evaluate_all('(els)=>els.map(el=>el.id)') == ['reservation-record-1', 'reservation-record-3']
        field.fill('server-A')
        expect(items).to_have_count(0)
        expect(panel.get_by_role('status')).to_contain_text('没有匹配的预约')
        expect(field).to_be_enabled()
        field.press('ControlOrMeta+A')
        field.press('Backspace')
        expect(items).to_have_count(3)
        expect(panel.get_by_role('button', name='取消预约', exact=True)).to_have_count(3)
        assert requests == initial
        assert storage == page.evaluate('JSON.stringify([Object.entries(localStorage),Object.entries(sessionStorage)])')
        field.fill('02')
        page.evaluate("state.notificationTarget={type:'reservation',id:1,nonce:'first'}")
        expect(page.locator('#reservation-record-1')).to_be_focused()
        expect(field).to_have_value('')
        # Keep the query fixed while a new read changes which records match.
        field.fill('01')
        rows[:] = [record(1, 'GPU-02'), record(2, 'GPU-01'), record(3, 'GPU-03')]
        panel.get_by_role('button', name='刷新预约', exact=True).click()
        expect(items).to_have_count(1)
        expect(items).to_have_attribute('id', 'reservation-record-2')
        expect(field).to_have_value('01')
        rows[:] = [record(1, 'GPU-02'), record(2, 'GPU-04'), record(3, 'GPU-03')]
        panel.get_by_role('button', name='刷新预约', exact=True).click()
        expect(items).to_have_count(0)
        expect(panel.get_by_role('status')).to_contain_text('没有匹配的预约')
        expect(field).to_have_value('01')
        page.evaluate('state.sessionPending=true')
        expect(panel).not_to_be_visible()
        mode['value'] = 'hold'
        page.expose_function('hasHeldReservationRead', lambda: bool(held))
        page.evaluate('state.accountId=2; state.notificationTarget=null; state.sessionPending=false')
        expect(panel.get_by_role('status')).to_contain_text('正在读取预约')
        expect(items).to_have_count(0)
        expect(panel.get_by_text('暂无预约', exact=True)).to_have_count(0)
        expect(field).to_have_value('')
        page.wait_for_function('() => window.hasHeldReservationRead()')
        reply(held.pop(), [record(4, 'GPU-04')])
        expect(items).to_have_count(1)
        expect(page.locator('#reservation-record-1')).to_have_count(0)
        mode['value'] = 'error'
        panel.get_by_role('button', name='刷新预约', exact=True).click()
        expect(panel.get_by_role('alert')).to_be_visible()
        expect(items).to_have_count(1)
        mode['value'] = 'empty'
        panel.get_by_role('button', name='刷新预约', exact=True).click()
        expect(panel.get_by_text('暂无预约', exact=True)).to_be_visible()
        expect(panel.get_by_role('alert')).to_have_count(0)
        field.fill('missing')
        expect(panel.get_by_text('暂无预约', exact=True)).to_be_visible()
        expect(panel.get_by_text('没有匹配的预约', exact=False)).to_have_count(0)
        page.screenshot(path=str(OUT / 'browser-empty.png'), full_page=True)
        assert not errors, errors
        result = dict(status='passed', browser=browser.version,
                      checks=['initial records and actions', 'trim/case/substring and stable order',
                              'GPU identifier only', 'no-match and keyboard clear', 'zero filter requests or storage changes',
                              'notification reveals and focuses hidden target', 'constant filter reacts to refreshed identifiers and no matches',
                              'session hiding and keyed account reload',
                              'loading, error, empty-source semantics'], requests=requests, page_errors=errors)
        browser.close()
        return result


if __name__ == '__main__':
    result_path = OUT / 'browser-result.json'
    result = {'status': 'running'}
    result_path.write_text(json.dumps(result), encoding='utf-8')
    try:
        result = run_check()
    except BaseException as failure:
        result = {'status': 'failed', 'error': f'{type(failure).__name__}: {failure}'}
        raise
    finally:
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
