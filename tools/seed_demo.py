"""Idempotent demo fixtures. Runs only inside the launcher's private demonstration DB."""
import json
import os
from pathlib import Path
import secrets
import sys
from datetime import timedelta
from private_cluster import read_directory_bytes,matches_private_directory

ROOT=Path(__file__).resolve().parents[1]
database=os.environ.get('POSTGRES_DB','')
isolated_test=os.environ.get('GPU_DEMO_TESTING')=='1' and database.startswith('gpu_ui_test_') and database.removeprefix('gpu_ui_test_').isalnum()
if (database!='gpu_course_demo' and not isolated_test) or os.environ.get('POSTGRES_USER')!='gpu_course':
    raise RuntimeError('Demo fixtures only support the private gpu_course_demo database.')
sys.path.insert(0,str(ROOT/'backend'))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings')
import django
django.setup()
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection,transaction
from django.utils import timezone
from devices.models import Device,Reservation,Server

if not matches_private_directory(read_directory_bytes(connection),ROOT/'.local/postgres-data'):
    raise RuntimeError('Refusing to seed a database outside this project private cluster.')
path=ROOT/'.local'/('ui-accounts-'+database+'.json' if isolated_test else 'demo-accounts.json')
accounts=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
with transaction.atomic():
    users={}
    for name,roles in [('demo-member',['member']),('demo-waiter',['member']),('demo-admin',['admin'])]:
        user,created=get_user_model().objects.get_or_create(username=name)
        if created or not accounts.get(name) or not user.check_password(accounts[name]):
            password=secrets.token_urlsafe(12)
            user.set_password(password);user.save();accounts[name]=password
        user.groups.set([Group.objects.get_or_create(name=role)[0] for role in roles]);users[name]=user
    nodes=[Server.objects.get_or_create(name=name)[0] for name in ['计算节点 A','计算节点 B']]
    cards=[]
    models=[('RTX 4090',24),('RTX A6000',48),('A100',80),('RTX 4090',24),('A40',48),('A100',80)]
    for index,(model,memory) in enumerate(models,1):
        device,_=Device.objects.get_or_create(server=nodes[0 if index<=3 else 1],gpu_identifier=f'GPU-{index:02d}',defaults={'model':model,'memory_gb':memory,'administrator':users['demo-admin']})
        cards.append(device)
    marker=ROOT/'.local'/('ui-seeded-'+database+'.json' if isolated_test else 'demo-seeded-v2.json')
    if not marker.exists():
        if not Reservation.objects.exists():
            tomorrow=timezone.localtime(timezone.now()).replace(hour=9,minute=0,second=0,microsecond=0)+timedelta(days=1)
            for index,(offset,hours,minutes) in enumerate([(0,0,60),(1,5,90),(3,25,60)]):
                start=tomorrow+timedelta(hours=hours)
                Reservation.objects.create(device=cards[offset],user=users['demo-member'],start_at=start,end_at=start+timedelta(minutes=minutes),min_memory_gb='16')
        marker.write_text(json.dumps({'created_on':timezone.now().isoformat(),'synthetic_data':True,'accounts':3,'servers':2,'devices':6}),encoding='utf-8')
path.write_text(json.dumps(accounts,ensure_ascii=False,indent=2),encoding='utf-8')
print('Demo ready: 3 synthetic accounts, 2 servers, 6 GPUs. Local passwords:',path.relative_to(ROOT))
