"""Real 0026 upgrade preserves original facts and legacy priority."""
import json
import os
from pathlib import Path
from datetime import datetime, UTC, timedelta
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class CoordinationMigrationTests(TransactionTestCase):
    def test_0026_upgrade_preserves_bookings_uses_and_original_queue_facts(self):
        executor=MigrationExecutor(connection);final=executor.loader.graph.leaf_nodes("devices")
        before=[("devices","0026_verification_origin")]
        executor.migrate(before)
        self.addCleanup(lambda:MigrationExecutor(connection).migrate(final))
        apps=executor.loader.project_state(before).apps
        User=apps.get_model("auth","User");Group=apps.get_model("auth","Group")
        Server,Device,Booking,Use,Wait=[apps.get_model("devices",name) for name in ("Server","Device","Reservation","DeviceUse","DeviceWait")]
        group=Group.objects.create(name="member");owner=User.objects.create(username="old-queue-member");owner.groups.add(group)
        server=Server.objects.create(name="pre-45");device=Device.objects.create(server=server,gpu_identifier="GPU",memory_gb=24)
        at=datetime(2026,12,31,7,tzinfo=UTC)
        booking=Booking.objects.create(device=device,user=owner,start_at=at+timedelta(hours=3),end_at=at+timedelta(hours=4),min_memory_gb="8.5")
        usage=Use.objects.create(device=device,user=owner,start_at=at-timedelta(hours=2),end_at=at-timedelta(hours=1),released_at=at)
        # Creation order deliberately differs from original sequence priority.
        for sequence,status in ((3,"WAITING"),(1,"WAITING"),(2,"WAITING"),(4,"AFFECTED"),(5,"READY"),(6,"CANCELLED")):
            Wait.objects.create(device=device,user=owner,registered_at=at-timedelta(minutes=20),sequence=sequence,duration_minutes=20,status=status)
        original={"reservation":Booking.objects.values().get(pk=booking.pk),"usage":Use.objects.values().get(pk=usage.pk),
            "waits":list(Wait.objects.order_by("pk").values())}
        MigrationExecutor(connection).migrate(final)
        from .models import Reservation,DeviceUse,DeviceWait,Device,CoordinationPlan
        from . import matching
        self.assertEqual(Reservation.objects.values().get(pk=booking.pk),original["reservation"])
        self.assertEqual(DeviceUse.objects.values().get(pk=usage.pk),original["usage"])
        for row in original["waits"]:
            after=DeviceWait.objects.values().get(pk=row["id"])
            self.assertEqual({k:after[k] for k in row},row);self.assertEqual(after["effective_order"],0)
        self.assertEqual(Device.objects.get(pk=device.pk).queue_generation,0)
        selection=matching.select_candidate(device.pk,at)
        expected=next(r["id"] for r in original["waits"] if r["sequence"]==1)
        self.assertEqual(selection["candidate_id"],expected);self.assertFalse(CoordinationPlan.objects.exists())
        if root:=os.environ.get("STORY45_EVIDENCE_DIR"):
            path=Path(root);path.mkdir(parents=True,exist_ok=True)
            with connection.cursor() as cursor:cursor.execute("SELECT pg_backend_pid(),version()");db=cursor.fetchone()
            (path/"migration-0026-to-0028.json").write_text(json.dumps({"db":db,"before":original,
                "after_waits":list(DeviceWait.objects.order_by("pk").values()),"selection":selection,"expected":expected},default=str,ensure_ascii=False,indent=2),encoding="utf-8")
