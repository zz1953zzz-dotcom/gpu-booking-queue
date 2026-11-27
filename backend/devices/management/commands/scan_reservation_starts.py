import logging
from time import sleep

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import OperationalError, close_old_connections

from devices.starts import scan_starts
from devices.notifications import scan_reminders


def scan():
    scan_starts()
    scan_reminders()


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "启动时补扫预约登记，随后定期处理逾期与交接恢复。"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="只执行一次补扫")

    def handle(self, *args, **options):
        if options["once"]:
            scan()
            return
        try:
            while True:
                close_old_connections()
                try:
                    scan()
                except OperationalError:
                    logger.exception("预约登记扫描暂时无法访问数据库")
                sleep(settings.RESERVATION_START_SCAN_SECONDS)
        except KeyboardInterrupt:
            return
