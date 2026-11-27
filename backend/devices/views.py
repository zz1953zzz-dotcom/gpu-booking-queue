import logging
import json
from functools import wraps

from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.db import DatabaseError, connection, transaction
from django.db.models import Exists, OuterRef
from django.http import JsonResponse
from django.utils.crypto import constant_time_compare
from django.utils.timezone import now

from accounts.views import api_method, csrf_failure, device_session_binding, error, session_roles

from . import application, cancellations, claims, maintenance_preview, notifications, reservations, starts, uses, waiting, wait_cancellations
from .models import ClaimAllocation, Device, DeviceUse, DeviceWait, Reservation, ReservationStartRequest, ScheduledApplication, Server, WaitRequest, WaitCancelRequest
from .search import InvalidSearch, search_devices
from .services import fill_missing_fields, register_device


FIELD_LABELS = {"model": "型号", "memory_gb": "总显存"}
DETAIL_FIELDS = set(FIELD_LABELS)
REGISTRATION_FIELDS = {"server", "gpu_identifier"} | DETAIL_FIELDS


def admin_api(method):
    def decorate(view):
        @api_method(method, suppress_session_cookie=True)
        @wraps(view)
        def authorized(request, *args, **kwargs):
            roles, denial = session_roles(request)
            if denial is not None:
                return denial
            if "admin" not in roles:
                return error("FORBIDDEN", "仅 GPU 管理员可管理设备", 403)
            if method != "GET" and not request.headers.get("X-CSRFToken"):
                return csrf_failure(request)
            binding = request.headers.get("X-Device-Session")
            if (method != "GET" or binding is not None) and not constant_time_compare(
                binding or "", device_session_binding(request),
            ):
                return error("SESSION_CHANGED", "登录会话已变更，请重新打开设备表单", 409)
            return view(request, *args, **kwargs)

        return authorized

    return decorate


def json_object(request, allowed_fields):
    if request.content_type != "application/json":
        raise ValueError("请提交 JSON 对象")
    try:
        payload = json.loads(request.body)
    except (ValueError, RecursionError, RequestDataTooBig):
        raise ValueError("请提交 JSON 对象") from None
    if not isinstance(payload, dict):
        raise ValueError("请提交 JSON 对象")
    if payload.keys() - allowed_fields:
        raise ValueError("包含不支持的字段")
    return payload


def text_field(payload, field, label, *, required=False):
    value = payload.get(field)
    if isinstance(value, str):
        value = value.strip() or None
    if value is None:
        if required:
            raise ValueError(f"请填写{label}")
        return None
    if not isinstance(value, str) or len(value) > 100 or "\x00" in value or len(value.splitlines()) > 1:
        raise ValueError(f"{label}须为不超过 100 字符的单行文本")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{label}含无效字符") from None
    return value


def optional_fields(payload):
    model = text_field(payload, "model", "型号")
    memory_gb = payload.get("memory_gb")
    if memory_gb is not None and (type(memory_gb) is not int or not 1 <= memory_gb <= 2_147_483_647):
        raise ValueError("总显存（GB）须为 1–2147483647 的整数")
    return {"model": model, "memory_gb": memory_gb}


def device_data(device):
    return {
        "id": device.pk,
        "server": device.server.name,
        "gpu_identifier": device.gpu_identifier,
        "model": device.model,
        "memory_gb": device.memory_gb,
    }


@admin_api("POST")
def preview_maintenance(request):
    try:
        try:
            payload = json_object(request, maintenance_preview.FIELDS)
        except ValueError as failure:
            raise maintenance_preview.InvalidPreview("request", str(failure)) from None
        return JsonResponse(maintenance_preview.compute(payload, device_data))
    except maintenance_preview.InvalidPreview as failure:
        return JsonResponse({"code": "INVALID_INPUT", "message": str(failure),
                             "field_errors": failure.field_errors}, status=400)
    except Device.DoesNotExist:
        return error("DEVICE_NOT_FOUND", "设备不存在", 404)
    except Reservation.DoesNotExist as failure:
        return error("RESERVATION_NOT_FOUND", str(failure) or "找不到本卡已确认预约", 404)
    except (DatabaseError, RuntimeError):
        logging.getLogger(__name__).exception("Maintenance preview could not read its snapshot")
        return error("PREVIEW_UNAVAILABLE", "预览读取失败，请重试；原安排保持不变", 503)


@api_method("GET", suppress_session_cookie=True)
def search(request):
    _, denial = session_roles(request)
    if denial is not None:
        return denial
    try:
        # Outside an existing transaction, pin all business reads to one committed snapshot.
        outer_transaction = connection.in_atomic_block
        with transaction.atomic():
            if not outer_transaction:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            result = search_devices(request.GET, device_data)
        return JsonResponse(result)
    except InvalidSearch as failure:
        return JsonResponse({
            "code": "INVALID_INPUT",
            "message": str(failure),
            "field_errors": failure.field_errors,
        }, status=400)


def member_denial(request, message):
    roles, denial = session_roles(request)
    if denial is not None:
        return denial
    if "member" not in roles:
        return error("FORBIDDEN", message, 403)


def application_response(request, received_at, *, change_reservation_id=None):
    changing = change_reservation_id is not None
    denial = member_denial(request, "仅组员可修改预约" if changing else "仅组员可发起用卡申请")
    if denial is not None:
        return denial
    if not request.headers.get("X-CSRFToken"):
        return csrf_failure(request)
    if request.headers.get("X-Application-Account") != str(request.user.pk):
        form_name = "预约修改表单" if changing else "申请表单"
        return error("SESSION_CHANGED", f"登录账号已变更，请重新打开{form_name}", 409)
    if changing and not application.valid_device_id(change_reservation_id):
        return error("RESERVATION_NOT_FOUND", "找不到此预约", 404)

    try:
        payload = json_object(request, application.CHANGE_FIELDS if changing else application.APPLICATION_FIELDS)
    except ValueError as failure:
        return error("INVALID_INPUT", str(failure), 400)

    try:
        status, result = reservations.submit_application(
            payload, account_id=request.user.pk, received_at=received_at, change_reservation_id=change_reservation_id,
        )
        return JsonResponse(result, status=status)
    except application.InvalidApplication as failure:
        return JsonResponse({
            "code": "INVALID_INPUT",
            "message": str(failure),
            "field_errors": failure.field_errors,
        }, status=400)
    except reservations.RequestIdAlreadyUsed:
        return error("REQUEST_ID_ALREADY_USED", "该请求编号已使用", 409)
    except Reservation.DoesNotExist:
        return error("RESERVATION_NOT_FOUND", "找不到此预约", 404)


@api_method("POST", suppress_session_cookie=True)
def submit_application(request):
    return application_response(request, now())


def original_application(request, request_id, *, retry=False):
    from .recovery import application_data, response
    denial = member_denial(request, "仅组员可查看或重试本人的申请")
    if denial is not None:
        return denial
    binding = request.headers.get("X-Application-Account")
    if (retry or binding is not None) and binding != str(request.user.pk):
        return error("SESSION_CHANGED", "登录账号已变更，请重新打开原请求", 409)
    if retry and not request.headers.get("X-CSRFToken"):
        return csrf_failure(request)
    intake = ScheduledApplication.objects.filter(
        account_id=request.user.pk, request_id=request_id, start_mode__in=["scheduled", "now"],
    ).first()
    if intake is None:
        return error("APPLICATION_NOT_FOUND", "未找到原申请，结果仍未知", 404)
    if retry:
        try:
            payload = json_object(request, application.APPLICATION_FIELDS)
        except ValueError as failure:
            return error("INVALID_INPUT", str(failure), 400)
        if not application.same_payload(payload, intake.original_payload):
            return error("REQUEST_ID_ALREADY_USED", "该请求编号已使用", 409)
        status, result = response(intake)
        return JsonResponse(result, status=status)
    return JsonResponse(application_data(intake))


@api_method("GET", suppress_session_cookie=True)
def query_application(request, request_id):
    return original_application(request, request_id)


@api_method("POST", suppress_session_cookie=True)
def retry_application(request, request_id):
    return original_application(request, request_id, retry=True)


def wait_denial(request, *, writing=False):
    denial = member_denial(request, "仅组员可登记或查看本人等待")
    if denial is not None:
        return denial
    if writing and not request.headers.get("X-CSRFToken"):
        return csrf_failure(request)
    binding = request.headers.get("X-Application-Account")
    if (writing or binding is not None) and binding != str(request.user.pk):
        return error("SESSION_CHANGED", "登录账号已变更，请重新打开等待申请", 409)


@api_method("GET", suppress_session_cookie=True)
def wait_list(request):
    denial = wait_denial(request)
    if denial is not None:
        return denial
    if request.GET:
        return error("INVALID_INPUT", "等待列表不接受其他账号或筛选参数", 400)
    outer_transaction = connection.in_atomic_block
    with transaction.atomic():
        if not outer_transaction:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        checked_at = now()
        records = [waiting.wait_data(record, request_id=getattr(getattr(record, "join_request", None), "request_id", None))
                   for record in waiting.own_waits(request.user.pk, checked_at)]
        return JsonResponse({"server_time": checked_at.isoformat(),
                         "application_max_duration_minutes": settings.APPLICATION_MAX_DURATION_MINUTES, "waits": records})


@api_method("GET", suppress_session_cookie=True)
def claim_allocation_detail(request, allocation_id):
    denial = wait_denial(request)
    if denial is not None:
        return denial
    if request.GET:
        return error("INVALID_INPUT", "领取信息不接受账号或筛选参数", 400)
    record = ClaimAllocation.objects.filter(pk=allocation_id, wait__user_id=request.user.pk).select_related(
        "wait__device__server", "hold", "notification",
    ).first() if application.valid_device_id(allocation_id) else None
    if record is None:
        return error("CLAIM_ALLOCATION_NOT_FOUND", "找不到此领取分配", 404)
    checked_at = now()
    return JsonResponse({"server_time": checked_at.isoformat(), "allocation": waiting.allocation_data(record),
                         "message": record.result["message"] if record.result else (
                             "领取处理中" if record.received_at else "仅核对本次领取信息，尚未登记开始"),
                         "result": record.result,
                         "processing": record.active and record.received_at is not None,
                         "within_window": record.active and record.hold.status == "READY"
                         and record.visible_at <= checked_at < record.expires_at})


@api_method("POST", suppress_session_cookie=True)
def claim_allocation(request, allocation_id):
    denial = wait_denial(request, writing=True)
    if denial is not None:
        return denial
    if not application.valid_device_id(allocation_id):
        return error("CLAIM_ALLOCATION_NOT_FOUND", "找不到此领取分配", 404)
    try:
        json_object(request, set())
        status, result = claims.submit_claim(allocation_id, account_id=request.user.pk)
    except ValueError as failure:
        return error("INVALID_INPUT", str(failure), 400)
    except ClaimAllocation.DoesNotExist:
        return error("CLAIM_ALLOCATION_NOT_FOUND", "找不到此领取分配", 404)
    except PermissionError as failure:
        return error("FORBIDDEN", str(failure), 403)
    return JsonResponse(result, status=status)


@api_method("POST", suppress_session_cookie=True)
def submit_wait(request):
    denial = wait_denial(request, writing=True)
    if denial is not None:
        return denial
    try:
        payload = json_object(request, waiting.WAIT_FIELDS)
        status, result = waiting.join_wait(payload, account_id=request.user.pk)
    except application.InvalidApplication as failure:
        return JsonResponse({"code": "INVALID_INPUT", "message": str(failure),
                             "field_errors": failure.field_errors}, status=400)
    except ValueError as failure:
        return JsonResponse({"code": "INVALID_INPUT", "message": str(failure),
                             "field_errors": {"request": str(failure)}}, status=400)
    except waiting.RequestIdAlreadyUsed:
        return error("REQUEST_ID_ALREADY_USED", "该请求编号已使用", 409)
    except waiting.AccountNotMember:
        return error("FORBIDDEN", "仅当前有效组员可加入等待", 403)
    return JsonResponse(result, status=status)


def waits(request):
    if request.method == "GET":
        return wait_list(request)
    response = submit_wait(request)
    if response.status_code == 405:
        response["Allow"] = "GET, POST"
    return response


waits.suppress_session_cookie = True


@api_method("GET", suppress_session_cookie=True)
def query_wait_request(request, request_id):
    denial = wait_denial(request)
    if denial is not None:
        return denial
    receipt = WaitRequest.objects.filter(account_id=request.user.pk, request_id=request_id).first()
    if receipt is None:
        return error("WAIT_REQUEST_NOT_FOUND", "未找到原等待申请，结果仍未知", 404)
    return JsonResponse(waiting.request_data(receipt))


@api_method("POST", suppress_session_cookie=True)
def cancel_wait(request, wait_id):
    denial = wait_denial(request, writing=True)
    if denial is not None:
        return denial
    if not application.valid_device_id(wait_id):
        return error("WAIT_NOT_FOUND", "找不到此等待", 404)
    try:
        payload = json_object(request, wait_cancellations.CANCEL_FIELDS)
        status, result = wait_cancellations.cancel_wait(wait_id, account_id=request.user.pk, payload=payload)
    except ValueError as failure:
        return error("INVALID_INPUT", str(failure), 400)
    except DeviceWait.DoesNotExist:
        return error("WAIT_NOT_FOUND", "找不到此等待", 404)
    except wait_cancellations.RequestIdAlreadyUsed:
        return error("WAIT_CANCEL_REQUEST_ID_REUSED", "原取消请求编号已绑定其他目标或参数", 409)
    except PermissionError as failure:
        return error("FORBIDDEN", str(failure), 403)
    return JsonResponse(result, status=status)


@api_method("GET", suppress_session_cookie=True)
def query_wait_cancel_request(request, request_id):
    denial = wait_denial(request)
    if denial is not None:
        return denial
    if request.GET:
        return error("INVALID_INPUT", "取消回执不接受其他账号或筛选参数", 400)
    receipt = WaitCancelRequest.objects.filter(account_id=request.user.pk, request_id=request_id).first()
    if receipt is None:
        return error("WAIT_CANCEL_REQUEST_NOT_FOUND", "未找到原取消请求，结果仍未知；可按原编号和原参数重试", 404)
    return JsonResponse(wait_cancellations.request_data(receipt))


@api_method("GET", suppress_session_cookie=True)
def reservation_list(request):
    checked_at = now()
    denial = member_denial(request, "仅组员可查看本人的预约")
    if denial is not None:
        return denial
    binding = request.headers.get("X-Application-Account")
    if binding is not None and binding != str(request.user.pk):
        return error("SESSION_CHANGED", "登录账号已变更，请重新打开预约列表", 409)
    own_reservations = Reservation.objects.filter(user=request.user).select_related(
        "device__server", "scheduledapplication", "usage",
    ).annotate(start_pending=Exists(ReservationStartRequest.objects.filter(
        reservation_id=OuterRef("pk"), status=ReservationStartRequest.Status.PROCESSING,
        processing_deadline__gt=checked_at,
    ))).order_by("start_at", "pk")
    devices = Device.objects.select_related("server").order_by("server__name", "gpu_identifier")
    outer_transaction = connection.in_atomic_block
    with transaction.atomic():
        if not outer_transaction:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        return JsonResponse({
            "reservations": [
                starts.registration_data(item, checked_at, pending=item.start_pending) for item in own_reservations
            ],
            "devices": [
                {"id": item.pk, "server": item.server.name, "gpu_identifier": item.gpu_identifier,
                 "memory_gb": item.memory_gb}
                for item in devices
            ],
            "server_time": checked_at.isoformat(),
            "start_processing_seconds": settings.RESERVATION_START_PROCESSING.total_seconds(),
        })


@api_method("PATCH", suppress_session_cookie=True)
def change_reservation(request, reservation_id):
    return application_response(request, now(), change_reservation_id=reservation_id)


@api_method("POST", suppress_session_cookie=True)
def cancel_reservation(request, reservation_id):
    denial = member_denial(request, "仅组员可取消预约")
    if denial is not None:
        return denial
    if not request.headers.get("X-CSRFToken"):
        return csrf_failure(request)
    if request.headers.get("X-Application-Account") != str(request.user.pk):
        return error("SESSION_CHANGED", "登录账号已变更，请重新打开预约列表", 409)
    if not application.valid_device_id(reservation_id):
        return error("RESERVATION_NOT_FOUND", "找不到此预约", 404)

    try:
        version = json_object(request, {"version"}).get("version")
    except ValueError as failure:
        return error("INVALID_INPUT", str(failure), 400)
    if not application.valid_device_id(version):
        return error("INVALID_INPUT", "请提供有效的预约版本", 400)

    try:
        status, result = cancellations.cancel_reservation(
            reservation_id, account_id=request.user.pk, version=version,
        )
    except Reservation.DoesNotExist:
        return error("RESERVATION_NOT_FOUND", "找不到此预约", 404)
    return JsonResponse(result, status=status)


@api_method("POST", suppress_session_cookie=True)
def start_reservation(request, reservation_id):
    denial = member_denial(request, "仅组员可登记开始")
    if denial is not None:
        return denial
    if not request.headers.get("X-CSRFToken"):
        return csrf_failure(request)
    if request.headers.get("X-Application-Account") != str(request.user.pk):
        return error("SESSION_CHANGED", "登录账号已变更，请重新打开预约列表", 409)
    if not application.valid_device_id(reservation_id):
        return error("RESERVATION_NOT_FOUND", "找不到此预约", 404)
    try:
        payload = json_object(request, starts.START_FIELDS)
        status, result = starts.submit_start(reservation_id, account_id=request.user.pk, payload=payload)
    except application.InvalidApplication as failure:
        return JsonResponse({
            "code": "INVALID_INPUT", "message": str(failure), "field_errors": failure.field_errors,
        }, status=400)
    except ValueError as failure:
        return error("INVALID_INPUT", str(failure), 400)
    except Reservation.DoesNotExist:
        return error("RESERVATION_NOT_FOUND", "找不到此预约", 404)
    return JsonResponse(result, status=status)


@api_method("GET", suppress_session_cookie=True)
def usage_list(request):
    denial = member_denial(request, "仅组员可查看本人的用卡记录")
    if denial is not None:
        return denial
    binding = request.headers.get("X-Application-Account")
    if binding is not None and binding != str(request.user.pk):
        return error("SESSION_CHANGED", "登录账号已变更，请重新打开用卡列表", 409)
    records = uses.own_uses(request.user.pk).order_by("-start_at", "-pk")
    checked_at = now()
    return JsonResponse({"uses": [uses.use_data(usage, checked_at=checked_at) for usage in records]})


@api_method("GET", suppress_session_cookie=True)
def notification_list(request, notification_id=None):
    roles, denial = session_roles(request)
    if denial is not None:
        return denial
    binding = request.headers.get("X-Application-Account")
    if binding is not None and binding != str(request.user.pk):
        return error("SESSION_CHANGED", "登录账号已变更，请重新打开通知", 409)
    with transaction.atomic():
        checked_at = now()
        records = notifications.inbox(request.user.pk, roles)
        if notification_id is not None:
            record = records.filter(pk=notification_id).first() if application.valid_device_id(notification_id) else None
            if record is None:
                return error("NOTIFICATION_NOT_FOUND", "找不到此通知", 404)
            return JsonResponse(notifications.notification_data(record, checked_at, detail=True))
        records = list(records)
        contacts = notifications.current_contacts(records)
        return JsonResponse({"server_time": checked_at.isoformat(), "notifications": [
            notifications.notification_data(record, checked_at, contacts_context=contacts) for record in records
        ]})


def usage_response(request, usage_id, *, updating_estimate=False, extending=False, received_at=None):
    denial = member_denial(request, "仅组员可操作本人的用卡记录")
    if denial is not None:
        return denial
    if not request.headers.get("X-CSRFToken"):
        return csrf_failure(request)
    if request.headers.get("X-Application-Account") != str(request.user.pk):
        return error("SESSION_CHANGED", "登录账号已变更，请重新打开用卡列表", 409)
    if not application.valid_device_id(usage_id):
        return error("USE_NOT_FOUND", "找不到此用卡记录", 404)
    try:
        if extending:
            payload = json_object(request, uses.EXTENSION_FIELDS)
            status, result = uses.extend_use(usage_id, account_id=request.user.pk, payload=payload, received_at=received_at)
            return JsonResponse(result, status=status)
        elif updating_estimate:
            payload = json_object(request, {"estimated_end_at"})
            estimate = uses.estimated_end(payload)
            result = uses.update_estimate(usage_id, account_id=request.user.pk, estimate=estimate)
        else:
            json_object(request, set())
            result = uses.release_use(usage_id, account_id=request.user.pk)
    except DeviceUse.DoesNotExist:
        return error("USE_NOT_FOUND", "找不到此用卡记录", 404)
    except uses.UsageActionError as failure:
        return error(failure.code, str(failure), failure.status)
    except ValueError as failure:
        return error("INVALID_INPUT", str(failure), 400)
    return JsonResponse(result)


@api_method("PATCH", suppress_session_cookie=True)
def update_usage_estimate(request, usage_id):
    return usage_response(request, usage_id, updating_estimate=True)


@api_method("POST", suppress_session_cookie=True)
def release_usage(request, usage_id):
    return usage_response(request, usage_id)


@api_method("POST", suppress_session_cookie=True)
def extend_usage(request, usage_id):
    received_at = now()
    return usage_response(request, usage_id, extending=True, received_at=received_at)


@admin_api("GET")
def device_list(request):
    devices = [
        device_data(device)
        for device in Device.objects.select_related("server").order_by("server__name", "gpu_identifier")
    ]
    return JsonResponse({
        "servers": list(Server.objects.order_by("name").values_list("name", flat=True)),
        "devices": devices,
    })


@admin_api("POST")
def register(request):
    try:
        payload = json_object(request, REGISTRATION_FIELDS)
        server = text_field(payload, "server", "所属服务器", required=True)
        gpu_identifier = text_field(payload, "gpu_identifier", "GPU 标识", required=True)
        details = optional_fields(payload)
    except ValueError as failure:
        return error("INVALID_INPUT", str(failure), 400)

    device, created = register_device(server=server, gpu_identifier=gpu_identifier, **details)
    if not created:
        return JsonResponse({
            "code": "DEVICE_ALREADY_REGISTERED",
            "message": "该服务器下的 GPU 已登记",
            "device": device_data(device),
        }, status=409)
    return JsonResponse({"device": device_data(device)}, status=201)


@admin_api("PATCH")
def update_missing(request, device_id):
    try:
        details = optional_fields(json_object(request, DETAIL_FIELDS))
    except ValueError as failure:
        return error("INVALID_INPUT", str(failure), 400)

    if not 1 <= device_id <= 9_223_372_036_854_775_807:
        return error("DEVICE_NOT_FOUND", "设备不存在", 404)
    try:
        device, filled_fields, unchanged_fields = fill_missing_fields(device_id, **details)
    except Device.DoesNotExist:
        return error("DEVICE_NOT_FOUND", "设备不存在", 404)

    message = "已补填设备资料" if filled_fields else "没有需要补填的资料"
    if unchanged_fields:
        retained = [f"{FIELD_LABELS[field]}没改，保留原值" for field in unchanged_fields]
        message = "。".join([message, *retained])
    return JsonResponse({
        "device": device_data(device),
        "filled_fields": filled_fields,
        "unchanged_fields": unchanged_fields,
        "message": message,
    })
