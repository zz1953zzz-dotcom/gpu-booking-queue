import os
import tomllib
from datetime import timedelta
from pathlib import Path


SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]"]

ROOT_URLCONF = "config.urls"
ASGI_APPLICATION = "config.asgi.application"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "rest_framework",
    "accounts",
    "devices",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "devices.recovery.RecoveryMiddleware",
    "accounts.middleware.AccountSessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["POSTGRES_DB"],
        "USER": os.environ["POSTGRES_USER"],
        "PASSWORD": os.environ["POSTGRES_PASSWORD"],
        "HOST": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        "TEST": {"NAME": os.environ.get("POSTGRES_TEST_DB") or None},
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_COOKIE_HTTPONLY = True
CSRF_FAILURE_VIEW = "accounts.views.csrf_failure"

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

with Path(__file__).with_name("course.toml").open("rb") as course_file:
    course = tomllib.load(course_file)


def course_duration(key, unit):
    value = course[key]
    if type(value) is not int or value <= 0:
        raise ValueError(f"{key} 须为大于 0 的整数")
    try:
        return value, timedelta(**{unit: value})
    except OverflowError as failure:
        raise ValueError(f"{key} 超出可表示的时长范围") from failure


ESTIMATE_STALE_MINUTES, _ = course_duration("estimate_stale_minutes", "minutes")
_, APPLICATION_ADVANCE_WINDOW = course_duration("application_advance_window_days", "days")
APPLICATION_MAX_DURATION_MINUTES, _ = course_duration("application_max_duration_minutes", "minutes")
_, CLAIM_WINDOW = course_duration("claim_window_minutes", "minutes")
_, CLAIM_PROCESSING = course_duration("claim_processing_seconds", "seconds")
_, RESERVATION_START_GRACE = course_duration("reservation_start_grace_minutes", "minutes")
_, RESERVATION_START_PROCESSING = course_duration("reservation_start_processing_seconds", "seconds")
RESERVATION_START_SCAN_SECONDS, _ = course_duration("reservation_start_scan_seconds", "seconds")
_, UNRELEASED_ADMIN_REMINDER = course_duration("unreleased_admin_reminder_minutes", "minutes")
_, APPLICATION_RECOVERY_WINDOW = course_duration("application_recovery_seconds", "seconds")
APPLICATION_RECOVERY_AUTOSTART = os.environ.get("APPLICATION_RECOVERY_AUTOSTART", "1") == "1"
