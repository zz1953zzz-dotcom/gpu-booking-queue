import json
from functools import wraps

from django.conf import settings
from django.contrib import auth
from django.core.exceptions import RequestDataTooBig
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache

from .roles import ROLE_CODES


def error(code, message, status):
    return JsonResponse({"code": code, "message": message}, status=status)


def api_method(method, *, suppress_session_cookie=False):
    def decorate(view):
        @never_cache
        @wraps(view)
        def checked_view(request, *args, **kwargs):
            if request.method != method:
                response = error("METHOD_NOT_ALLOWED", "请求方法不受支持", 405)
                response["Allow"] = method
                return response
            return view(request, *args, **kwargs)

        checked_view.suppress_session_cookie = suppress_session_cookie
        return checked_view

    return decorate


def account_roles(user):
    groups = set(user.groups.filter(name__in=ROLE_CODES).values_list("name", flat=True))
    return [role for role in ROLE_CODES if role in groups]


def device_session_binding(request):
    return salted_hmac("devices.form_session", request.session.session_key, algorithm="sha256").hexdigest()


def account_response(request, user, roles):
    response = JsonResponse({
        "id": user.pk,
        "username": user.get_username(),
        "roles": roles,
    })
    if "admin" in roles:
        response["X-Device-Session"] = device_session_binding(request)
    return response


def session_roles(request):
    if request.user.is_authenticated:
        roles = account_roles(request.user)
        if roles:
            return roles, None
    if request.COOKIES.get(settings.SESSION_COOKIE_NAME):
        auth.logout(request)
        return [], error("SESSION_EXPIRED", "登录已失效，请重新登录", 401)
    return [], error("AUTH_REQUIRED", "请先登录", 401)


@never_cache
def csrf_failure(request, reason=""):
    return error("CSRF_FAILED", "请求校验失败，请重试", 403)


@api_method("GET")
def csrf_token(request):
    return JsonResponse({"csrf_token": get_token(request)})


@api_method("POST")
def login(request):
    try:
        payload = json.loads(request.body) if request.content_type == "application/json" else None
    except (ValueError, RecursionError, RequestDataTooBig):
        payload = None
    if not isinstance(payload, dict):
        return error("INVALID_INPUT", "请输入账号和密码", 400)

    username = payload.get("username")
    password = payload.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        return error("INVALID_INPUT", "请输入账号和密码", 400)
    username = auth.get_user_model().normalize_username(username.strip())
    if not username or "\x00" in username or not password:
        return error("INVALID_INPUT", "请输入账号和密码", 400)
    try:
        username.encode("utf-8")
        password.encode("utf-8")
    except UnicodeEncodeError:
        return error("INVALID_INPUT", "请输入账号和密码", 400)

    user = auth.authenticate(request, username=username, password=password)
    roles = account_roles(user) if user is not None else []
    if not roles:
        return error("INVALID_CREDENTIALS", "账号或密码不正确", 401)

    auth.login(request, user)
    if "admin" in roles and request.session.session_key is None:
        # Switching users flushes the old session. Bind the reply to the new key.
        request.session.save()
    return account_response(request, user, roles)


@api_method("GET", suppress_session_cookie=True)
def current_account(request):
    roles, denial = session_roles(request)
    if denial is not None:
        return denial
    return account_response(request, request.user, roles)


@api_method("POST", suppress_session_cookie=True)
def logout(request):
    auth.logout(request)
    return HttpResponse(status=204)
