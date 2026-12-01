from pathlib import Path
from datetime import datetime, UTC, timedelta
from contextlib import ExitStack
from unittest.mock import patch
from uuid import uuid4
import sys, os, json

backend = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(backend))
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
import django
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test import Client, override_settings
from devices import matching
from devices.models import (ClaimAllocation, ClaimNotification, Device, DeviceUse,
                            DeviceUseReleaseMatch, DeviceWait, Reservation, Server)

window, phase = int(sys.argv[2]), sys.argv[3]
prior = json.loads(sys.argv[4])
assert settings.CLAIM_WINDOW == timedelta(minutes=window)
with connection.cursor() as cursor:
    cursor.execute('SELECT current_database()')
    actual_database = cursor.fetchone()[0]
assert actual_database == os.environ['POSTGRES_DB'] and actual_database.startswith('story33_config_')
at = datetime(2026, 12, 31, 7, tzinfo=UTC)
member, _ = Group.objects.get_or_create(name='member')
owner = get_user_model().objects.create_user(f'config-{phase}-owner')
holder = get_user_model().objects.create_user(f'config-{phase}-holder')
owner.groups.add(member)
holder.groups.add(member)
server, _ = Server.objects.get_or_create(name='配置副本复跑')
card = Device.objects.create(server=server, gpu_identifier=f'GPU-{phase}', memory_gb=24)
usage = DeviceUse.objects.create(device=card, user=holder, start_at=at-timedelta(hours=1), end_at=at+timedelta(minutes=30))
booking = Reservation.objects.create(device=card, user=holder, start_at=at+timedelta(minutes=41), end_at=at+timedelta(minutes=101))

def client_for(user):
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    csrf = client.get('/api/auth/csrf/').json()['csrf_token']
    return client, {'X-CSRFToken': csrf, 'X-Application-Account': str(user.pk)}

with ExitStack() as stack:
    stack.enter_context(override_settings(ALLOWED_HOSTS=['testserver']))
    for module in ['matching', 'views', 'uses', 'reservations', 'cancellations', 'search']:
        stack.enter_context(patch(f'devices.{module}.now', return_value=at))
    owner_client, owner_headers = client_for(owner)
    with patch('devices.waiting.now', return_value=at-timedelta(minutes=1)):
        joined = owner_client.post('/api/waits/', {'request_id': str(uuid4()), 'device_id': card.pk,
            'duration_minutes': 30}, content_type='application/json', headers=owner_headers)
    assert joined.status_code == 201, joined.content
    wait_id = joined.json()['wait']['id']
    before = DeviceWait.objects.values().get(pk=wait_id)
    holder_client, holder_headers = client_for(holder)
    released = holder_client.post(f'/api/uses/{usage.pk}/release/', {}, content_type='application/json', headers=holder_headers)
    assert released.status_code == 200, released.content
    skip_snapshot = None
    if window == 12:
        assert not ClaimAllocation.objects.filter(wait_id=wait_id).exists()
        assert DeviceWait.objects.values().get(pk=wait_id) == before
        skip_snapshot = before
        booking.start_at = at+timedelta(minutes=42)
        booking.save(update_fields=['start_at'])
        matching.process_event(release_event_id=DeviceUseReleaseMatch.objects.get(usage=usage).pk)
    allocation = ClaimAllocation.objects.select_related('hold', 'notification').get(wait_id=wait_id)
    wait = DeviceWait.objects.get(pk=wait_id)
    assert wait.status == 'READY'
    assert (wait.registered_at, wait.sequence, wait.duration_minutes) == (before['registered_at'], before['sequence'], 30)
    assert allocation.visible_at == at
    assert allocation.expires_at == at+timedelta(minutes=window)
    assert allocation.window_seconds == window*60
    assert allocation.hold.end_at == at+timedelta(minutes=window+30)
    assert ClaimNotification.objects.filter(allocation=allocation).count() == 1
    listing = owner_client.get('/api/waits/', headers=owner_headers)
    assert listing.status_code == 200, listing.content
    public = next(row for row in listing.json()['waits'] if row['id'] == wait_id)
    assert public['status'] == 'READY' and public['allocation']['id'] == allocation.pk
    detail = owner_client.get(public['allocation']['detail_url'], headers=owner_headers)
    assert detail.status_code == 200 and detail.json()['allocation']['expires_at'] == allocation.expires_at.isoformat()
    unchanged = []
    for old in prior:
        record = ClaimAllocation.objects.get(pk=old['allocation_id'])
        assert record.visible_at.isoformat() == old['visible_at']
        assert record.expires_at.isoformat() == old['expires_at']
        assert record.window_seconds == old['window_seconds']
        unchanged.append(old['allocation_id'])
    print(json.dumps({'phase': phase, 'window': window, 'database': actual_database,
        'allocation_id': allocation.pk, 'visible_at': allocation.visible_at.isoformat(),
        'expires_at': allocation.expires_at.isoformat(), 'window_seconds': allocation.window_seconds,
        'old_allocations_unchanged': unchanged, 'skip_41': skip_snapshot is not None,
        'join_receipt': joined.json(), 'release_receipt': released.json(),
        'public_wait': public, 'detail': detail.json()}, ensure_ascii=False, default=str))
