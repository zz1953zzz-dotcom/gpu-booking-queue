"""Reproducible Windows checks against unique databases in this project's PG cluster."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import urllib.request

from course import ROOT, LOCAL, NO_WINDOW, free_port, prepare, run


def logged(command, env, destination):
    print('RUN:',Path(str(command[0])).name,'REPORT:',destination,flush=True)
    with destination.open('w',encoding='utf-8') as log:
        child=subprocess.Popen(list(map(str,command)),cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,creationflags=NO_WINDOW)
        try:code=child.wait()
        except BaseException:
            child.terminate();child.wait(timeout=15);raise
    tail=destination.read_text(encoding='utf-8',errors='replace')[-1600:]
    print(tail,flush=True)
    if code:raise RuntimeError(f'Exit {code}; see {destination}')
    return code


@contextmanager
def isolated_application(python,node,pg,env,report):
    """Create then drop only a newly named DB; never clear the persistent demo DB."""
    private_env=env.copy()
    name='gpu_ui_test_'+secrets.token_hex(6)
    private_env.update(POSTGRES_DB=name,GPU_DEMO_TESTING='1',PGPASSWORD=env['POSTGRES_PASSWORD'])
    base=['-h','127.0.0.1','-p',env['POSTGRES_PORT'],'-U','gpu_course']
    account=LOCAL/f'ui-accounts-{name}.json'
    marker=LOCAL/f'ui-seeded-{name}.json'
    children=[]
    run([Path(pg).with_name('createdb.exe'),*base,name],env=private_env)
    try:
        logged([python,ROOT/'backend/manage.py','migrate','--noinput'],private_env,report/'migration.log')
        logged([python,ROOT/'tools/seed_demo.py'],private_env,report/'fixtures.log')
        back_port=free_port();front_port=free_port()
        while front_port==back_port:front_port=free_port()
        private_env.update(GPU_BACKEND_PORT=str(back_port),APPLICATION_RECOVERY_AUTOSTART='1')
        commands=[
            [python,ROOT/'backend/manage.py','runserver',f'127.0.0.1:{back_port}','--noreload'],
            [python,ROOT/'backend/manage.py','scan_matching'],
            [python,ROOT/'backend/manage.py','scan_reservation_starts'],
            [node,ROOT/'frontend/node_modules/vite/bin/vite.js','--host','127.0.0.1','--port',str(front_port),'--strictPort'],
        ]
        for index,command in enumerate(commands):
            with (report/f'service-{index}.log').open('w',encoding='utf-8') as log:
                children.append(subprocess.Popen(list(map(str,command)),cwd=ROOT/'frontend' if index==3 else ROOT,env=private_env,stdout=log,stderr=subprocess.STDOUT,creationflags=NO_WINDOW))
        url=f'http://127.0.0.1:{front_port}'
        for _ in range(100):
            if any(child.poll() is not None for child in children):raise RuntimeError('An isolated service stopped; inspect service logs.')
            try:
                urllib.request.urlopen(url,timeout=1)
                urllib.request.urlopen(f'http://127.0.0.1:{back_port}/api/auth/csrf/',timeout=1)
                break
            except Exception:time.sleep(.3)
        else:raise RuntimeError('Isolated application did not become ready.')
        yield url,account,private_env,name
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
                try:child.wait(timeout=15)
                except subprocess.TimeoutExpired:child.kill();child.wait(timeout=10)
        run([Path(pg).with_name('dropdb.exe'),'--force',*base,name],env=private_env)
        account.unlink(missing_ok=True);marker.unlink(missing_ok=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--full',action='store_true',help='All 546 backend cases instead of focused smoke checks.')
    parser.add_argument('--ui-only',action='store_true',help='Build and browser regression only.')
    parser.add_argument('--record-only',action='store_true',help='600-second normal-speed, webpage-only demonstration.')
    args=parser.parse_args()
    report=LOCAL/(('record-' if args.record_only else 'check-')+datetime.now().strftime('%Y%m%d-%H%M%S'))
    report.mkdir()
    result={'status':'RUNNING','started_at':datetime.now().isoformat(timespec='seconds'),'timezone':'Asia/Shanghai','mode':'record' if args.record_only else ('ui-only' if args.ui_only else ('full' if args.full else 'quick')),'report':str(report.relative_to(ROOT))}
    result_file=report/'result.json'
    def save():result_file.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    save()
    try:
        python,node,npm,pg,data,env,started=prepare()
    except BaseException as error:
        result.update(status='FAIL',error=str(error),finished_at=datetime.now().isoformat(timespec='seconds'));save();raise
    try:
        logged([npm,'--prefix',ROOT/'frontend','run','build'],env,report/'frontend-build.log')
        result['frontend_build']='PASS';save()
        logged([node,ROOT/'frontend/tests/recovery_validation.mjs'],env,report/'recovery-validation.log')
        result['request_recovery_validation']='PASS';save()
        if not args.ui_only and not args.record_only:
            labels=['accounts','devices'] if args.full else ['accounts','devices.test_application','devices.test_search','devices.test_maintenance_preview']
            env['POSTGRES_TEST_DB']='test_gpu_check_'+secrets.token_hex(6)
            logged([python,ROOT/'backend/manage.py','test',*labels,'--noinput','-v','2'],env,report/'backend.log')
            result.update(backend='PASS',backend_labels=labels,backend_test_database=env['POSTGRES_TEST_DB']);save()
        # Playwright's pinned installer is idempotent; first run downloads Chromium.
        logged([python,'-m','playwright','install','chromium'],env,report/'browser-install.log')
        with isolated_application(python,node,pg,env,report) as (url,accounts,private_env,name):
            command=[python,ROOT/'tests/system_e2e.py','--base-url',url,'--accounts',accounts,'--output',report/'browser']
            if args.record_only:command.append('--record')
            logged(command,private_env,report/'browser.log')
            browser_result=json.loads((report/'browser/run.json').read_text(encoding='utf-8'))
            result.update(browser=browser_result['status'],browser_check_count=len(browser_result['checks']),browser_duration_seconds=browser_result['duration_seconds'],browser_test_database=name,mocked_business_responses=False)
        result.update(status='PASS',isolated_database_removed=True)
        print('PASS — reports:',report,flush=True)
    except BaseException as error:
        result.update(status='FAIL',error=str(error));raise
    finally:
        if started:run([pg,'-D',data,'-m','fast','-w','stop'],creationflags=NO_WINDOW)
        result['finished_at']=datetime.now().isoformat(timespec='seconds');save()


if __name__=='__main__':
    try:main()
    except Exception as error:
        print('FAIL:',error,flush=True);sys.exit(1)
