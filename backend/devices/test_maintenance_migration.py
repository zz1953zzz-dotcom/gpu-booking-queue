"""Historical admission order survives 4.2 upgrade even after a clock rollback."""
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from . import intake
from .models import IntakeEntry


class MaintenanceIntakeMigrationTests(TransactionTestCase):
    def test_pending_legacy_sequence_backfilled_before_new_maintenance(self):
        executor = MigrationExecutor(connection)
        final = executor.loader.graph.leaf_nodes('devices')
        before = [('devices', '0021_wait_cancellation')]
        executor.migrate(before)
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(final))
        apps = executor.loader.project_state(before).apps
        User, Server, Device, Application = [apps.get_model(*pair) for pair in (
            ('auth', 'User'), ('devices', 'Server'), ('devices', 'Device'), ('devices', 'ScheduledApplication'))]
        actor = User.objects.create(username='old-applicant')
        server = Server.objects.create(name='old-admission')
        gpu = Device.objects.create(server=server, gpu_identifier='legacy')
        at = datetime(2026, 12, 31, 7, tzinfo=UTC)
        originals = []
        for sequence, received in ((1, at+timedelta(seconds=5)), (2, at)):
            row = Application.objects.create(account_id=actor.pk, request_id=uuid4(), start_mode='scheduled',
                original_payload={'legacy': sequence}, device_id=gpu.pk, sequence=sequence, received_at=received,
                start_at=at+timedelta(hours=1), end_at=at+timedelta(hours=2))
            originals.append(Application.objects.values().get(pk=row.pk))
        MigrationExecutor(connection).migrate(final)
        entries = list(IntakeEntry.objects.order_by('pk'))
        self.assertEqual([e.application_id for e in entries], [r['id'] for r in originals])
        self.assertLess(entries[0].pk, entries[1].pk)
        self.assertGreater(entries[0].created_at, entries[1].created_at)
        self.assertTrue(intake.has_predecessor(entries[1], at))
        from django.db import transaction
        with transaction.atomic():
            intake.admission_lock()
            later = intake.register([(gpu.pk, at+timedelta(hours=1), at+timedelta(hours=3))], at)
            # A real maintenance attempt will attach here; predecessor visibility
            # itself does not depend on the new entry's type or current state.
        self.assertTrue(intake.has_predecessor(later, at))
        for previous in originals:
            self.assertEqual(Application.objects.values().get(pk=previous['id']), previous)
        if destination := os.environ.get('STORY42_EVIDENCE_DIR'):
            root=Path(destination); root.mkdir(parents=True, exist_ok=True)
            (root/'migration-0021-to-0022.json').write_text(json.dumps({'before': originals,
                'entries': list(IntakeEntry.objects.values()), 'backfilled_predecessor_visible': True},
                default=str, indent=2), encoding='utf8')
