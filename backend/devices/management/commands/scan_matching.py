import json
import logging
from time import sleep

from django.core.management.base import BaseCommand, CommandError
from django.db import OperationalError, close_old_connections

from devices.matching import _retryable_database_error, scan_matching


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "复检可交接空档和原事件，原子发布领取预留、通知及待领取状态。"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="只补扫一次")
        parser.add_argument("--interval", type=int, default=1, help="循环间隔秒数（默认1）")

    def handle(self, *args, **options):
        if options["interval"] < 1:
            raise CommandError("扫描间隔须为正整数秒")
        try:
            while True:
                close_old_connections()
                try:
                    results = scan_matching()
                    self.stdout.write(json.dumps(results, ensure_ascii=False))
                    if options["once"] and any(result["code"] in {"DATABASE_ERROR", "NOTIFICATION_FAILED", "CLAIM_SETTLEMENT_FAILED"} for result in results):
                        raise CommandError("部分 GPU 匹配扫描失败，已完成其余 GPU；请重试补扫")
                except OperationalError as error:
                    if options["once"] or not _retryable_database_error(error):
                        raise
                    logger.exception("空档匹配扫描暂时无法访问数据库")
                if options["once"]:
                    return
                sleep(options["interval"])
        except KeyboardInterrupt:
            return
