"""HTTP identity boundaries for maintenance coordination."""
import logging
from functools import wraps

from django.db import DatabaseError, transaction
from django.db.models import F, Q
from django.http import JsonResponse
from django.utils.timezone import now

from accounts.views import api_method, csrf_failure, error
from . import faults, maintenance, maintenance_preview
from .models import Device, DeviceIssue, FaultRequest, MaintenancePlan, MaintenanceVersion, Reservation
from .views import admin_api, json_object, member_denial


def handled(view):
    @wraps(view)
    def call(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except maintenance.CoordinationError as failure:
            return JsonResponse(failure.result, status=failure.status)
        except maintenance_preview.InvalidPreview as failure:
            return JsonResponse({"code": "INVALID_INPUT", "message": str(failure), "field_errors": failure.field_errors}, status=400)
        except (MaintenancePlan.DoesNotExist, MaintenanceVersion.DoesNotExist):
            return error("PLAN_NOT_FOUND", "维护方案不存在", 404)
        except Device.DoesNotExist:
            return error("DEVICE_NOT_FOUND", "设备不存在", 404)
        except Reservation.DoesNotExist:
            return error("RESERVATION_NOT_FOUND", "原预约不存在", 404)
        except ValueError as failure:
            return error("INVALID_INPUT", str(failure), 400)
        except DatabaseError:
            logging.getLogger(__name__).exception("Maintenance coordination transaction failed")
            return error("COORDINATION_UNAVAILABLE", "协调结果尚未确认，请核对原请求或读取最新记录后再操作", 503)
    return call


def read_plan(plan_id, member_id=None, history=False):
    # Version, opinions and activated state must come from one committed snapshot.
    from django.db import connection
    outer_transaction = connection.in_atomic_block
    with transaction.atomic():
        if not outer_transaction:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        return maintenance.plan_data(MaintenancePlan.objects.get(pk=plan_id), member_id, history)


@admin_api("GET")
@handled
def plan_list(request):
    return JsonResponse({"plans": [read_plan(pk) for pk in MaintenancePlan.objects.order_by("-pk").values_list("pk", flat=True)]})


@admin_api("POST")
@handled
def plan_create(request):
    payload = json_object(request, maintenance_preview.FIELDS | {"request_id"})
    pk = maintenance.save_plan(payload, request.user.pk)
    return JsonResponse(read_plan(pk, history=True), status=200)


def plans(request):
    return plan_list(request) if request.method == "GET" else plan_create(request)


plans.suppress_session_cookie = True


@admin_api("GET")
@handled
def detail(request, plan_id):
    return JsonResponse(read_plan(plan_id, history=True))


@admin_api("POST")
@handled
def version(request, plan_id):
    payload = json_object(request, maintenance_preview.FIELDS | {"request_id", "expected_version"})
    pk = maintenance.save_plan(payload, request.user.pk, plan_id)
    return JsonResponse(read_plan(pk, history=True))


@admin_api("POST")
@handled
def activate(request, plan_id):
    received_at = now()
    payload = json_object(request, {"request_id", "expected_version"})
    result = maintenance.activate(plan_id, payload, request.user.pk, received_at)
    return JsonResponse(result, status=200 if result["code"] == "MAINTENANCE_ACTIVE" else 409)


def member_check(request, write=False):
    denial = member_denial(request, "仅组员可核对本人的维护调整")
    if denial:
        return denial
    binding = request.headers.get("X-Application-Account")
    if (write or binding is not None) and binding != str(request.user.pk):
        return error("SESSION_CHANGED", "登录账号已变更，请重新打开本人确认", 409)
    if write and not request.headers.get("X-CSRFToken"):
        return csrf_failure(request)


@api_method("GET", suppress_session_cookie=True)
@handled
def confirmations(request):
    denial = member_check(request)
    if denial:
        return denial
    from django.db import connection
    outer_transaction = connection.in_atomic_block
    with transaction.atomic():
        if not outer_transaction:
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        ids = list(MaintenancePlan.objects.filter(versions__number=F("current_version"),
            versions__decisions__member_id=request.user.pk).order_by("-pk").values_list("pk", flat=True).distinct())
        result = {"plans": [read_plan(pk, request.user.pk) for pk in ids]}
    return JsonResponse(result)


@api_method("POST", suppress_session_cookie=True)
@handled
def decision(request, plan_id):
    denial = member_check(request, True)
    if denial:
        return denial
    payload = json_object(request, {"expected_version", "decision_revision", "decision"})
    maintenance.decide(plan_id, payload, request.user.pk)
    return JsonResponse(read_plan(plan_id, request.user.pk))


@admin_api("GET")
@handled
def fault_list(request):
    checked_at = now()
    records = DeviceIssue.objects.filter(kind="FAULT").order_by("-start_at", "-pk")
    devices = Device.objects.select_related("server").order_by("server__name", "gpu_identifier")
    return JsonResponse({"faults": [faults.fault_data(issue, checked_at) for issue in records],
                         "devices": [maintenance.device_snapshot(device) for device in devices]})


@admin_api("POST")
@handled
def fault_report(request):
    payload = json_object(request, {"request_id", "device_id", "reason"})
    status, result = faults.change_fault(payload, request.user.pk)
    return JsonResponse(result, status=status)


def fault_collection(request):
    return fault_list(request) if request.method == "GET" else fault_report(request)


fault_collection.suppress_session_cookie = True


@admin_api("POST")
@handled
def fault_repair(request, issue_id):
    payload = json_object(request, {"request_id", "repair_result"})
    status, result = faults.change_fault(payload, request.user.pk, issue_id=issue_id)
    return JsonResponse(result, status=status)


@admin_api("GET")
@handled
def fault_receipt(request, request_id):
    original = FaultRequest.objects.filter(actor_id=request.user.pk, request_id=request_id).first()
    if original is None:
        return error("FAULT_REQUEST_NOT_FOUND", "未找到本人的原故障请求", 404)
    return JsonResponse({"request_id": str(request_id), "issue_id": original.target_issue_id,
        "original_payload": original.original_payload, "http_status": original.http_status, "result": original.result})

# 4.4: the actor, original UUID and original usage are bound independently.
@admin_api("GET")
@handled
def release_verification_list(request):
    from .release_verification import case_data
    from .models import DeviceUse
    from django.db import connection
    from django.db.models import OuterRef, Subquery
    if request.headers.get('X-Application-Account') != str(request.user.pk):
        return error('SESSION_CHANGED', '登录账号已变更，请重新打开核实记录', 409)
    outer = connection.in_atomic_block
    with transaction.atomic():
        if not outer:
            with connection.cursor() as cursor:
                cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        latest_id = DeviceUse.objects.filter(device_id=OuterRef('device_id')).order_by('-start_at', '-pk').values('pk')[:1]
        rows = DeviceUse.objects.filter(Q(pk=Subquery(latest_id)) | Q(released_at__isnull=True) | Q(release_pending_verification=True)
            | Q(verification_version__gt=0)).select_related('device__server', 'reservation').order_by('-pk')
        return JsonResponse({'uses': [case_data(row) for row in rows]})


@admin_api('POST')
@handled
def release_verification_action(request, usage_id, operation):
    from .release_verification import change
    if request.headers.get('X-Application-Account') != str(request.user.pk):
        return error('SESSION_CHANGED', '登录账号已变更，请重新打开核实记录', 409)
    fields = {'request_id', 'expected_version', 'expected_released_at'}
    fields |= {'reason'} if operation == 'mark' else {'evidence', 'task_finished', 'gpu_free'} if operation == 'verify' else set()
    status, result = change(usage_id, operation, json_object(request, fields), request.user.pk)
    return JsonResponse(result, status=status)


@admin_api('GET')
@handled
def release_verification_receipt(request, request_id):
    from .models import ReleaseVerificationRequest
    if request.headers.get('X-Application-Account') != str(request.user.pk):
        return error('SESSION_CHANGED', '登录账号已变更，请重新打开核实记录', 409)
    from .release_verification import public_result
    original = ReleaseVerificationRequest.objects.filter(actor_id=request.user.pk, request_id=request_id).first()
    if original is None:
        return error('VERIFICATION_REQUEST_NOT_FOUND', '未找到本人的原核实请求', 404)
    return JsonResponse({'request_id': str(request_id), 'usage_id': original.usage_id, 'operation': original.operation,
        'original_payload': original.original_payload, 'http_status': original.http_status, 'result': public_result(original.result)})
