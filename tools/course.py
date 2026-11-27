"""Local course handoff launcher. Own PostgreSQL cluster; no existing database is used."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import time
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / '.local'
LOCAL.mkdir(exist_ok=True)
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0

def run(args, **kw):
    print('>', Path(str(args[0])).name, ' '.join(map(str, args[1:])), flush=True)
    return subprocess.run(list(map(str, args)), cwd=ROOT, check=True, **kw)

def executable(env, name, candidates=()):
    values = [os.environ.get(env), shutil.which(name), *candidates]
    for value in values:
        if value and Path(value).is_file():
            return str(Path(value).resolve())
    raise RuntimeError(f'Missing {name}. Install the prerequisites in README.md or set {env}.')

def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]

def prepare():
    # Prefer installed tools; also recognise the supplied machine's existing task cache.
    task_cache = Path(os.environ.get('TEMP', str(LOCAL)))
    node_candidates = [Path(os.environ.get('ProgramFiles', 'C:/Program Files'))/'nodejs/node.exe', *sorted((task_cache/'gpu-reservation-11-tools').glob('node-v24.*-win-x64/node.exe'), reverse=True)]
    node = executable('GPU_NODE', 'node.exe', node_candidates)
    if not os.environ.get('GPU_NODE') and not Path(node).with_name('npm.cmd').is_file() and not os.environ.get('GPU_NPM') and not shutil.which('npm.cmd'):
        paired=next((value for value in node_candidates if value.is_file() and value.with_name('npm.cmd').is_file()),None)
        if paired:node=str(paired.resolve())
    npm = executable('GPU_NPM', 'npm.cmd', [Path(node).with_name('npm.cmd')])
    env = os.environ.copy()
    env['PATH'] = str(Path(node).parent) + os.pathsep + env['PATH']
    env['PYTHONUTF8'] = '1'
    browser_cache=task_cache/'gpu-reservation-11-tools/browsers'
    if not env.get('PLAYWRIGHT_BROWSERS_PATH') and list(browser_cache.glob('chromium_headless_shell-*')):
        env['PLAYWRIGHT_BROWSERS_PATH']=str(browser_cache)
    node_version = subprocess.check_output([node, '--version'], text=True).strip()
    if not node_version.startswith('v24.'):
        raise RuntimeError(f'Node.js 24 is required; found {node_version}.')
    python = ROOT / 'backend/.venv/Scripts/python.exe'
    if not python.exists():
        run([sys.executable, '-m', 'venv', python.parents[1]])
    locks = ['requirements-bootstrap.lock', 'requirements.lock', 'requirements-test.lock']
    fingerprint = hashlib.sha256(b''.join((ROOT/'backend'/n).read_bytes() for n in locks)).hexdigest()
    stamp = LOCAL/'dependencies.txt'
    if not stamp.exists() or stamp.read_text() != fingerprint:
        for lock in locks:
            run([python, '-m', 'pip', 'install', '--require-hashes', '-r', ROOT/'backend'/lock], env=env)
        stamp.write_text(fingerprint)
    npm_hash = hashlib.sha256((ROOT/'frontend/package-lock.json').read_bytes()).hexdigest()
    npm_stamp = LOCAL/'frontend-dependencies.txt'
    if not (ROOT/'frontend/node_modules').exists() or not npm_stamp.exists() or npm_stamp.read_text() != npm_hash:
        run([npm, '--prefix', ROOT/'frontend', 'ci'], env=env)
        npm_stamp.write_text(npm_hash)
    pg_candidates = [*Path(os.environ.get('ProgramFiles', 'C:/Program Files')).glob('PostgreSQL/17*/bin/pg_ctl.exe'), task_cache/'gpu-reservation-11-pg/pgsql/bin/pg_ctl.exe']
    pg = executable('GPU_PG_CTL', 'pg_ctl.exe', pg_candidates)
    pg_version = subprocess.check_output([pg, '--version'], text=True).strip()
    if ' 17.' not in pg_version:
        raise RuntimeError(f'PostgreSQL 17 is required; found {pg_version}.')
    config_file = LOCAL/'runtime.json'
    if config_file.exists():
        config = json.loads(config_file.read_text())
    else:
        config = {'port': free_port(), 'password': secrets.token_urlsafe(30), 'secret': secrets.token_urlsafe(48)}
        config_file.write_text(json.dumps(config), encoding='utf-8')
    data = LOCAL/'postgres-data'
    if not (data/'PG_VERSION').exists():
        pw = LOCAL/'init-password.txt'
        pw.write_text(config['password'], encoding='ascii')
        try:
            run([Path(pg).with_name('initdb.exe'), '-D', data, '-U', 'gpu_course', '--encoding=UTF8', '--locale=C', '--auth-host=scram-sha-256', '--auth-local=scram-sha-256', '--pwfile', pw])
        finally:
            pw.unlink(missing_ok=True)
    status = subprocess.run([pg, '-D', str(data), 'status'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    started = status.returncode != 0
    if started:
        run([pg, '-D', data, '-l', LOCAL/'postgres.log', '-o', f'-h 127.0.0.1 -p {config["port"]}', '-w', 'start'], creationflags=NO_WINDOW)
    env.update(DJANGO_SECRET_KEY=config['secret'], POSTGRES_HOST='127.0.0.1', POSTGRES_PORT=str(config['port']), POSTGRES_USER='gpu_course', POSTGRES_PASSWORD=config['password'], POSTGRES_DB='gpu_course_demo', APPLICATION_RECOVERY_AUTOSTART='0')
    return python, node, npm, pg, data, env, started

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['test', 'start'])
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--backend-port',type=int,default=8000)
    parser.add_argument('--frontend-port',type=int,default=5173)
    args = parser.parse_args()
    python, node, npm, pg, data, env, started = prepare()
    processes = []
    try:
        run([npm, '--prefix', ROOT/'frontend', 'run', 'build'], env=env)
        run([node, ROOT/'frontend/tests/recovery_validation.mjs'], env=env)
        if args.mode == 'test':
            env['POSTGRES_TEST_DB'] = 'test_gpu_handoff_' + secrets.token_hex(5)
            report = LOCAL/('test-'+time.strftime('%Y%m%d-%H%M%S'))
            report.mkdir()
            print('Running 546 backend regression cases; detailed output is saved to',report/'backend.log',flush=True)
            with (report/'backend.log').open('w',encoding='utf-8') as log:
                command=[str(python),str(ROOT/'backend/manage.py'),'test','accounts','devices','--noinput','-v','2']
                process=subprocess.Popen(command,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
                try:code=process.wait()
                except KeyboardInterrupt:
                    process.terminate();process.wait(timeout=10);raise
            print((report/'backend.log').read_text(encoding='utf-8',errors='replace')[-1800:],flush=True)
            result = {'status': 'PASS' if code == 0 else 'FAIL', 'backend_exit_code': code, 'frontend_build': 'PASS', 'recovery_validation': 'PASS', 'test_database': env['POSTGRES_TEST_DB'], 'database_is_isolated': True, 'browser_suite_rerun': False}
            (report/'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
            print('RESULT:', result['status'], 'REPORT:', report, flush=True)
            if code: raise RuntimeError('Backend tests failed; see backend.log.')
        else:
            # Create only the private launcher's demonstration database.
            env['PGPASSWORD'] = env['POSTGRES_PASSWORD']
            query = run([Path(pg).with_name('psql.exe'), '-h', '127.0.0.1', '-p', env['POSTGRES_PORT'], '-U', 'gpu_course', '-d', 'postgres', '-Atc', "SELECT 1 FROM pg_database WHERE datname='gpu_course_demo'"], env=env, capture_output=True, text=True)
            if query.stdout.strip() != '1':
                run([Path(pg).with_name('createdb.exe'), '-h', '127.0.0.1', '-p', env['POSTGRES_PORT'], '-U', 'gpu_course', 'gpu_course_demo'], env=env)
            run([python, ROOT/'backend/manage.py', 'migrate', '--noinput'], env=env)
            run([python, ROOT/'tools/seed_demo.py'], env=env)
            env['APPLICATION_RECOVERY_AUTOSTART'] = '1'
            env['GPU_BACKEND_PORT'] = str(args.backend_port)
            commands = [[python, ROOT/'backend/manage.py', 'runserver', f'127.0.0.1:{args.backend_port}', '--noreload'], [python, ROOT/'backend/manage.py', 'scan_matching'], [python, ROOT/'backend/manage.py', 'scan_reservation_starts'], [node, ROOT/'frontend/node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', str(args.frontend_port), '--strictPort']]
            for i, command in enumerate(commands):
                log = (LOCAL/f'service-{i}.log').open('w', encoding='utf-8')
                processes.append(subprocess.Popen(list(map(str,command)), cwd=ROOT/'frontend' if i==3 else ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW))
                log.close()
            url = f'http://127.0.0.1:{args.frontend_port}'
            for _ in range(60):
                import urllib.request
                try:
                    urllib.request.urlopen(url, timeout=1)
                    urllib.request.urlopen(f'http://127.0.0.1:{args.backend_port}/api/auth/csrf/', timeout=1)
                    break
                except Exception:
                    if any(p.poll() is not None for p in processes): raise RuntimeError('Service failed; see .local/service-*.log. Close any process occupying the selected ports.')
                    time.sleep(0.5)
            else: raise RuntimeError('Services did not become ready; see .local/service-*.log.')
            print('READY:', url, '\nDemo accounts: .local/demo-accounts.json\nPress Ctrl+C here to stop.', flush=True)
            if not args.no_browser: webbrowser.open(url)
            while all(p.poll() is None for p in processes): time.sleep(1)
            raise RuntimeError('A service stopped unexpectedly; see .local/service-*.log.')
    except KeyboardInterrupt:
        print('Stopping local demo services.', flush=True)
    finally:
        for process in reversed(processes):
            process.terminate()
            try: process.wait(timeout=10)
            except subprocess.TimeoutExpired: process.kill()
        if started:
            run([pg, '-D', data, '-m', 'fast', '-w', 'stop'], creationflags=NO_WINDOW)

if __name__ == '__main__':
    try: main()
    except Exception as error:
        print('ERROR:', error, flush=True)
        sys.exit(1)
