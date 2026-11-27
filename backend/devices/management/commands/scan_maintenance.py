from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
from devices.maintenance import scan_due

class Command(BaseCommand):
    help = "Persist idempotent feedback for unresolved maintenance starts and expire activation receipts"
    def handle(self, *args, **options):
        try:
            self.stdout.write(str(scan_due()))
        except DatabaseError as failure:
            raise CommandError(str(failure)) from failure
