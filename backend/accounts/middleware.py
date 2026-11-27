from django.conf import settings
from django.contrib.sessions.middleware import SessionMiddleware


class AccountSessionMiddleware(SessionMiddleware):
    def process_response(self, request, response):
        response = super().process_response(request, response)
        match = request.resolver_match
        if match and getattr(match.func, "suppress_session_cookie", False):
            # 账号查询或退出的响应可能晚于另一个标签页的新登录。
            response.cookies.pop(settings.SESSION_COOKIE_NAME, None)
        return response
