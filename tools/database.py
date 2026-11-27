"""Export SQL and prove restoration in a newly created private verification database."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from datetime import datetime

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
from course import executable
from private_cluster import matches_private_directory

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--verify',action='store_true');args=parser.parse_args()
    config=json.loads((ROOT/'.local/runtime.json').read_text(encoding='utf-8'))
    pg=Path(executable('GPU_PG_CTL','pg_ctl.exe',[*Path(os.environ.get('ProgramFiles','C:/Program Files')).glob('PostgreSQL/17*/bin/pg_ctl.exe'),Path(os.environ.get('TEMP','.'))/'gpu-reservation-11-pg/pgsql/bin/pg_ctl.exe']))
    env=os.environ.copy();env['PGPASSWORD']=config['password'];env['PGCLIENTENCODING']='UTF8'
    base=['-h','127.0.0.1','-p',str(config['port']),'-U','gpu_course']
    def run(exe,extra,capture=False):
        return subprocess.run([str(pg.with_name(exe)),*base,*map(str,extra)],env=env,check=True,capture_output=capture,text=True,encoding='utf-8')
    probe_env=env.copy();probe_env['PGCLIENTENCODING']='SQL_ASCII'
    directory=subprocess.run([str(pg.with_name('psql.exe')),*base,'-d','gpu_course_demo','-Atc','SHOW data_directory'],env=probe_env,check=True,capture_output=True).stdout.strip()
    if not matches_private_directory(directory,ROOT/'.local/postgres-data'):raise RuntimeError('Not this project private cluster.')
    folder=ROOT/'database';folder.mkdir(exist_ok=True)
    schema=folder/'schema.sql';snapshot=folder/'gpu_reservation_demo.sql'
    common=['--no-owner','--no-privileges','--encoding=UTF8','-d','gpu_course_demo']
    run('pg_dump.exe',[*common,'--schema-only','-f',schema])
    run('pg_dump.exe',[*common,'--exclude-table-data=public.django_session','-f',snapshot])
    report={'status':'EXPORTED','exported_at':datetime.now().isoformat(timespec='seconds'),'timezone':'Asia/Shanghai','postgres_version':run('psql.exe',['-d','gpu_course_demo','-Atc','SHOW server_version'],True).stdout.strip(),'source':'private synthetic demonstration database','sessions_exported':False,'schema_sha256':hashlib.file_digest(schema.open('rb'),'sha256').hexdigest(),'snapshot_sha256':hashlib.file_digest(snapshot.open('rb'),'sha256').hexdigest()}
    if args.verify:
        name='gpu_restore_check_'+secrets.token_hex(5)
        run('createdb.exe',[name])
        try:
            run('psql.exe',['-d',name,'-v','ON_ERROR_STOP=1','-q','-f',snapshot],True)
            query="SELECT (SELECT count(*) FROM devices_device),(SELECT count(*) FROM devices_server),(SELECT count(*) FROM auth_user),(SELECT count(*) FROM devices_reservation),(SELECT count(*) FROM django_session),(SELECT count(*) FROM information_schema.tables WHERE table_schema='public')"
            counts=list(map(int,run('psql.exe',['-d',name,'-At','-F',',','-c',query],True).stdout.strip().split(',')))
            source_counts=list(map(int,run('psql.exe',['-d','gpu_course_demo','-At','-F',',','-c',query],True).stdout.strip().split(',')))
            assert counts[:4]==source_counts[:4],(counts,source_counts)
            assert counts[4]==0 and counts[5]>40,counts
            report.update(status='PASS',restoration_verified=True,restored_counts=dict(zip(['devices','servers','accounts','reservations','sessions','tables'],counts)),verification_database_dropped=True)
        finally:run('dropdb.exe',[name])
    (folder/'export-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
