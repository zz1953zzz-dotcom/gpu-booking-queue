import warnings
from getpass import GetPassWarning, getpass

from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.roles import ROLE_CODES


class Command(BaseCommand):
    help = "预配课题组账号并授予所选角色。"

    def add_arguments(self, parser):
        parser.add_argument("username", help="登录账号")
        parser.add_argument("--role", action="append", choices=ROLE_CODES, required=True)

    def handle(self, *args, username, role, **options):
        user_model = get_user_model()
        username = user_model.normalize_username(username.strip())
        if user_model.objects.filter(username=username).exists():
            raise CommandError("账号已存在")

        account = user_model(username=username)
        try:
            account.full_clean(exclude=["password"], validate_unique=False)
        except ValidationError as exc:
            raise CommandError("；".join(exc.messages)) from exc

        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", GetPassWarning)
                password = getpass("密码：")
                confirmation = getpass("再次输入密码：")
        except (EOFError, GetPassWarning) as exc:
            raise CommandError("请在支持隐藏密码输入的终端运行此命令") from exc
        try:
            # Windows 控制台可能把补充平面字符作为两个 UTF-16 代码单元返回。
            password = password.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
            confirmation = confirmation.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
        except UnicodeDecodeError as exc:
            raise CommandError("密码包含无效的 Unicode 字符") from exc
        if password != confirmation:
            raise CommandError("两次输入的密码不一致")
        try:
            password_validation.validate_password(password, account)
        except ValidationError as exc:
            raise CommandError("；".join(exc.messages)) from exc

        roles = [code for code in ROLE_CODES if code in role]
        with transaction.atomic():
            account, created = user_model.objects.get_or_create(
                username=username, defaults={"password": make_password(password)}
            )
            if not created:
                raise CommandError("账号已存在")
            groups = [Group.objects.get_or_create(name=code)[0] for code in roles]
            account.groups.set(groups)
        self.stdout.write(self.style.SUCCESS(f"已预配账号 {username}（{', '.join(roles)}）"))
