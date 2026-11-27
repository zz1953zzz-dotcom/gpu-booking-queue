"""Durable 0025 verification histories retain facts and obstruction windows."""
from datetime import UTC, datetime, timedelta
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from . import starts
from .models import ReleaseVerification, Reservation


class ReleaseVerificationMigrationTests(TransactionTestCase):
    def test_0025_pending_and_completed_histories_preserve_facts_and_windows(self):
        executor=MigrationExecutor(connection)
        final=executor.loader.graph.leaf_nodes('devices')
        before=[('devices','0025_release_verification_release_link')]
        executor.migrate(before)
        self.addCleanup(lambda:MigrationExecutor(connection).migrate(final))
        apps=executor.loader.project_state(before).apps
        User=apps.get_model('auth','User')
        Server,Device,Use,Booking,History=[apps.get_model('devices',name) for name in
            ('Server','Device','DeviceUse','Reservation','ReleaseVerification')]
        admin=User.objects.create(username='migration-verifier')
        owner=User.objects.create(username='migration-owner')
        member=User.objects.create(username='migration-booker')
        server=Server.objects.create(name='historical-server')
        at=datetime(2026,12,31,8,tzinfo=UTC);minute=timedelta(minutes=1)
        originals=[]
        for complete in (False,True):
            card=Device.objects.create(server=server,gpu_identifier=f'history-{complete}')
            use=Use.objects.create(device=card,user=owner,start_at=at-60*minute,end_at=at,
                released_at=at+8*minute,release_pending_verification=not complete,
                release_verified_at=at+12*minute if complete else None,verification_version=2 if complete else 1)
            booking=Booking.objects.create(device=card,user=member,start_at=at,end_at=at+60*minute)
            row=History.objects.create(usage=use,device=card,version=1,marked_at=at+4*minute,
                marked_by=admin,reason='historical feedback',reservation_ids=[booking.pk],
                original_released_at=None,completed_at=at+12*minute if complete else None,
                verified_by=admin if complete else None,evidence='historical evidence' if complete else '',
                task_finished=True if complete else None,gpu_free=True if complete else None)
            originals.append((complete,Use.objects.values().get(pk=use.pk),
                Booking.objects.values().get(pk=booking.pk),History.objects.values().get(pk=row.pk)))
        MigrationExecutor(connection).migrate(final)
        from .models import DeviceUse
        for complete,use,booking,history in originals:
            self.assertEqual(DeviceUse.objects.values().get(pk=use['id']),use)
            self.assertEqual(Reservation.objects.values().get(pk=booking['id']),booking)
            migrated=ReleaseVerification.objects.values().get(pk=history['id'])
            self.assertEqual({key:migrated[key] for key in history},history)
            self.assertEqual(migrated['origin'],'EXPLICIT_MARK')
            self.assertEqual(migrated['obstruction_from_at'],history['marked_at'])
            current=Reservation.objects.select_related('device').get(pk=booking['id'])
            window=starts.registration_window(current,at+20*minute)
            self.assertEqual(window.preserved,not complete)
            if complete:
                self.assertEqual(window.blockers,[])
                self.assertEqual(window.recovery_at,at+12*minute)
                self.assertEqual(window.deadline,at+27*minute)
            else:
                self.assertIn('RELEASE_PENDING_VERIFICATION',[item['code'] for item in window.blockers])
                self.assertIsNone(window.recovery_at)
        self.assertEqual(ReleaseVerification.objects.count(),2)
