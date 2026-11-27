"""Session-bound HTTP endpoints for independent coordination."""
from functools import wraps
import logging

from django.db import transaction, DatabaseError, connection
from django.db.models import F
from django.http import JsonResponse
from django.utils.timezone import now

from accounts.views import api_method, session_roles, csrf_failure, error, device_session_binding
from django.utils.crypto import constant_time_compare
from . import coordination, maintenance
from .models import CoordinationPlan, CoordinationRequest
from .views import json_object

SAVE_FIELDS={"request_id","kind","reason","adjustments","device_id","wait_ids","queue_token","expected_version"}
ACTION_FIELDS={"transfer":{"request_id","expected_version","expected_coordinator_revision","coordinator_id"},
    "execute":{"request_id","expected_version","expected_coordinator_revision"},
    "decision":{"request_id","expected_version","expected_decision_revision","decision"}}


def endpoint(method,role=None):
    def decorate(view):
        @api_method(method,suppress_session_cookie=True)
        @wraps(view)
        def call(request,*args,**kwargs):
            roles,denial=session_roles(request)
            if denial: return denial
            if role and role not in roles: return error("FORBIDDEN","当前账号无协调操作权限",403)
            if request.headers.get("X-Application-Account")!=str(request.user.pk): return error("SESSION_CHANGED","登录账号已变化",409)
            if method=="POST":
                if not request.headers.get("X-CSRFToken"): return csrf_failure(request)
                binding=request.headers.get("X-Device-Session")
                if ("admin" in roles or binding is not None) and not constant_time_compare(binding or "",device_session_binding(request)):
                    return error("SESSION_CHANGED","登录会话已变化",409)
            try: return view(request,*args,**kwargs)
            except maintenance.CoordinationError as failure: return JsonResponse(failure.result,status=failure.status)
            except CoordinationPlan.DoesNotExist: return error("PLAN_NOT_FOUND","协调方案不存在",404)
            except (ValueError,TypeError,KeyError) as failure: return error("INVALID_INPUT",str(failure),400)
            except DatabaseError:
                logging.getLogger(__name__).exception("Coordination write result unknown")
                return error("COORDINATION_UNAVAILABLE","写入结果尚未确认，请保留原编号核对",503)
        return call
    return decorate


def snapshot(func):
    outer=connection.in_atomic_block
    with transaction.atomic():
        if not outer:
            with connection.cursor() as cursor: cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        return func()


@endpoint("GET","admin")
def options(request):
    return JsonResponse(snapshot(coordination.options))


@endpoint("GET","admin")
def plan_list(request):
    return JsonResponse(snapshot(lambda:{"plans":[coordination.plan_data(p) for p in CoordinationPlan.objects.order_by("-pk")]}))


@endpoint("POST","admin")
def create(request):
    payload=json_object(request,SAVE_FIELDS-{"expected_version"})
    status,result=coordination.perform("create",payload,request.user.pk)
    return JsonResponse(result,status=status)


def plans(request):
    return plan_list(request) if request.method=="GET" else create(request)
plans.suppress_session_cookie=True


@endpoint("GET","admin")
def detail(request,plan_id):
    return JsonResponse(snapshot(lambda:coordination.plan_data(CoordinationPlan.objects.get(pk=plan_id))))


@endpoint("POST","admin")
def version(request,plan_id):
    status,result=coordination.perform("version",json_object(request,SAVE_FIELDS),request.user.pk,plan_id)
    return JsonResponse(result,status=status)


def action(operation,role):
    @endpoint("POST",role)
    def submit(request,plan_id):
        received=now()
        status,result=coordination.perform(operation,json_object(request,ACTION_FIELDS[operation]),request.user.pk,plan_id,received)
        return JsonResponse(result,status=status)
    return submit


transfer=action("transfer","admin")
execute=action("execute","admin")
decision=action("decision","member")


@endpoint("GET","member")
def confirmations(request):
    def read():
        plans=CoordinationPlan.objects.filter(versions__number=F("current_version"),versions__decisions__user_id=request.user.pk).distinct().order_by("-pk")
        return {"plans":[coordination.plan_data(p,request.user.pk,False) for p in plans]}
    return JsonResponse(snapshot(read))


@endpoint("GET")
def receipt(request,request_id):
    row=CoordinationRequest.objects.filter(actor_id=request.user.pk,request_id=request_id).first()
    if row is None: return error("REQUEST_NOT_FOUND","未找到本人的原请求",404)
    role="member" if row.operation=="decision" else "admin"
    if role not in session_roles(request)[0]: return error("FORBIDDEN","当前账号已无原操作资格",403)
    if row.result is None: coordination.settle(row); row.refresh_from_db()
    return JsonResponse({"request_id":str(row.request_id),"operation":row.operation,"plan_id":row.plan_id,"original_payload":row.original_payload,
        "http_status":row.http_status,"result":row.result or {"request_id":str(row.request_id),"code":"PROCESSING","message":"等待在先申请结案"}})
