from django.core.management.base import BaseCommand

from devices.recovery import recovery_loop, scan_recovery


class Command(BaseCommand):
    help = "Recover orphan application requests and persist recovery timeouts"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        if options["once"]:
            scan_recovery(wait=True)
        else:
            recovery_loop()
