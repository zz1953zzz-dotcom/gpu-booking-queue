"""Run the same controlled Vue/Chromium checks against either isolated story implementation."""
import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.request
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from playwright.sync_api import sync_playwright

FIXTURES = """
export * from './src/api.js'
const records = id => (id === 1 ? ['GPU-01','GPU-02'] : ['GPU-11','GPU-12']).map((gpu,i) => ({
  id:id*100+i+1, gpu_identifier:gpu, server:'审查样本', device_id:i+1, start_at:'2026-12-01T05:00:00Z',
  end_at:'2026-12-01T07:00:00Z', status:'IN_USE', can_edit:true, can_cancel:true,
  initial_confirmed_duration_minutes:120, approved_extension_minutes:0, confirmed_duration_minutes:120,
  remaining_extension_minutes:360, start_blockers:[], start_reasons:[]
}))
export async function listReservations(account) {
  window.reads += 1
  return {reservations:records(account).map(r=>({...r,status:'CONFIRMED'})),devices:[],
    server_time:new Date().toISOString(),start_processing_seconds:30}
}
export async function listUses(account) {window.reads += 1;return records(account)}
export function savedUseExtensions(){return []}
"""
HARNESS = """
<script setup>
import {ref} from 'vue'
import Panel from './src/PANEL.vue'
const account=ref(1), pending=ref(false)
</script>
<template>
<button id="driver-hide" @click="pending=!pending">test pending</button>
<button id="driver-swap" @click="account=2;pending=false">test switch</button>
<Panel :key="account" :account-id="account" :revision="1" :session-pending="pending"/>
</template>
"""

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("source",type=Path)
    ap.add_argument("panel",choices=["reservation","usage"])
    ap.add_argument("output",type=Path)
    ap.add_argument("--node-dir",type=Path,required=True)
    ap.add_argument("--browsers",type=Path,required=True)
    opts=ap.parse_args()
    out=opts.output.resolve();out.mkdir(parents=True,exist_ok=True)
    run=out/("work-"+uuid.uuid4().hex[:8]);run.mkdir()
    for name in ["package.json","package-lock.json"]:shutil.copy2(opts.source/name,run/name)
    shutil.copytree(opts.source/"src",run/"src")
    panel="ReservationPanel" if opts.panel=="reservation" else "UsagePanel"
    basic="reservation" if opts.panel=="reservation" else "use"
    env=os.environ.copy()
    env["PATH"]=str(opts.node_dir)+os.pathsep+env["PATH"]
    os.environ["PLAYWRIGHT_BROWSERS_PATH"]=str(opts.browsers)
    with (out/"npm.log").open("wb") as f:
        subprocess.run([str(opts.node_dir/"npm.cmd"),"ci","--offline","--no-audit","--no-fund"],cwd=run,env=env,stdout=f,stderr=f,check=True)
    (run/"FixtureApi.js").write_text(FIXTURES,encoding="utf-8")
    (run/"Harness.vue").write_text(HARNESS.replace("PANEL",panel),encoding="utf-8")
    (run/"index.html").write_text("<!doctype html><meta charset=utf-8><div id='app'></div><script type='module' src='/main.js'></script>",encoding="utf-8")
    (run/"main.js").write_text("import {createApp} from 'vue';import App from './Harness.vue';window.reads=0;createApp(App).mount('#app')",encoding="utf-8")
    (run/"vite.config.js").write_text("""
import vue from '@vitejs/plugin-vue'
import {fileURLToPath} from 'node:url'
export default {plugins:[{name:'fixture',enforce:'pre',resolveId(id,importer){
  if(id==='./api.js' && importer?.includes('PANEL.vue'))return fileURLToPath(new URL('./FixtureApi.js',import.meta.url))
}},vue()]}
""".replace("PANEL",panel),encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
    origin=f"http://127.0.0.1:{port}"
    with (out/"vite.log").open("wb") as f:
        proc=subprocess.Popen([str(opts.node_dir/"node.exe"),str(run/"node_modules/vite/bin/vite.js"),
                               "--host","127.0.0.1","--port",str(port),"--strictPort"],cwd=run,env=env,stdout=f,stderr=f,creationflags=subprocess.CREATE_NO_WINDOW)
    results={}
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(origin,timeout=1):break
            except OSError:time.sleep(.1)
        with sync_playwright() as pw:
            br=pw.chromium.launch()
            try:
                page=br.new_page();page.set_default_timeout(5500)
                traffic=[];page.on("request",lambda r:traffic.append((r.method,r.url)))
                page.goto(origin,wait_until='networkidle')
                panel_el=page.locator('section.'+('reservation-panel' if basic=='reservation' else 'usage-panel'))
                rows=panel_el.locator(f'li[id^="{basic}-record-"]')
                ids=lambda: rows.evaluate_all("(rs)=>rs.map(r=>r.id)")
                original=ids()
                assert original==[f'{basic}-record-101',f'{basic}-record-102'],(original,panel_el.inner_text())
                actions=rows.first.get_by_role("button").all_text_contents()
                results["initial_order_and_row_actions"]={'pass':bool(actions),'actual':original,'actions':actions}
                field=panel_el.locator('input[type="search"],input[type="text"],input:not([type])').first
                field.wait_for()
                accessible=field.evaluate("(e)=> e.getAttribute('aria-label')||e.labels?.[0]?.innerText||e.getAttribute('aria-labelledby')||''")
                field.focus();keyboard=field.evaluate("e=>e===document.activeElement")
                before_reads=page.evaluate("window.reads");before_network=len(traffic)
                field.fill('  gPu-02  ');page.wait_for_timeout(250)
                actual1=ids();field.fill('01');page.wait_for_timeout(250);actual2=ids()
                results["accessible_partial_case_and_spaces"]={'pass':bool(accessible.strip()) and keyboard and actual1==[f'{basic}-record-102'] and actual2==[f'{basic}-record-101'],'accessible':accessible,'case_spaces':actual1,'partial':actual2}
                field.fill('zzzz-not-present');page.wait_for_timeout(250)
                text=panel_el.inner_text()
                results["explicit_empty_state"]={'pass':not ids() and bool(re.search('未找到|无匹配|没有|未匹配|未查到|未搜索到|不匹配|找不到|没有找到|无符合',text)),'rendered':text[:350]}
                field.press('ControlOrMeta+a');field.press('Backspace');page.wait_for_timeout(250)
                results["keyboard_clear_restores_order_actions"]={'pass':ids()==original and rows.first.get_by_role('button').all_text_contents()==actions,'rows':ids()}
                after_reads=page.evaluate("window.reads")
                api_calls=[(m,u.split('?')[0]) for m,u in traffic[before_network:] if '/api/' in u or m not in ('GET','HEAD')]
                results["derived_view_no_extra_api_or_write"]={'pass':after_reads==before_reads and not api_calls,'requested_again':after_reads-before_reads,'api_requests':api_calls}
                page.locator('#driver-hide').click();hidden=not panel_el.is_visible()
                page.locator('#driver-swap').click();page.wait_for_timeout(300)
                new_ids=ids()
                results["identity_pending_and_account_switch"]={'pass':hidden and new_ids==[f'{basic}-record-201',f'{basic}-record-202'],'pending_hidden':hidden,'new_rows':new_ids}
            finally:br.close()
    finally:
        proc.terminate();proc.wait(timeout=10)
    data={'status':'PASS' if len(results)==6 and all(i['pass'] for i in results.values()) else 'FAIL',
          'panel':opts.panel,'fixture':'two deterministic rows per identity, component mounted with synthetic read adapter',
          'tested_at':datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds'),'checks':results}
    (out/'result.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    print(opts.panel,data['status'],[(k,v['pass']) for k,v in results.items()])
if __name__=="__main__":main()