"""Independent, member-approved arrangement changes. Drafts own no resources."""
from datetime import datetime
from types import SimpleNamespace
from math import isfinite

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction, connection, OperationalError
from django.utils.timezone import now

from . import intake, maintenance, reservations
from .application import same_payload
from .maintenance import fail, identity, request_uuid, expected_number, device_snapshot
from .maintenance_preview import period
from .models import (Device, DeviceWait, Reservation, CoordinationPlan, CoordinationVersion,
    CoordinationDecision, CoordinationDecisionHistory, CoordinationRequest, CoordinationTransfer)
from .search import parse_memory

ORDER = ("effective_order", "registered_at", "sequence", "pk")
EDITABLE = ("WAITING", "AFFECTED")
ACTIVE_QUEUE = (*EDITABLE, "READY", "PROCESSING")


def bound_transaction(deadline):
    remaining=max(1,min(2_147_483_647,int((deadline-now()).total_seconds()*1000)))
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('statement_timeout', %s, true), set_config('transaction_timeout', %s, true)",
            [str(remaining),str(remaining)])


def validate_json(value,depth=0):
    if depth>64: fail("INVALID_INPUT","输入嵌套过深",400)
    if isinstance(value,str):
        try:
            value.encode("utf-8")
            if "\x00" in value:raise ValueError()
        except (UnicodeError,ValueError):fail("INVALID_INPUT","输入含无效文本",400)
    elif isinstance(value,dict):
        for key,item in value.items():
            if not isinstance(key,str):fail("INVALID_INPUT","JSON字段名须为文本",400)
            validate_json(key,depth+1);validate_json(item,depth+1)
    elif isinstance(value,list):
        for item in value:validate_json(item,depth+1)
    elif type(value) is float and not isfinite(value):fail("INVALID_INPUT","输入数值须为有限数",400)
    elif value is not None and type(value) not in (bool,int,float):fail("INVALID_INPUT","请提交有效JSON内容",400)


def queue_token(device):
    return f"{device.pk}:{device.queue_generation}"


def wait_snapshot(row):
    return {"wait_id": row.pk, "user_id": row.user_id, "device_id": row.device_id,
        "status": row.status, "registered_at": row.registered_at.isoformat() if row.registered_at else None,
        "sequence": row.sequence, "duration_minutes": row.duration_minutes, "effective_order": row.effective_order}


def reservation_snapshot(row):
    minimum = reservations.reservation_minimum(row)
    return {"reservation_id": row.pk, "user_id": row.user_id, "expected_version": row.version,
        "device_id": row.device_id, "start_at": row.start_at.isoformat(), "end_at": row.end_at.isoformat(),
        "minimum_memory_gb": format(minimum, "f") if minimum is not None else None, "status": row.status}


def options():
    devices = list(Device.objects.select_related("server").order_by("pk"))
    return {"devices": [device_snapshot(d) for d in devices],
        "reservations": [reservation_snapshot(r) for r in Reservation.objects.filter(status="CONFIRMED", started_at__isnull=True, start_at__gt=now()).order_by("pk")],
        "queues": [{"device_id": d.pk, "queue_token": queue_token(d),
            "waits": [wait_snapshot(w) for w in DeviceWait.objects.filter(device=d, status__in=(*EDITABLE,"READY","PROCESSING")).order_by(*ORDER)]} for d in devices],
        "administrators": list(get_user_model().objects.filter(is_active=True, groups__name="admin").order_by("pk").values("id","username"))}


def stale(version):
    if version.device_id is not None:
        return version.queue_token != queue_token(Device.objects.get(pk=version.device_id))
    current={r.pk:r for r in Reservation.objects.filter(pk__in=[r["reservation_id"] for r in version.before])}
    return any(r["reservation_id"] not in current or reservation_snapshot(current[r["reservation_id"]])!=r for r in version.before)


def version_data(version, member_id=None):
    visible = lambda rows: rows if member_id is None else [r for r in rows if r["user_id"] == member_id]
    decisions = version.decisions.order_by("user_id")
    if member_id is not None:
        decisions = decisions.filter(user_id=member_id)
    return {"id": version.pk, "number": version.number, "reason": version.reason,
        "before": visible(version.before), "after": visible(version.after),
        "affected_user_ids": version.affected_user_ids if member_id is None else [member_id],
        "queue_token": version.queue_token if member_id is None else None,
        "created_at": version.created_at.isoformat(),
        "decisions": [{"user_id": d.user_id, "decision": d.decision, "revision": d.revision,
            "history": [{"revision": h.revision, "decision": h.value, "created_at": h.created_at.isoformat()} for h in d.history.order_by("revision")]} for d in decisions]}


def plan_data(plan, member_id=None, history=True):
    v = plan.versions.get(number=plan.current_version)
    if member_id is not None and member_id not in v.affected_user_ids:
        fail("FORBIDDEN", "只能查看本人涉及的协调方案", 403)
    states = list(v.decisions.values_list("decision", flat=True))
    status = "APPLIED" if plan.applied_at else "STALE" if stale(v) else "DISPUTED" if "DISAGREE" in states else "PENDING" if "PENDING" in states else "READY"
    return {"id": plan.pk, "kind": plan.kind, "status": status, "coordinator_id": plan.coordinator_id,
        "coordinator_revision": plan.coordinator_revision, "current_version": version_data(v,member_id),
        "history": [version_data(old,member_id) for old in plan.versions.order_by("number")] if history and member_id is None else [],
        **({"transfers": list(plan.transfers.order_by("revision").values("previous_id","coordinator_id","actor_id","revision"))} if member_id is None else {})}


def replay(actor_id, rid, operation, payload, plan_id):
    old = CoordinationRequest.objects.filter(actor_id=actor_id, request_id=rid).first()
    if old and (old.operation != operation or old.plan_id != plan_id and operation != "create" or not same_payload(old.original_payload,payload)):
        fail("REQUEST_ID_ALREADY_USED", "该原编号已绑定其他操作或参数")
    return old


def content(payload, devices):
    kind = payload.get("kind")
    reason = payload.get("reason")
    if kind not in ("RESERVATION","WAIT_ORDER") or not isinstance(reason,str) or not reason.strip() or len(reason)>10000:
        fail("INVALID_INPUT", "请选择方案类型并填写调整原因",400)
    if kind == "WAIT_ORDER":
        if type(payload.get("device_id")) is not int or payload["device_id"] <= 0:
            fail("INVALID_INPUT", "设备编号须为正整数",400)
        device = devices.get(payload.get("device_id"))
        ids = payload.get("wait_ids")
        if device is None or not isinstance(ids,list) or not ids or any(type(x) is not int for x in ids) or len(set(ids)) != len(ids):
            fail("INVALID_INPUT", "请提交完整的本卡可改队列",400)
        rows = list(DeviceWait.objects.filter(device=device,status__in=EDITABLE).order_by(*ORDER).select_for_update())
        if payload.get("queue_token") != queue_token(device) or set(ids) != {r.pk for r in rows}:
            fail("STALE_QUEUE", "队列已经变化，请刷新并把全部当前等待纳入新版")
        by_id = {r.pk:r for r in rows}
        before=[{**wait_snapshot(r),"position":index} for index,r in enumerate(rows,1)]
        after=[{**wait_snapshot(by_id[i]),"position":index} for index,i in enumerate(ids,1)]
        return kind, reason.strip(), before, after, device
    raw = payload.get("adjustments")
    if not isinstance(raw,list) or not raw or any(not isinstance(r,dict) for r in raw):
        fail("INVALID_INPUT", "请选择至少一笔原预约",400)
    ids = [expected_number(r,"reservation_id") for r in raw]
    if len(ids)!=len(set(ids)):
        fail("INVALID_INPUT", "预约不能重复",400)
    records = {r.pk:r for r in Reservation.objects.filter(pk__in=ids).order_by("pk").select_for_update()}
    before, after = [], []
    for row in raw:
        original = records.get(row["reservation_id"])
        if original is None:
            fail("STALE_RESERVATION", "原预约不存在")
        if original.version != expected_number(row) or original.status!="CONFIRMED":
            fail("STALE_RESERVATION", "原预约已变化，请重新选取")
        if original.started_at is not None or original.start_at <= now():
            fail("RESERVATION_NOT_EDITABLE", "原预约已到点或开始")
        if type(row.get("device_id")) is not int or row["device_id"] <= 0:
            fail("INVALID_INPUT", "设备编号须为正整数",400)
        if row.keys()-{"reservation_id","expected_version","device_id","start_at","end_at","minimum_memory_gb"}:
            fail("INVALID_INPUT","预约调整含未知字段",400)
        try: start,end=period(row)
        except ValueError:
            fail("INVALID_INPUT", "请输入带时区的有效起止时间",400)
        target=devices.get(row.get("device_id"))
        minimum=reservations.reservation_minimum(original)
        raw_minimum=row.get("minimum_memory_gb")
        if type(raw_minimum) in (int,float): raw_minimum=str(raw_minimum)
        supplied=parse_memory(raw_minimum) if raw_minimum is not None else minimum
        if target is None or supplied is None or minimum is not None and supplied!=minimum:
            fail("INVALID_INPUT","请沿用原最低显存；缺失时须补填并经本人确认",400)
        before.append(reservation_snapshot(original))
        after.append({"reservation_id":original.pk,"user_id":original.user_id,"expected_version":original.version,
            "device_id":target.pk,"start_at":start.isoformat(),"end_at":end.isoformat(),"minimum_memory_gb":format(supplied,"f")})
    return kind,reason.strip(),before,after,None


def lock_set(payload, plan_id, actor_id):
    plan = CoordinationPlan.objects.filter(pk=plan_id).first() if plan_id else None
    v=plan.versions.get(number=plan.current_version) if plan else None
    raw=payload.get("adjustments",[]) if payload.get("kind") == "RESERVATION" else []
    ids={r.get("reservation_id") for r in raw if isinstance(r,dict)}
    if v and plan.kind=="RESERVATION": ids.update(r["reservation_id"] for r in v.before)
    seeds=list(Reservation.objects.filter(pk__in=ids).values("id","device_id","user_id"))
    gpu_ids={r["device_id"] for r in seeds}
    gpu_ids.update(r.get("device_id") for r in raw if isinstance(r,dict) and type(r.get("device_id")) is int)
    if type(payload.get("device_id")) is int: gpu_ids.add(payload["device_id"])
    if v:
        gpu_ids.update(r["device_id"] for r in v.before+v.after)
    users={actor_id, *(r["user_id"] for r in seeds)}
    users.update(get_user_model().objects.filter(is_active=True,groups__name="admin").values_list("pk",flat=True))
    if v: users.update(v.affected_user_ids); users.add(plan.coordinator_id)
    if v and v.device_id is not None:
        users.update(DeviceWait.objects.filter(device_id=v.device_id,status__in=ACTIVE_QUEUE).values_list("user_id",flat=True))
    if payload.get("kind")=="WAIT_ORDER" and type(payload.get("device_id")) is int:
        users.update(DeviceWait.objects.filter(device_id=payload["device_id"],status__in=EDITABLE).values_list("user_id",flat=True))
    if type(payload.get("coordinator_id")) is int: users.add(payload["coordinator_id"])
    return gpu_ids,users,seeds


def current_check(plan,payload):
    if plan.applied_at: fail("PLAN_ALREADY_APPLIED","方案已经生效")
    if plan.current_version != expected_number(payload): fail("STALE_VERSION","已有新版，请核对后明确重新提交")
    return plan.versions.get(number=plan.current_version)


def save_version(payload, actor_id, devices, plan=None):
    if plan: current_check(plan,payload)
    kind,reason,before,after,device=content(payload,devices)
    if plan and kind != plan.kind: fail("INVALID_INPUT","不能改变方案类型",400)
    if plan is None:
        plan=CoordinationPlan.objects.create(kind=kind,created_by_id=actor_id,coordinator_id=actor_id)
    else:
        plan.current_version+=1
        plan.save(update_fields=["current_version"])
    affected=sorted({r["user_id"] for r in before+after})
    version=CoordinationVersion.objects.create(plan=plan,number=plan.current_version,reason=reason,before=before,after=after,
        affected_user_ids=affected,device=device,queue_token=queue_token(device) if device else None,created_at=now())
    CoordinationDecision.objects.bulk_create([CoordinationDecision(version=version,user_id=i) for i in affected])
    return plan


def recusal(plan,v,actor_id,users):
    admins=set(get_user_model().objects.filter(is_active=True,groups__name="admin").values_list("pk",flat=True))
    identity(users[plan.coordinator_id],"admin")
    if plan.coordinator_id != actor_id: fail("COORDINATOR_REQUIRED","只有当前承接协调人可以执行")
    if actor_id in v.affected_user_ids and len(admins)>1:
        fail("ADMIN_RECUSAL_REQUIRED","本人涉及安排，须真实转交未涉及本方案的有效管理员")
    if actor_id in v.affected_user_ids and plan.kind=="WAIT_ORDER":
        before=[r["wait_id"] for r in v.before]; after=[r["wait_id"] for r in v.after]
        for row in v.before:
            if row["user_id"] != actor_id: continue
            wait_id=row["wait_id"]
            if not set(before[:before.index(wait_id)]).issubset(set(after[:after.index(wait_id)])):
                fail("SELF_PRIORITY_FORBIDDEN","唯一管理员也不能越过原先排在本人前的成员")


def execute_changes(plan,v,receipt,devices,users):
    if stale(v): fail("STALE_QUEUE" if plan.kind=="WAIT_ORDER" else "STALE_RESERVATION","队列或原安排变化已使旧版挂起，请修订并全员重新确认")
    recusal(plan,v,receipt.actor_id,users)
    if v.decisions.exclude(decision="AGREE").exists(): fail("CONFIRMATIONS_REQUIRED","当前版须受影响成员逐人同意")
    checked=now()
    if receipt.deadline<=checked: fail("EXECUTION_TIMEOUT","执行请求已超时，请核对后用新编号提交")
    if plan.kind=="WAIT_ORDER":
        # Published waiters retain their slots in the full active cohort when
        # returning. Normalize legacy zeros without changing that cohort order;
        # only the editable slots receive the member-approved permutation.
        cohort=list(DeviceWait.objects.filter(device_id=v.device_id,status__in=ACTIVE_QUEUE).order_by("pk").select_for_update())
        cohort.sort(key=lambda r:(r.effective_order,r.registered_at is None,r.registered_at,r.sequence is None,r.sequence,r.pk))
        proposed=iter(row["wait_id"] for row in v.after)
        for position,row in enumerate(cohort,1):
            wait_id=next(proposed) if row.status in EDITABLE else row.pk
            DeviceWait.objects.filter(pk=wait_id).update(effective_order=position)
    else:
        originals={r.pk:r for r in Reservation.objects.filter(pk__in=[r["reservation_id"] for r in v.before]).order_by("pk").select_for_update()}
        changes=[]
        for before,after in zip(v.before,v.after):
            r=originals.get(before["reservation_id"])
            if r is None or reservation_snapshot(r)!=before: fail("STALE_RESERVATION","原预约已经变化，须改版重确认")
            start,end=datetime.fromisoformat(after["start_at"]),datetime.fromisoformat(after["end_at"])
            duration=(end-start).total_seconds()/60
            minimum=parse_memory(after["minimum_memory_gb"]); d=devices[after["device_id"]]
            if r.started_at or r.start_at<=checked or r.status!="CONFIRMED": fail("RESERVATION_NOT_EDITABLE","原预约已到点或开始")
            if start<=checked or start>receipt.received_at+settings.APPLICATION_ADVANCE_WINDOW: fail("INVALID_CHANGE_WINDOW","拟开始须在请求到达起7天内且仍为未来")
            if duration!=int(duration) or not 1<=duration<=settings.APPLICATION_MAX_DURATION_MINUTES: fail("INVALID_CHANGE_DURATION","时长须为1–480整数分钟")
            if d.memory_gb is None or d.model is None or d.memory_gb<minimum: fail("INSUFFICIENT_MEMORY","目标卡资料或最低显存不满足原申请")
            changes.append(SimpleNamespace(reservation_id=r.pk,owner_id=r.user_id,requires_confirmation=True,
                after={"device":{"id":d.pk},"start_at":start.isoformat(),"end_at":end.isoformat()}))
        # Reuse the conflict kernel without its maintenance interval.
        conflicts=reservation_conflicts(changes,checked)
        if conflicts: fail("ARRANGEMENT_CONFLICT","最新复检存在冲突，原安排保留",conflicts=conflicts)
        for after in v.after:
            reservations.confirm_change(SimpleNamespace(start_at=datetime.fromisoformat(after["start_at"]),end_at=datetime.fromisoformat(after["end_at"])),
                devices[after["device_id"]],originals[after["reservation_id"]],parse_memory(after["minimum_memory_gb"]),checked)
    if now()>=receipt.deadline: fail("EXECUTION_TIMEOUT","最终写入超时，整批原安排保留")
    plan.applied_at=checked; plan.save(update_fields=["applied_at"])


def reservation_conflicts(changes,checked):
    # The existing kernel always includes one maintenance interval. A zero-length
    # sentinel on a nonexistent GPU excludes that interval from conflict results.
    sentinel=SimpleNamespace(device_id=-1,start_at=checked,end_at=checked)
    return maintenance.batch_conflicts(sentinel,changes,{},checked)


def perform(operation,payload,actor_id,plan_id=None,received_at=None):
    validate_json(payload)
    rid=request_uuid(payload); received_at=received_at or now()
    old=replay(actor_id,rid,operation,payload,plan_id)
    if old: return settle(old) if old.result is None else (old.http_status,old.result)
    if operation=="execute":
        expected_number(payload); expected_number(payload,"expected_coordinator_revision")
        with transaction.atomic():
            bound_transaction(received_at+settings.APPLICATION_RECOVERY_WINDOW)
            intake.admission_lock()
            old=replay(actor_id,rid,operation,payload,plan_id)
            if old: receipt=old
            else:
                plan=CoordinationPlan.objects.get(pk=plan_id); v=plan.versions.get(number=plan.current_version)
                periods=[]
                if plan.kind=="RESERVATION":
                    for r in v.before+v.after:
                        periods.append((r["device_id"],datetime.fromisoformat(r["start_at"]),datetime.fromisoformat(r["end_at"])))
                    for r in Reservation.objects.filter(pk__in=[r["reservation_id"] for r in v.before]): periods.append((r.device_id,r.start_at,r.end_at))
                entry=intake.register(periods,received_at)
                receipt=CoordinationRequest.objects.create(actor_id=actor_id,request_id=rid,operation=operation,plan=plan,
                    original_payload=payload,received_at=received_at,deadline=received_at+settings.APPLICATION_RECOVERY_WINDOW,entry=entry)
        return settle(receipt)
    return mutate(operation,payload,actor_id,plan_id,rid,received_at)


def mutate(operation,payload,actor_id,plan_id,rid,received_at,receipt=None,scanning=False):
    while True:
        gpu_ids,account_ids,seeds=lock_set(payload,plan_id,actor_id)
        with transaction.atomic():
            if scanning:
                # Bound every lock acquisition, including writes and role/FK
                # locks. Each retry still starts with a fresh complete lock set.
                with connection.cursor() as cursor: cursor.execute("SET LOCAL lock_timeout = '1ms'")
            bound_transaction(receipt.deadline if receipt else received_at+settings.APPLICATION_RECOVERY_WINDOW)
            devices=reservations.lock_devices(gpu_ids)
            users={u.pk:u for u in get_user_model().objects.filter(pk__in=account_ids).order_by("pk").select_for_update(no_key=True)}
            # User locks protect activation/deactivation. The administrator group
            # blocks new memberships through its FK; membership locks also block
            # removals, which do not otherwise lock the parent account/group.
            groups=list(Group.objects.filter(name__in=("admin","member") if operation=="decision" else ("admin",)).order_by("pk").select_for_update())
            for group in groups:
                memberships=get_user_model().groups.through.objects.filter(group_id=group.pk)
                if group.name=="member": memberships=memberships.filter(user_id=actor_id)
                list(memberships.order_by("pk").select_for_update())
            identity(users[actor_id],"member" if operation=="decision" else "admin")
            old=replay(actor_id,rid,operation,payload,plan_id)
            if old and old.result is not None: return old.http_status,old.result
            plan=CoordinationPlan.objects.select_for_update().get(pk=plan_id) if plan_id else None
            # Rebuild complete lock set if sources or current version moved.
            new_gpus,new_users,_=lock_set(payload,plan_id,actor_id)
            if not new_gpus.issubset(gpu_ids) or not new_users.issubset(account_ids): continue
            receipt=CoordinationRequest.objects.select_for_update().get(pk=receipt.pk) if receipt else None
            if receipt and receipt.result is not None: return receipt.http_status,receipt.result
            if receipt and receipt.deadline>now() and intake.has_predecessor(receipt.entry):
                return 202,{"request_id":str(rid),"code":"PROCESSING","message":"正在等待在先申请结案"}
            status=201 if operation in ("create","version") else 200
            try:
                with transaction.atomic():
                    if operation in ("create","version"): plan=save_version(payload,actor_id,devices,plan)
                    else:
                        v=current_check(plan,payload)
                        if operation=="decision":
                            if actor_id not in v.affected_user_ids: fail("FORBIDDEN","不能替其他成员确认",403)
                            if stale(v): fail("STALE_QUEUE" if plan.kind=="WAIT_ORDER" else "STALE_RESERVATION","队列或原安排已变化，请等待新版重新确认")
                            d=v.decisions.select_for_update().get(user_id=actor_id)
                            if d.revision!=expected_number(payload,"expected_decision_revision",True): fail("STALE_DECISION","本人意见已变化，请明确重新提交")
                            value=payload.get("decision")
                            if value not in ("AGREE","DISAGREE","PENDING"): fail("INVALID_INPUT","请选择本人意见",400)
                            d.revision+=1; d.decision=value; d.save(update_fields=["revision","decision"])
                            CoordinationDecisionHistory.objects.create(decision=d,revision=d.revision,value=value,created_at=now())
                        elif operation in ("transfer","execute"):
                            if plan.coordinator_revision!=expected_number(payload,"expected_coordinator_revision"): fail("STALE_COORDINATOR","协调人已变化，请重新核对")
                            if operation=="transfer":
                                target=users.get(expected_number(payload,"coordinator_id"))
                                if target is None or target.pk == plan.coordinator_id or target.pk in v.affected_user_ids: fail("COORDINATOR_REQUIRED","请选择另一名未涉及本人利益的有效管理员")
                                identity(target,"admin")
                                previous=plan.coordinator_id; plan.coordinator_id=target.pk; plan.coordinator_revision+=1
                                plan.save(update_fields=["coordinator","coordinator_revision"])
                                CoordinationTransfer.objects.create(plan=plan,previous_id=previous,coordinator=target,actor_id=actor_id,revision=plan.coordinator_revision,created_at=now())
                            else: execute_changes(plan,v,receipt,devices,users)
                    result={"code":{"create":"PLAN_SAVED","version":"VERSION_SAVED","decision":"DECISION_SAVED","transfer":"COORDINATOR_TRANSFERRED","execute":"ARRANGEMENT_APPLIED"}[operation],
                        "message":"协调方案已保存" if operation!="execute" else "整批安排已生效", "plan":plan_data(plan,actor_id if operation=="decision" else None)}
            except maintenance.CoordinationError as error:
                status,result=error.status,error.result
            result={**result,"request_id":str(rid),"decided_at":now().isoformat()}
            if receipt:
                receipt.result=result; receipt.http_status=status; receipt.save(update_fields=["result","http_status"])
            else:
                CoordinationRequest.objects.create(actor_id=actor_id,request_id=rid,operation=operation,plan=plan,
                    original_payload=payload,received_at=received_at,http_status=status,result=result)
            return status,result


def settle(receipt,scanning=False):
    if receipt.result is not None: return receipt.http_status,receipt.result
    if receipt.deadline>now() and intake.has_predecessor(receipt.entry):
        return 202,{"request_id":str(receipt.request_id),"code":"PROCESSING","message":"正在等待在先申请结案"}
    if receipt.deadline<=now():
        with transaction.atomic():
            locked=CoordinationRequest.objects.select_for_update(skip_locked=scanning).filter(pk=receipt.pk).first()
            if locked is None: return None
            if locked.result is None:
                locked.http_status=409
                locked.result={"request_id":str(locked.request_id),"code":"EXECUTION_TIMEOUT",
                    "message":"执行请求已超时，原安排保留，请核对后用新编号提交","decided_at":now().isoformat()}
                locked.save(update_fields=["result","http_status"])
            return locked.http_status,locked.result
    try:
        return mutate(receipt.operation,receipt.original_payload,receipt.actor_id,receipt.plan_id,receipt.request_id,receipt.received_at,receipt,scanning)
    except maintenance.CoordinationError as failure:
        # A revoked actor must release its durable admission ticket as well.
        with transaction.atomic():
            locked=CoordinationRequest.objects.select_for_update(skip_locked=scanning).filter(pk=receipt.pk).first()
            if locked is None: return None
            if locked.result is None:
                locked.http_status=failure.status
                locked.result={**failure.result,"request_id":str(locked.request_id),"decided_at":now().isoformat()}
                locked.save(update_fields=["result","http_status"])
            return locked.http_status,locked.result


def recover():
    for receipt in CoordinationRequest.objects.filter(result__isnull=True).order_by("pk"):
        try: settle(receipt,scanning=True)
        except OperationalError as error:
            if getattr(error.__cause__, "sqlstate", None) != "55P03": raise
