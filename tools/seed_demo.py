"""Only initializes the private launcher's demo database. Existing accounts are unchanged."""
import json
import os
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get('POSTGRES_DB') != 'gpu_course_demo' or os.environ.get('POSTGRES_USER') != 'gpu_course':
    raise RuntimeError('This helper only supports the private gpu_course_demo database.')
sys.path.insert(0, str(ROOT/'backend'))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django
django.setup()
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction
from devices.models import Device, Server

path = ROOT/'.local/demo-accounts.json'
accounts = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
with transaction.atomic():
    for name, roles in [('demo-member', ['member']), ('demo-waiter', ['member']), ('demo-admin', ['admin'])]:
        user, created = get_user_model().objects.get_or_create(username=name)
        if created:
            password = secrets.token_urlsafe(12)
            user.set_password(password); user.save()
            user.groups.set([Group.objects.get_or_create(name=role)[0] for role in roles])
            accounts[name] = password
    server, _ = Server.objects.get_or_create(name='课程演示服务器')
    for index, memory in enumerate([24, 48, 80], 1):
        Device.objects.get_or_create(server=server, gpu_identifier=f'GPU-{index:02d}', defaults={'model': ['RTX 4090', 'RTX A6000', 'A100'][index-1], 'memory_gb': memory})
path.write_text(json.dumps(accounts, ensure_ascii=False, indent=2), encoding='utf-8')
print('Demo initialized: 3 accounts / 3 GPUs. Passwords are in .local/demo-accounts.json; do not share that file.')
