from pathlib import Path
from uuid import uuid4
from datetime import datetime
import hashlib, json, os, re, shutil, subprocess, sys, time, tomllib
import psycopg
from psycopg import sql

root = Path.cwd()
lab = Path(__file__).parent
run = lab / ('config-probe-' + uuid4().hex[:12])
backend = run / 'backend'
backend.mkdir(parents=True)
start = time.monotonic()
for source in (root/'backend').rglob('*'):
    if source.is_file() and not set(source.parts).intersection({'.venv', '__pycache__'}) and (source.suffix in {'.py', '.toml', '.in', '.lock'} or source.name == '.python-version'):
        target = backend/source.relative_to(root/'backend')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
config = backend/'config/course.toml'
original = config.read_bytes()
workspace_hash = hashlib.sha256((root/'backend/config/course.toml').read_bytes()).hexdigest()
probe_db = 'story33_config_' + uuid4().hex[:16]
assert re.fullmatch(r'story33_config_[0-9a-f]{16}', probe_db)
control = os.environ['POSTGRES_DB']
assert probe_db != control
env = os.environ.copy()
env.update(POSTGRES_DB=probe_db, APPLICATION_RECOVERY_AUTOSTART='0', PYTHONPATH=str(backend))
connection_args = dict(host=os.environ['POSTGRES_HOST'], port=os.environ['POSTGRES_PORT'],
    user=os.environ['POSTGRES_USER'], password=os.environ['POSTGRES_PASSWORD'], dbname=control, autocommit=True)
created = False
reports = []
try:
    with psycopg.connect(**connection_args) as conn:
        conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(probe_db)))
        created = True
    migrated = subprocess.run([sys.executable, str(backend/'manage.py'), 'migrate', '--noinput'],
        cwd=backend, env=env, capture_output=True, text=True, timeout=60)
    (run/'migrations.log').write_text(migrated.stdout+migrated.stderr, encoding='utf-8')
    assert migrated.returncode == 0, migrated.stderr
    for index, window in enumerate([10, 12, 10], 1):
        content = re.sub(r'(?m)^claim_window_minutes\s*=\s*\d+', f'claim_window_minutes = {window}', original.decode('utf-8'))
        config.write_bytes(content.encode('utf-8'))
        assert tomllib.loads(config.read_text())['claim_window_minutes'] == window
        phase = subprocess.run([sys.executable, str(lab/'config_phase.py'), str(backend), str(window),
            str(index), json.dumps(reports)], cwd=backend, env=env, capture_output=True, text=True, timeout=45)
        (run/f'phase-{index}.log').write_text(phase.stdout+phase.stderr, encoding='utf-8')
        assert phase.returncode == 0, phase.stderr
        report = json.loads(phase.stdout.strip().splitlines()[-1])
        report['config_sha256'] = hashlib.sha256(config.read_bytes()).hexdigest()
        reports.append(report)
    config.write_bytes(original)
    assert config.read_bytes() == original
    (run/'course.final.toml').write_bytes(config.read_bytes())
    assert hashlib.sha256((root/'backend/config/course.toml').read_bytes()).hexdigest() == workspace_hash
    result = {'status': 'PASS', 'phases': reports, 'seconds': time.monotonic()-start,
        'configuration_restored': True, 'workspace_config_unchanged': True,
        'initial_workspace_minutes': tomllib.loads(original.decode('utf-8-sig'))['claim_window_minutes'],
        'restored_copy_sha256': hashlib.sha256(config.read_bytes()).hexdigest(),
        'workspace_sha256': workspace_hash,
        'scope': '独立源码副本和新Python进程的真实配置/迁移/API分配读取；非真人60分钟接手演练。'}
    (run/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'status': 'PASS', 'evidence': str(run), 'seconds': result['seconds']}, ensure_ascii=False))
finally:
    config.write_bytes(original)
    if created:
        with psycopg.connect(**connection_args) as conn:
            conn.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(probe_db)))
