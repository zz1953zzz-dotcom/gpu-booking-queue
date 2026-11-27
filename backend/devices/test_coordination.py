"""4.5: independent PostgreSQL arrangement coordination acceptance evidence."""
import json
import os
from pathlib import Path
from datetime import datetime, UTC, timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic,sleep
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection, connections, transaction, DatabaseError
from django.test import Client, TransactionTestCase

from . import coordination as c, intake, reservations, matching, starts, waiting
from .models import (Server, Device, Reservation, DeviceUse, DeviceWait, DeviceIssue,
    CoordinationPlan, CoordinationVersion, CoordinationRequest, CoordinationDecisionHistory, ClaimHold, ScheduledApplication)

AT=datetime(2026,12,31,7,tzinfo=UTC)


class ArrangementCoordinationTests(TransactionTestCase):
    def test_invalid_period_has_durable_original_uuid_error_and_rejects_changed_parameters(self):
        booking=self.reservation()
        for bad in ('missing-offset','2026-02-30T10:00:00+00:00',self.t(21).isoformat()):
            body=self.body([booking]);body['adjustments'][0]['start_at']=bad
            first=self.perform('create',body);self.assertEqual((first[0],first[1]['code']),(400,'INVALID_INPUT'))
            self.assertEqual(self.perform('create',body),first)
            changed={**body,'reason':'changed invalid parameters'}
            with self.assertRaises(c.maintenance.CoordinationError) as raised:self.perform('create',changed)
            self.assertEqual(raised.exception.code,'REQUEST_ID_ALREADY_USED')
        self.assertEqual(CoordinationRequest.objects.count(),3);self.assertFalse(CoordinationPlan.objects.exists())

    def test_nonexecution_writes_have_pg_budget_and_original_uuid_safe_retry(self):
        booking=self.reservation()
        for operation in ('create','version','decision','transfer'):
            pk=None if operation=='create' else self.save(self.body([booking]))
            payload=self.body([booking]) if operation in ('create','version') else {'request_id':str(uuid4()),'expected_version':1}
            if operation=='version':payload['expected_version']=1
            if operation=='decision':payload.update(expected_decision_revision=0,decision='AGREE')
            if operation=='transfer':payload.update(expected_coordinator_revision=1,coordinator_id=self.dual.pk)
            actor=self.a if operation=='decision' else self.admin
            before={model.__name__:list(model.objects.order_by('pk').values()) for model in (CoordinationPlan,CoordinationVersion,CoordinationDecisionHistory,CoordinationRequest)}
            def blocked():
                connections.close_all();tick=monotonic()
                try:
                    try:c.perform(operation,payload,actor.pk,pk,AT)
                    except DatabaseError as failure:return {'unknown':True,'seconds':monotonic()-tick,'sqlstate':getattr(failure.__cause__,'sqlstate',None)}
                    return {'unknown':False}
                finally:connections.close_all()
            with self.settings(APPLICATION_RECOVERY_WINDOW=timedelta(milliseconds=150)),ThreadPoolExecutor(max_workers=1) as pool:
                with transaction.atomic():
                    Device.objects.select_for_update().get(pk=self.gpu.pk)
                    result=pool.submit(blocked).result(5)
                    self.assertTrue(result['unknown'],result);self.assertLess(result['seconds'],3)
            self.assertEqual({model.__name__:list(model.objects.order_by('pk').values()) for model in (CoordinationPlan,CoordinationVersion,CoordinationDecisionHistory,CoordinationRequest)},before)
            retry=c.perform(operation,payload,actor.pk,pk,AT);self.assertEqual(retry[0],201 if operation in ('create','version') else 200,retry)
            self.assertEqual(c.perform(operation,payload,actor.pk,pk,AT),retry)
            self.evidence.append({'operation':operation,'lock_timeout':result,'retry':retry})

    def test_nonexecution_pg_timeout_after_real_version_write_rolls_back_every_row(self):
        from .models import CoordinationDecision
        body=self.body([self.reservation()]);original=c.save_version;observed=[]
        def save_then_block(*args,**kwargs):
            plan=original(*args,**kwargs)
            observed.append({'plan':plan.pk,'versions':CoordinationVersion.objects.count(),'decisions':CoordinationDecision.objects.count()})
            Device.objects.select_for_update().get(pk=self.other.pk)
            return plan
        def work():
            connections.close_all()
            try:
                try:c.perform('create',body,self.admin.pk,received_at=AT)
                except DatabaseError:return True
                return False
            finally:connections.close_all()
        with self.settings(APPLICATION_RECOVERY_WINDOW=timedelta(milliseconds=200)),patch.object(c,'save_version',side_effect=save_then_block),ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Device.objects.select_for_update().get(pk=self.other.pk)
                self.assertTrue(pool.submit(work).result(5))
        self.assertEqual(len(observed),1);self.assertEqual((observed[0]['versions'],observed[0]['decisions']),(1,1))
        for model in (CoordinationPlan,CoordinationVersion,CoordinationDecision,CoordinationDecisionHistory,CoordinationRequest):self.assertFalse(model.objects.exists(),model.__name__)
        retry=c.perform('create',body,self.admin.pk,received_at=AT);self.assertEqual(retry[0],201)
        self.assertEqual(c.perform('create',body,self.admin.pk,received_at=AT),retry)
        self.evidence.append({'real_uncommitted_writes':observed,'same_uuid_retry':retry})

    def test_member_confirmation_and_role_revocation_serialize_in_both_orders(self):
        booking=self.reservation();pk=self.save(self.body([booking]));entered=Event();proceed=Event();pids={};identity=c.identity
        def gated(actor,role):
            identity(actor,role)
            if actor.pk==self.a.pk and role=='member':
                entered.set()
                if not proceed.wait(8):raise AssertionError('confirmation gate not released')
        def work(kind,plan_id):
            connections.close_all()
            try:
                with connection.cursor() as cursor:cursor.execute('SELECT pg_backend_pid()');pids[kind]=cursor.fetchone()[0]
                if kind=='revoke':get_user_model().objects.get(pk=self.a.pk).groups.remove(self.member);return True
                try:return c.perform('decision',{'request_id':str(uuid4()),'expected_version':1,'expected_decision_revision':0,'decision':'AGREE'},self.a.pk,plan_id,AT)
                except c.maintenance.CoordinationError as failure:return failure.status,failure.result
            finally:connections.close_all()
        def locked(kind):
            if kind not in pids:return None
            with connection.cursor() as cursor:
                cursor.execute('SELECT pid,wait_event_type,wait_event,query FROM pg_stat_activity WHERE pid=%s',[pids[kind]]);row=cursor.fetchone()
            return row if row and row[1]=='Lock' else None
        with patch.object(c,'identity',side_effect=gated),ThreadPoolExecutor(max_workers=2) as pool:
            confirming=pool.submit(work,'confirm',pk)
            try:
                self.assertTrue(entered.wait(8));revoking=pool.submit(work,'revoke',pk)
                self.evidence.append({'confirmation_first_lock':self.wait_until(lambda:locked('revoke')),'pids':dict(pids)})
            finally:proceed.set()
            self.assertEqual(confirming.result(8)[0],200);self.assertTrue(revoking.result(8))
        self.assertEqual(CoordinationDecisionHistory.objects.count(),1)
        self.a.groups.add(self.member);pk2=self.save(self.body([booking]));pids.clear()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                self.a.groups.remove(self.member)
                confirming=pool.submit(work,'confirm',pk2)
                self.evidence.append({'revocation_first_lock':self.wait_until(lambda:locked('confirm')),'pids':dict(pids)})
            result=confirming.result(8)
        self.assertEqual((result[0],result[1]['code']),(403,'FORBIDDEN'))
        self.assertEqual(CoordinationDecisionHistory.objects.count(),1)
        decision=CoordinationPlan.objects.get(pk=pk2).versions.get(number=1).decisions.get(user=self.a)
        self.assertEqual((decision.decision,decision.revision),('PENDING',0))

    def test_boolean_target_ids_and_uneditable_originals_cannot_save(self):
        gpu=Device.objects.filter(pk=1).first() or Device.objects.create(id=1,server=self.gpu.server,gpu_identifier="one",model="A100",memory_gb=24)
        booking=self.reservation(device=gpu)
        body=self.body([booking]);body["adjustments"][0]["device_id"]=True
        self.assertEqual(self.perform("create",body)[0],400)
        wait=self.wait(device=gpu);gpu.refresh_from_db()
        body={"request_id":str(uuid4()),"kind":"WAIT_ORDER","reason":"invalid boolean", "device_id":True,"wait_ids":[wait.pk],"queue_token":c.queue_token(gpu)}
        self.assertEqual(self.perform("create",body)[0],400)
        for fields in ({"start_at":AT}, {"start_at":AT-timedelta(minutes=1)}, {"started_at":AT}):
            Reservation.objects.filter(pk=booking.pk).update(start_at=self.t(17),started_at=None)
            Reservation.objects.filter(pk=booking.pk).update(**fields);booking.refresh_from_db()
            self.assertNotIn(booking.pk,[row["reservation_id"] for row in c.options()["reservations"]])
            status,result=self.perform("create",self.body([booking]));self.assertEqual(status,409,result)
            self.assertEqual(result["code"],"RESERVATION_NOT_EDITABLE")
        self.assertFalse(CoordinationPlan.objects.exists());self.assertFalse(CoordinationVersion.objects.exists())

    def test_sole_admin_every_legacy_owned_wait_keeps_predecessors(self):
        self.admin.groups.remove(self.admin_group)
        first=self.wait(self.dual);other=self.wait(self.b,seq=2);later=self.wait(self.dual,seq=3)
        pk=self.save(self.body([first,later,other],"WAIT_ORDER"),self.dual)
        self.decide(pk,self.dual);self.decide(pk,self.b)
        status,result=self.execute(pk,self.dual);self.assertEqual((status,result["code"]),(409,"SELF_PRIORITY_FORBIDDEN"))
        self.assertEqual(list(DeviceWait.objects.order_by(*c.ORDER).values_list("pk",flat=True)),[first.pk,other.pk,later.pk])

    def test_transfer_to_current_coordinator_rejected_without_history_and_replays(self):
        from .models import CoordinationTransfer
        pk=self.save(self.body([self.reservation()]));body={"request_id":str(uuid4()),"expected_version":1,"expected_coordinator_revision":1,"coordinator_id":self.admin.pk}
        result=self.perform("transfer",body,plan=pk)
        self.assertEqual((result[0],result[1]["code"]),(409,"COORDINATOR_REQUIRED"))
        self.assertEqual(self.perform("transfer",body,plan=pk),result)
        self.assertEqual(self.current(pk)["coordinator_revision"],1);self.assertFalse(CoordinationTransfer.objects.exists())

    def test_boolean_coordinator_id_cannot_match_admin_one(self):
        from .models import CoordinationTransfer
        User=get_user_model()
        admin=User.objects.filter(pk=1).first() or User.objects.create(username="administrator-one",id=1)
        admin.groups.add(self.admin_group)
        pk=self.save(self.body([self.reservation()]),self.dual)
        before=self.current(pk)
        result=self.perform("transfer",{"request_id":str(uuid4()),"expected_version":1,"expected_coordinator_revision":1,"coordinator_id":True},self.dual,pk)
        self.assertEqual((result[0],result[1]["code"]),(400,"INVALID_INPUT"))
        self.assertEqual(self.current(pk),before);self.assertFalse(CoordinationTransfer.objects.exists())

    def test_deadline_after_real_batch_writes_rolls_back_and_replays_timeout(self):
        a=self.reservation();b=self.reservation(self.b,self.other)
        body=self.body([a,b]);body["adjustments"][1]["device_id"]=self.other.pk
        pk=self.save(body);self.decide(pk);self.decide(pk,self.b)
        before=list(Reservation.objects.order_by("pk").values());original=reservations.confirm_change;calls=[]
        def write_then_expire(*args,**kwargs):
            result=original(*args,**kwargs);calls.append(args[2].pk);self.clock=AT+timedelta(seconds=31);return result
        execution={"request_id":str(uuid4()),"expected_version":1,"expected_coordinator_revision":1}
        with patch.object(reservations,"confirm_change",side_effect=write_then_expire):result=self.perform("execute",execution,plan=pk)
        self.assertEqual(len(calls),2);self.assertEqual((result[0],result[1]["code"]),(409,"EXECUTION_TIMEOUT"))
        self.assertEqual(list(Reservation.objects.order_by("pk").values()),before)
        self.assertIsNone(CoordinationPlan.objects.get(pk=pk).applied_at)
        self.assertFalse(DeviceUse.objects.exists());self.assertFalse(ClaimHold.objects.exists())
        self.assertEqual(self.perform("execute",execution,plan=pk),result)
        self.evidence.append({"real_writes_before_rollback":calls,"before":before,"timeout":result})

    def test_production_recovery_skips_locked_gpu_then_settles_each_original_once(self):
        from threading import Thread
        from .recovery import recovery_loop
        receipts=[]
        for owner,gpu in ((self.a,self.gpu),(self.b,self.other)):
            booking=self.reservation(owner,gpu);body=self.body([booking]);body["adjustments"][0]["device_id"]=gpu.pk
            pk=self.save(body);self.decide(pk,owner)
            payload={"request_id":str(uuid4()),"expected_version":1,"expected_coordinator_revision":1}
            receipts.append(CoordinationRequest.objects.create(actor=self.admin,request_id=payload["request_id"],plan_id=pk,operation="execute",original_payload=payload,
                received_at=AT,deadline=AT+timedelta(seconds=30),entry=intake.register([(gpu.pk,self.t(17),self.t(20))],AT)))
        a,b=receipts;stop=Event();worker=Thread(target=recovery_loop,args=(stop,),daemon=True)
        try:
            with transaction.atomic():
                Device.objects.select_for_update().get(pk=self.gpu.pk)
                worker.start()
                self.wait_until(lambda:CoordinationRequest.objects.get(pk=b.pk).result)
                a.refresh_from_db();self.assertIsNone(a.result)
                b.refresh_from_db();self.assertEqual(b.result["code"],"ARRANGEMENT_APPLIED")
            self.wait_until(lambda:CoordinationRequest.objects.get(pk=a.pk).result)
            a.refresh_from_db();self.assertEqual(a.result["code"],"ARRANGEMENT_APPLIED")
        finally:stop.set();worker.join(8)
        self.assertFalse(worker.is_alive())
        self.assertEqual(list(Reservation.objects.order_by("pk").values_list("version",flat=True)),[2,2])
        for receipt in receipts:
            receipt.refresh_from_db();self.assertEqual(c.settle(receipt),(receipt.http_status,receipt.result))

    def setUp(self):
        self.member=Group.objects.create(name="member"); self.admin_group=Group.objects.create(name="admin")
        self.admin=self.user("coordinator",True,False); self.a=self.user("zhou"); self.b=self.user("chen"); self.dual=self.user("dual",True)
        server=Server.objects.create(name="coordination")
        self.gpu=Device.objects.create(server=server,gpu_identifier="A",model="A100",memory_gb=24)
        self.other=Device.objects.create(server=server,gpu_identifier="B",model="A100",memory_gb=24)
        self.clock=AT
        original_ingress=starts.lock_ingress
        self.enterContext(patch.object(starts,"lock_ingress",side_effect=lambda pk:original_ingress(pk,received_at=self.clock)))
        for target in ("coordination","coordination_views","maintenance","intake","reservations","matching","starts","views","waiting","claims","uses"):
            self.enterContext(patch(f"devices.{target}.now",side_effect=lambda:self.clock))
        self.evidence=[]; self.addCleanup(self.save_evidence)

    def user(self,name,admin=False,member=True):
        u=get_user_model().objects.create_user(name)
        if admin:u.groups.add(self.admin_group)
        if member:u.groups.add(self.member)
        return u
    def t(self,h): return AT+timedelta(hours=h-15)
    def reservation(self,user=None,device=None,start=17,end=19,**kw):
        return Reservation.objects.create(user=user or self.a,device=device or self.gpu,start_at=self.t(start),end_at=self.t(end),min_memory_gb="8",**kw)
    def wait(self,user=None,device=None,seq=1):
        row=DeviceWait.objects.create(user=user or self.a,device=device or self.gpu,registered_at=AT-timedelta(minutes=10-seq),sequence=seq,duration_minutes=30)
        row.refresh_from_db(); return row
    def body(self,rows,kind="RESERVATION",**kw):
        common={"request_id":str(uuid4()),"kind":kind,"reason":"协商调整实验安排"}
        if kind=="RESERVATION":
            common["adjustments"]=[{"reservation_id":r.pk,"expected_version":r.version,"device_id":self.gpu.pk,
                "start_at":self.t(18).isoformat(),"end_at":self.t(20).isoformat(),"minimum_memory_gb":"8"} for r in rows]
        else:
            self.gpu.refresh_from_db(); common.update(device_id=self.gpu.pk,queue_token=c.queue_token(self.gpu),wait_ids=[r.pk for r in rows])
        return {**common,**kw}
    def perform(self,op,body,actor=None,plan=None):
        result=c.perform(op,body,(actor or self.admin).pk,plan,self.clock)
        self.evidence.append({"operation":op,"actor":(actor or self.admin).pk,"result":result})
        return result
    def save(self,body,actor=None):
        status,result=self.perform("create",body,actor); self.assertEqual(status,201,result); return result["plan"]["id"]
    def current(self,pk):return c.plan_data(CoordinationPlan.objects.get(pk=pk))
    def decide(self,pk,user=None,value="AGREE",version=1,revision=0):
        return self.perform("decision",{"request_id":str(uuid4()),"expected_version":version,"expected_decision_revision":revision,"decision":value},user or self.a,pk)
    def execute(self,pk,actor=None,version=1,coordinator_revision=1,**kw):
        return self.perform("execute",{"request_id":str(uuid4()),"expected_version":version,"expected_coordinator_revision":coordinator_revision,**kw},actor,pk)
    def save_evidence(self):
        root=os.environ.get("STORY45_EVIDENCE_DIR")
        if root:
            p=Path(root);p.mkdir(parents=True,exist_ok=True)
            with connection.cursor() as cursor:cursor.execute("SELECT pg_backend_pid(), version()"); db=cursor.fetchone()
            (p/(self._testMethodName+".json")).write_text(json.dumps({"db":db,"observations":self.evidence,
                "plans":list(CoordinationPlan.objects.values()),"versions":list(CoordinationVersion.objects.values()),
                "receipts":list(CoordinationRequest.objects.values()),"reservations":list(Reservation.objects.values()),
                "waits":list(DeviceWait.objects.values()),"issues":list(DeviceIssue.objects.values()),
                "opinion_history":list(CoordinationDecisionHistory.objects.values())},default=str,ensure_ascii=False,indent=2),encoding="utf-8")

    def test_ac01_02_10_12_two_kinds_reason_snapshots_affected_and_pending(self):
        r=self.reservation(); a=self.wait(); b=self.wait(self.b,seq=2)
        for body,expected in ((self.body([r]),[self.a.pk]),(self.body([b,a],"WAIT_ORDER"),sorted([self.a.pk,self.b.pk]))):
            pk=self.save(body); plan=self.current(pk);v=plan["current_version"]
            self.assertEqual(plan["status"],"PENDING");self.assertEqual(v["reason"],body["reason"])
            self.assertEqual(v["affected_user_ids"],expected)
            self.assertEqual(v["after"][0].get("wait_id",v["after"][0].get("reservation_id")),body.get("wait_ids",[r.pk])[0])
        self.assertFalse(DeviceIssue.objects.exists());r.refresh_from_db();self.assertEqual(r.version,1)

    def test_ac03_11_immutable_versions_reset_every_member_for_both_types(self):
        r=self.reservation();a=self.wait();b=self.wait(self.b,seq=2)
        for body in (self.body([r]),self.body([b,a],"WAIT_ORDER")):
            pk=self.save(body);self.decide(pk);old=self.current(pk)["current_version"]["id"]
            revised={**body,"request_id":str(uuid4()),"expected_version":1,"reason":"修订原因"}
            status,reply=self.perform("version",revised,plan=pk);self.assertEqual(status,201,reply)
            plan=self.current(pk);self.assertNotEqual(plan["current_version"]["id"],old)
            self.assertIn(old,[v["id"] for v in plan["history"]]);self.assertTrue(all(d["decision"]=="PENDING" for d in plan["current_version"]["decisions"]))
            self.assertEqual(self.decide(pk)[1]["code"],"STALE_VERSION")

    def test_ac04_apply_keeps_id_initial_confirmation_and_no_maintenance(self):
        status,initial=reservations.submit_application({"request_id":str(uuid4()),"device_id":self.gpu.pk,"start_mode":"scheduled",
            "start_at":self.t(17).isoformat(),"duration_minutes":"120","min_memory_gb":"8"},account_id=self.a.pk,received_at=AT)
        self.assertEqual(status,200,initial)
        original_receipt=ScheduledApplication.objects.values().get()
        r=Reservation.objects.get();pk=self.save(self.body([r]));self.decide(pk)
        status,result=self.execute(pk);self.assertEqual(status,200,result)
        r.refresh_from_db();self.assertEqual((r.start_at,r.end_at,r.version),(self.t(18),self.t(20),2))
        self.assertEqual(self.current(pk)["status"],"APPLIED");self.assertFalse(DeviceIssue.objects.exists())
        self.assertEqual(self.current(pk)["current_version"]["before"][0]["expected_version"],1)
        self.assertEqual(ScheduledApplication.objects.values().get(),original_receipt)

    def test_ac05_unconfirmed_original_start_ends_at_original_17(self):
        r=self.reservation(start=16,end=17)
        body=self.body([r]);body["adjustments"][0].update(start_at=self.t(17).isoformat(),end_at=self.t(18).isoformat())
        self.save(body);self.clock=self.t(16)
        status,result=starts.submit_start(r.pk,payload={"request_id":str(uuid4()),"version":1},account_id=self.a.pk)
        self.assertEqual(status,200,result)
        usage=DeviceUse.objects.get();self.assertEqual(usage.end_at,self.t(17));self.assertFalse(DeviceIssue.objects.exists())

    def test_ac06_unconfirmed_target_does_not_block_new_17_to_18_booking(self):
        r=self.reservation(start=16,end=17);body=self.body([r]);body["adjustments"][0].update(start_at=self.t(17).isoformat(),end_at=self.t(18).isoformat());self.save(body)
        status,result=reservations.submit_application({"request_id":str(uuid4()),"device_id":self.gpu.pk,"start_mode":"scheduled",
            "start_at":self.t(17).isoformat(),"duration_minutes":"60","min_memory_gb":"8"},account_id=self.b.pk,received_at=AT)
        self.evidence.append(result);self.assertEqual(status,200,result);self.assertEqual(Reservation.objects.filter(user=self.b).count(),1)

    def test_ac07_actual_transfer_and_lock_time_recusal(self):
        a=self.wait();b=self.wait(self.dual,seq=2);pk=self.save(self.body([b,a],"WAIT_ORDER"),self.dual)
        self.decide(pk);self.decide(pk,self.dual)
        self.assertEqual(self.execute(pk,self.dual)[1]["code"],"ADMIN_RECUSAL_REQUIRED")
        status,result=self.perform("transfer",{"request_id":str(uuid4()),"expected_version":1,"expected_coordinator_revision":1,"coordinator_id":self.admin.pk},self.dual,pk)
        self.assertEqual(status,200,result);self.assertEqual(CoordinationPlan.objects.get(pk=pk).coordinator_id,self.admin.pk)
        self.assertEqual(self.execute(pk,self.admin,coordinator_revision=2)[0],200)

    def test_ac08_unique_admin_missing_confirmation_and_self_priority_forbidden(self):
        self.admin.groups.remove(self.admin_group)
        a=self.wait();b=self.wait(self.dual,seq=2);pk=self.save(self.body([b,a],"WAIT_ORDER"),self.dual)
        self.decide(pk,self.dual)
        self.assertEqual(self.execute(pk,self.dual)[1]["code"],"SELF_PRIORITY_FORBIDDEN")
        self.decide(pk)
        self.assertEqual(self.execute(pk,self.dual)[1]["code"],"SELF_PRIORITY_FORBIDDEN")
        self.assertEqual(list(DeviceWait.objects.order_by(*c.ORDER).values_list("pk",flat=True)),[a.pk,b.pk])

    def test_unique_admin_same_rank_cannot_pass_previous_waiter(self):
        self.admin.groups.remove(self.admin_group)
        a=self.wait();b=self.wait(self.dual,seq=2);d=self.wait(self.b,seq=3)
        pk=self.save(self.body([d,b,a],"WAIT_ORDER"),self.dual)
        for u in (self.a,self.dual,self.b):self.decide(pk,u)
        self.assertEqual(self.execute(pk,self.dual)[1]["code"],"SELF_PRIORITY_FORBIDDEN")

    def test_ac09_both_ordinary_and_dual_reservation_intake_orders(self):
        for first,second,device in ((self.a,self.dual,self.gpu),(self.dual,self.a,self.other)):
            def body():return {"request_id":str(uuid4()),"device_id":device.pk,"start_mode":"scheduled","start_at":self.t(17).isoformat(),"duration_minutes":"60","min_memory_gb":"8"}
            self.assertEqual(reservations.submit_application(body(),account_id=first.pk,received_at=AT)[0],200)
            self.assertEqual(reservations.submit_application(body(),account_id=second.pk,received_at=AT)[0],409)
            self.assertEqual(Reservation.objects.get(device=device).user_id,first.pk)

    def test_ac13_opposition_withdrawal_and_stale_opinion_history(self):
        pk=self.save(self.body([self.reservation()]));self.decide(pk,value="DISAGREE")
        self.assertEqual(self.current(pk)["status"],"DISPUTED")
        self.assertEqual(self.decide(pk)[1]["code"],"STALE_DECISION")
        self.decide(pk,value="PENDING",revision=1);self.assertEqual(self.current(pk)["status"],"PENDING")
        self.decide(pk,revision=2);self.assertEqual(self.current(pk)["status"],"READY")
        self.assertEqual(CoordinationDecisionHistory.objects.count(),3)

    def test_ac14_three_matching_paths_immediate_and_registration_facts_after_reorder(self):
        a=self.wait();b=self.wait(self.b,seq=2);before=list(DeviceWait.objects.order_by("pk").values("id","registered_at","sequence","duration_minutes"))
        pk=self.save(self.body([b,a],"WAIT_ORDER"));self.decide(pk);self.decide(pk,self.b);self.assertEqual(self.execute(pk)[0],200)
        self.assertEqual(list(DeviceWait.objects.order_by("pk").values("id","registered_at","sequence","duration_minutes")),before)
        self.assertEqual(matching.select_candidate(self.gpu.pk,AT)["candidate_id"],b.pk)
        self.assertEqual(matching._publication_selection(self.gpu,AT)["candidate_id"],b.pk)
        self.assertEqual(matching._round_selections(self.gpu.pk,AT)()["candidate_id"],b.pk)
        from .immediate import waiting_records,waiting_selection
        app=type("App",(),{"device_id":self.gpu.pk,"received_at":AT})()
        self.assertEqual(waiting_selection(waiting_records(app),AT,self.gpu.pk)["candidate_id"],b.pk)
        # The received-at cutoff still excludes a later registrant promoted by reorder.
        app.received_at=a.registered_at
        self.assertEqual(waiting_selection(waiting_records(app),AT,self.gpu.pk)["candidate_id"],a.pk)
        newcomer=self.wait(self.dual,seq=3)
        self.assertEqual(list(DeviceWait.objects.order_by(*c.ORDER).values_list("pk",flat=True)),[b.pk,a.pk,newcomer.pk])

    def test_queue_member_sees_own_old_new_position_without_other_arrangements(self):
        a=self.wait();b=self.wait(self.b,seq=2);pk=self.save(self.body([b,a],"WAIT_ORDER"))
        view=c.plan_data(CoordinationPlan.objects.get(pk=pk),self.a.pk)
        version=view["current_version"]
        self.assertEqual([r["user_id"] for r in version["before"]],[self.a.pk])
        self.assertEqual([r["user_id"] for r in version["after"]],[self.a.pk])
        self.assertEqual((version["before"][0]["position"],version["after"][0]["position"]),(1,2))

    def test_reordered_queue_real_release_publishes_new_first_member(self):
        from .uses import release_use
        from .models import ClaimAllocation,ClaimNotification
        usage=DeviceUse.objects.create(device=self.gpu,user=self.dual,start_at=AT-timedelta(hours=2),end_at=AT+timedelta(hours=1))
        a=self.wait();b=self.wait(self.b,seq=2)
        pk=self.save(self.body([b,a],"WAIT_ORDER"));self.decide(pk);self.decide(pk,self.b)
        self.assertIsNone(matching.select_candidate(self.gpu.pk,AT)["candidate_id"])
        self.assertEqual(self.execute(pk)[0],200)
        result=release_use(usage.pk,account_id=self.dual.pk);self.assertEqual(result["code"],"USE_RELEASED")
        allocation=ClaimAllocation.objects.get(active=True)
        self.assertEqual(allocation.wait_id,b.pk);self.assertEqual(ClaimNotification.objects.get().recipient_id,self.b.pk)
        self.evidence.append({"release":result,"allocation":allocation.pk,"wait_id":allocation.wait_id})

    def test_ac15_both_ordinary_and_dual_wait_registration_orders(self):
        a=self.wait();d=self.wait(self.dual,seq=2)
        self.assertEqual(matching.select_candidate(self.gpu.pk,AT)["candidate_id"],a.pk)
        d2=self.wait(self.dual,self.other,seq=1);self.wait(self.a,self.other,seq=2)
        self.assertEqual(matching.select_candidate(self.other.pk,AT)["candidate_id"],d2.pk)

    def test_new_join_then_cancel_never_revives_snapshot_old_confirmation_rejected(self):
        a=self.wait();b=self.wait(self.b,seq=2);pk=self.save(self.body([b,a],"WAIT_ORDER"));self.decide(pk)
        newcomer=self.wait(self.dual,seq=3);newcomer.status="CANCELLED";newcomer.save(update_fields=["status"])
        self.assertEqual(self.current(pk)["status"],"STALE")
        self.assertEqual(self.decide(pk,self.b)[1]["code"],"STALE_QUEUE")
        self.assertEqual(self.execute(pk)[1]["code"],"STALE_QUEUE")
        status,result=self.perform("version",self.body([b,a],"WAIT_ORDER",expected_version=1),plan=pk)
        self.assertEqual(status,201,result);self.assertTrue(all(d["decision"]=="PENDING" for d in result["plan"]["current_version"]["decisions"]))

    def test_revision_includes_newcomer_all_reconfirm_then_change_before_execute(self):
        a=self.wait();b=self.wait(self.b,seq=2);pk=self.save(self.body([b,a],"WAIT_ORDER"));self.decide(pk)
        d=self.wait(self.dual,seq=3)
        status,result=self.perform("version",self.body([d,b,a],"WAIT_ORDER",expected_version=1),plan=pk);self.assertEqual(status,201,result)
        for u in (self.a,self.b,self.dual):self.assertEqual(self.decide(pk,u,version=2)[0],200)
        b.status="READY";b.save(update_fields=["status"])
        self.assertEqual(self.execute(pk,version=2)[1]["code"],"STALE_QUEUE")
        self.assertEqual(list(DeviceWait.objects.order_by(*c.ORDER).values_list("pk",flat=True)),[a.pk,b.pk,d.pk])

    def test_published_claim_rights_not_reordered_and_return_keeps_order(self):
        a=self.wait();b=self.wait(self.b,seq=2);d=self.wait(self.dual,seq=3)
        d.status="READY";d.save(update_fields=["status"])
        original_facts=DeviceWait.objects.filter(pk=d.pk).values("status","registered_at","sequence","duration_minutes").get()
        pk=self.save(self.body([b,a],"WAIT_ORDER"));self.decide(pk);self.decide(pk,self.b);self.assertEqual(self.execute(pk)[0],200)
        d.refresh_from_db();self.assertEqual(DeviceWait.objects.filter(pk=d.pk).values("status","registered_at","sequence","duration_minutes").get(),original_facts)
        self.assertEqual(list(DeviceWait.objects.order_by(*c.ORDER).values_list("pk",flat=True)),[b.pk,a.pk,d.pk])
        a.refresh_from_db();order=a.effective_order;a.status="READY";a.save(update_fields=["status"]);a.status="WAITING";a.save(update_fields=["status"]);a.refresh_from_db()
        self.assertEqual(a.effective_order,order)

    def published_return_slots(self,between=False):
        from . import claims
        from .models import DeviceUseReleaseMatch,ClaimAllocation,ClaimNotification
        # Earlier long waiters cannot fit the original gap; D legitimately gets
        # a published opportunity even though its preserved priority is later.
        a=self.wait();DeviceWait.objects.filter(pk=a.pk).update(duration_minutes=120)
        if between:
            d=self.wait(self.dual,seq=2);b=self.wait(self.b,seq=3)
        else:
            b=self.wait(self.b,seq=2);d=self.wait(self.dual,seq=3)
        DeviceWait.objects.filter(pk=b.pk).update(duration_minutes=100)
        boundary=self.reservation(self.admin,start=15+40/60,end=17)
        usage=DeviceUse.objects.create(device=self.gpu,user=self.admin,start_at=AT-timedelta(hours=2),end_at=AT-timedelta(hours=1),released_at=AT)
        event=DeviceUseReleaseMatch.objects.create(usage=usage,created_at=AT,ready_at=AT)
        publication=matching.process_event(release_event_id=event.pk)
        allocated=ClaimAllocation.objects.get(active=True);self.assertEqual(allocated.wait_id,d.pk)
        rights={"allocation":ClaimAllocation.objects.values().get(pk=allocated.pk),"hold":ClaimHold.objects.values().get(pk=allocated.hold_id),
            "notice":ClaimNotification.objects.values().get(allocation=allocated)}
        facts=list(DeviceWait.objects.order_by("pk").values("id","registered_at","sequence","duration_minutes","status"))
        pk=self.save(self.body([b,a],"WAIT_ORDER"));self.decide(pk);self.decide(pk,self.b)
        self.assertEqual(self.execute(pk)[0],200)
        expected=[b.pk,d.pk,a.pk] if between else [b.pk,a.pk,d.pk]
        self.assertEqual(list(DeviceWait.objects.order_by(*c.ORDER).values_list("pk",flat=True)),expected)
        self.assertEqual(list(DeviceWait.objects.order_by("pk").values("id","registered_at","sequence","duration_minutes","status")),facts)
        self.assertEqual(ClaimAllocation.objects.values().get(pk=allocated.pk),rights["allocation"])
        self.assertEqual(ClaimHold.objects.values().get(pk=allocated.hold_id),rights["hold"])
        self.assertEqual(ClaimNotification.objects.values().get(allocation=allocated),rights["notice"])
        # Restore a wide gap, then return D through the real shared settlement.
        boundary.delete()
        if between:
            issue=DeviceIssue.objects.create(device=self.gpu,kind="MAINTENANCE",start_at=AT+timedelta(seconds=1),end_at=AT+timedelta(minutes=1))
            self.clock=issue.start_at;claims.scan_claims(disruptions_only=True)
            allocated.refresh_from_db();self.assertEqual(allocated.outcome,"MAINTENANCE")
            self.clock=issue.end_at;claims.scan_claims(disruptions_only=True)
        else:
            self.clock=AT+timedelta(seconds=1)
            claims.receive_claim(allocated.pk,account_id=self.dual.pk,received_at=self.clock)
            self.clock+=timedelta(seconds=31);claims.scan_claims()
            allocated.refresh_from_db();self.assertEqual(allocated.outcome,"CLAIM_PROCESSING_TIMEOUT")
        d.refresh_from_db();self.assertEqual(d.status,"WAITING")
        self.assertEqual(list(DeviceWait.objects.filter(status__in=c.ACTIVE_QUEUE).order_by(*c.ORDER).values_list("pk",flat=True)),expected)
        # Real publication, not only an effective_order numeric assertion.
        next_allocation=ClaimAllocation.objects.get(active=True);self.assertEqual(next_allocation.wait_id,b.pk)
        self.assertIsNone(matching.select_candidate(self.gpu.pk,self.clock)["candidate_id"])
        # A fresh entrant still appends after the entire active cohort.
        entrant=self.user("after-slot-entrant")
        joined=waiting.join_wait({"request_id":str(uuid4()),"device_id":self.gpu.pk,"duration_minutes":30},account_id=entrant.pk)
        self.assertEqual(joined[0],201,joined);newcomer=DeviceWait.objects.get(pk=joined[1]["wait"]["id"])
        self.assertEqual(list(DeviceWait.objects.filter(status__in=c.ACTIVE_QUEUE).order_by(*c.ORDER).values_list("pk",flat=True)),expected+[newcomer.pk])
        self.evidence.append({"published_original_position":"between" if between else "after","publication":publication,
            "preserved_published_rights":rights,"expected_full_order":expected,"settlement":allocated.result,
            "next_published_wait":next_allocation.wait_id,"newcomer":newcomer.pk})

    def test_published_waiter_after_editable_slots_timeout_returns_after_new_order(self):
        self.published_return_slots()

    def test_published_waiter_between_editable_slots_maintenance_returns_between_new_order(self):
        self.published_return_slots(between=True)

    def test_latest_conflict_batch_atomic_and_exact_overlap(self):
        a=self.reservation();b=self.reservation(self.b,self.other)
        body=self.body([a,b]);body["adjustments"][1].update(device_id=self.other.pk,start_at=self.t(20).isoformat(),end_at=self.t(21).isoformat())
        pk=self.save(body);self.decide(pk);self.decide(pk,self.b)
        other=self.reservation(self.dual,start=19,end=21)
        status,result=self.execute(pk);self.assertEqual(status,409,result);self.assertEqual(result["code"],"ARRANGEMENT_CONFLICT")
        self.assertIn({"start_at":self.t(19).isoformat(),"end_at":self.t(20).isoformat()},[r["overlap"] for r in result["conflicts"]])
        a.refresh_from_db();b.refresh_from_db();self.assertEqual((a.version,b.version),(1,1))

    def test_original_changed_or_started_and_target_validation(self):
        for mutation,code in (("version","STALE_RESERVATION"),("started","RESERVATION_NOT_EDITABLE"),("memory","INSUFFICIENT_MEMORY"),("window","INVALID_CHANGE_WINDOW")):
            with self.subTest(mutation=mutation):
                r=self.reservation(device=self.other);body=self.body([r]);body["adjustments"][0]["device_id"]=self.other.pk
                if mutation=="window":body["adjustments"][0].update(start_at=(AT+timedelta(days=8)).isoformat(),end_at=(AT+timedelta(days=8,hours=1)).isoformat())
                pk=self.save(body);self.decide(pk)
                if mutation=="version":r.version+=1;r.save(update_fields=["version"])
                if mutation=="started":r.started_at=AT;r.save(update_fields=["started_at"])
                if mutation=="memory":self.other.memory_gb=4;self.other.save(update_fields=["memory_gb"])
                self.assertEqual(self.execute(pk)[1]["code"],code)
                r.delete() if not CoordinationVersion.objects.filter(before__contains=[{"reservation_id":r.pk}]).exists() else None
                self.other.memory_gb=24;self.other.save(update_fields=["memory_gb"])

    def test_same_number_replay_different_parameters_and_withdraw_history(self):
        body=self.body([self.reservation()]);pk=self.save(body)
        self.assertEqual(self.perform("create",body)[1]["plan"]["id"],pk);self.assertEqual(CoordinationVersion.objects.count(),1)
        with self.assertRaises(c.maintenance.CoordinationError):self.perform("create",{**body,"reason":"other"})
        self.decide(pk);execution={"request_id":str(uuid4()),"expected_version":1,"expected_coordinator_revision":1}
        first=self.perform("execute",execution,plan=pk);self.assertEqual(self.perform("execute",execution,plan=pk),first)
        self.assertEqual(Reservation.objects.get().version,2)

    def test_write_failure_after_first_change_rolls_back_entire_batch(self):
        a=self.reservation();b=self.reservation(self.b,self.other);body=self.body([a,b]);body["adjustments"][1]["device_id"]=self.other.pk
        pk=self.save(body);self.decide(pk);self.decide(pk,self.b)
        original=reservations.confirm_change;calls=[]
        def flaky(*args):
            calls.append(1)
            if len(calls)==2:raise DatabaseError("injected atomic write failure")
            return original(*args)
        with patch.object(reservations,"confirm_change",side_effect=flaky):
            with self.assertRaises(DatabaseError):self.execute(pk)
        a.refresh_from_db();b.refresh_from_db();self.assertEqual((a.version,b.version),(1,1));self.assertFalse(CoordinationPlan.objects.get(pk=pk).applied_at)

    def test_unconfirmed_and_noncoordinator_or_removed_admin_cannot_execute(self):
        r=self.reservation();pk=self.save(self.body([r]))
        self.assertEqual(self.execute(pk)[1]["code"],"CONFIRMATIONS_REQUIRED")
        self.decide(pk);self.assertEqual(self.execute(pk,self.dual)[1]["code"],"COORDINATOR_REQUIRED")
        self.admin.groups.remove(self.admin_group)
        self.assertEqual(self.execute(pk)[0],403)
        r.refresh_from_db();self.assertEqual(r.version,1)

    def test_admission_coordination_recognized_by_ordinary_and_maintenance(self):
        from .models import CoordinationRequest
        r=self.reservation();pk=self.save(self.body([r]));self.decide(pk)
        earlier=intake.register([(self.gpu.pk,self.t(18),self.t(20))],AT)
        predecessor=CoordinationRequest.objects.create(actor=self.admin,request_id=uuid4(),plan_id=pk,operation="execute",original_payload={},received_at=AT,deadline=AT+timedelta(seconds=30),entry=earlier)
        next_entry=intake.register([(self.gpu.pk,self.t(19),self.t(21))],AT)
        self.assertTrue(intake.has_predecessor(next_entry))
        status,result=self.execute(pk);self.assertEqual((status,result["code"]),(202,"PROCESSING"))
        predecessor.result={"code":"rejected"};predecessor.save(update_fields=["result"])
        receipt=CoordinationRequest.objects.filter(plan_id=pk,result__isnull=True).get()
        self.assertEqual(c.settle(receipt)[0],200)

    def test_expired_execution_recovery_does_not_change_original(self):
        from .models import ScheduledApplication
        r=self.reservation();pk=self.save(self.body([r]));self.decide(pk)
        blocker=intake.register([(self.gpu.pk,self.t(18),self.t(20))],AT)
        old=CoordinationRequest.objects.create(actor=self.admin,request_id=uuid4(),plan_id=pk,operation="execute",original_payload={},received_at=AT,deadline=AT+timedelta(seconds=30),entry=blocker)
        self.assertEqual(self.execute(pk)[0],202);self.clock=AT+timedelta(seconds=31)
        old.result={};old.save(update_fields=["result"])
        pending=CoordinationRequest.objects.filter(result__isnull=True).get();self.assertEqual(c.settle(pending)[1]["code"],"EXECUTION_TIMEOUT")
        r.refresh_from_db();self.assertEqual(r.version,1)

    def session(self,user):
        client=Client(enforce_csrf_checks=True);client.force_login(user)
        csrf=client.get("/api/auth/csrf/").json()["csrf_token"]
        response=client.get("/api/auth/me/")
        from accounts.views import device_session_binding
        from django.test import RequestFactory
        request=RequestFactory().get("/");request.session=client.session
        return client,{"X-CSRFToken":csrf,"X-Application-Account":str(user.pk),"X-Device-Session":device_session_binding(request)}

    def test_http_csrf_ownership_role_account_and_receipt_isolation(self):
        r=self.reservation();client,headers=self.session(self.admin);body=self.body([r])
        response=client.post("/api/coordination/plans/",body,content_type="application/json",headers=headers)
        self.assertEqual(response.status_code,201,response.content);pk=response.json()["plan"]["id"]
        original=client.get(f"/api/coordination/requests/{body['request_id']}/",headers=headers).json()
        self.assertEqual(original["plan_id"],pk);self.assertEqual(original["operation"],"create")
        member,mh=self.session(self.a);other,oh=self.session(self.b)
        self.assertEqual(other.get("/api/coordination/confirmations/",headers=oh).json()["plans"],[])
        decision={"request_id":str(uuid4()),"expected_version":1,"expected_decision_revision":0,"decision":"AGREE"}
        self.assertEqual(other.post(f"/api/coordination/confirmations/{pk}/decision/",decision,content_type="application/json",headers=oh).status_code,403)
        self.assertEqual(member.post(f"/api/coordination/confirmations/{pk}/decision/",decision,content_type="application/json",headers={k:v for k,v in mh.items() if k!="X-CSRFToken"}).status_code,403)
        self.assertEqual(member.get(f"/api/coordination/requests/{body['request_id']}/",headers=mh).status_code,404)
        self.assertEqual(client.get("/api/coordination/options/",headers={**headers,"X-Application-Account":str(self.a.pk)}).status_code,409)
        reply=member.get("/api/coordination/confirmations/",headers=mh).json()["plans"][0]
        self.assertEqual(reply["current_version"]["affected_user_ids"],[self.a.pk]);self.assertEqual(reply["history"],[])
        self.assertEqual(member.post("/api/coordination/plans/",body,content_type="application/json",headers=mh).status_code,403)

    def test_concurrent_duplicate_execute_once_with_independent_pg_connections(self):
        r=self.reservation();pk=self.save(self.body([r]));self.decide(pk)
        body={"request_id":str(uuid4()),"expected_version":1,"expected_coordinator_revision":1}
        def worker():
            connections.close_all()
            try:
                with connection.cursor() as cursor:cursor.execute("SELECT pg_backend_pid()");pid=cursor.fetchone()[0]
                return pid,c.perform("execute",body,self.admin.pk,pk,AT)
            finally:connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:worker(),range(2)))
        self.evidence.append(results);self.assertNotEqual(results[0][0],results[1][0]);self.assertEqual(results[0][1],results[1][1])
        r.refresh_from_db();self.assertEqual(r.version,2);self.assertEqual(CoordinationRequest.objects.filter(operation="execute").count(),1)

    def wait_until(self,predicate):
        deadline=monotonic()+8
        while monotonic()<deadline:
            value=predicate()
            if value:return value
            sleep(.02)
        self.fail("controlled PostgreSQL concurrency boundary did not arrive")

    def cross_entry_race(self,first_kind,*,change=False,rejected_first=False):
        from .models import IntakeEntry
        original=self.reservation();pk=self.save(self.body([original]));self.decide(pk)
        execution={"request_id":str(uuid4()),"expected_version":1,"expected_coordinator_revision":1}
        body={"request_id":str(uuid4()),"device_id":self.gpu.pk,"start_mode":"scheduled","start_at":self.t(19).isoformat(),"duration_minutes":"60","min_memory_gb":"8"}
        if rejected_first:body.update(start_at=self.t(18).isoformat(),duration_minutes="120")
        if change:body.update(version=1,start_mode="change",start_at=self.t(19).isoformat(),duration_minutes="120")
        pids={}
        def work(kind):
            connections.close_all()
            try:
                with connection.cursor() as cursor:cursor.execute("SELECT pg_backend_pid()");pids[kind]=cursor.fetchone()[0]
                if kind=="coordination":return c.perform("execute",execution,self.admin.pk,pk,AT)
                return reservations.submit_application(body,account_id=self.a.pk if change else self.b.pk,received_at=AT,change_reservation_id=original.pk if change else None)
            finally:connections.close_all()
        def admitted(kind):
            if kind=="coordination":return CoordinationRequest.objects.filter(request_id=execution["request_id"],operation="execute").first()
            return ScheduledApplication.objects.filter(request_id=body["request_id"]).first()
        def lock_state():
            if first_kind not in pids:return None
            with connection.cursor() as cursor:
                cursor.execute("SELECT pid,wait_event_type,wait_event,query FROM pg_stat_activity WHERE pid=%s",[pids[first_kind]])
                row=cursor.fetchone()
            return row if row and row[1]=="Lock" else None
        other_kind="application" if first_kind=="coordination" else "coordination"
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                with transaction.atomic():
                    Device.objects.select_for_update().get(pk=self.gpu.pk)
                    first=pool.submit(work,first_kind);first_record=self.wait_until(lambda:admitted(first_kind))
                    blocked=self.wait_until(lock_state)
                    second=pool.submit(work,other_kind);second_record=self.wait_until(lambda:admitted(other_kind))
                    first_entry=IntakeEntry.objects.get(coordination=first_record) if first_kind=="coordination" else IntakeEntry.objects.get(application=first_record)
                    second_entry=IntakeEntry.objects.get(coordination=second_record) if other_kind=="coordination" else IntakeEntry.objects.get(application=second_record)
                    self.assertLess(first_entry.pk,second_entry.pk);self.assertTrue(intake.has_predecessor(second_entry,AT))
                    if other_kind=="coordination":self.assertEqual(second.result(8)[0],202)
                    self.evidence.append({"first":first_kind,"pids":dict(pids),"lock":blocked,"admission_entries":[first_entry.pk,second_entry.pk],"second_predecessor":True})
                first_result=first.result(8);second_result=second.result(8)
            finally:
                # The controlled GPU lock always leaves the transaction above.
                pass
        if other_kind=="coordination":
            receipt=CoordinationRequest.objects.get(request_id=execution["request_id"]);second_result=c.settle(receipt)
        self.evidence.append({"first_result":first_result,"second_result":second_result})
        self.assertNotEqual(pids[first_kind],pids[other_kind])
        self.assertEqual(first_result[0],409 if rejected_first else 200,first_result)
        self.assertEqual(second_result[0],200 if rejected_first else 409,second_result)
        original.refresh_from_db()
        if first_kind=="coordination":
            self.assertEqual((original.version,original.start_at),(2,self.t(18)))
        elif rejected_first:
            self.assertEqual((original.version,original.start_at),(2,self.t(18)))
        elif change:
            self.assertEqual((original.version,original.start_at),(2,self.t(19)))
            self.assertEqual(second_result[1]["code"],"STALE_RESERVATION")
        else:
            self.assertEqual((original.version,original.start_at),(1,self.t(17)))
            self.assertEqual(second_result[1]["code"],"ARRANGEMENT_CONFLICT")

    def test_real_coordination_first_new_reservation_waits_admission_and_fails_latest_conflict(self):
        self.cross_entry_race("coordination")

    def test_real_new_reservation_first_coordination_202_then_conflict_preserves_original(self):
        self.cross_entry_race("application")

    def test_real_self_change_first_coordination_202_then_stale_original_unchanged(self):
        self.cross_entry_race("application",change=True)

    def test_real_coordination_first_self_change_old_version_rejected(self):
        self.cross_entry_race("coordination",change=True)

    def test_real_earlier_application_rejected_then_coordination_latest_recheck_succeeds(self):
        self.cross_entry_race("application",rejected_first=True)

    def test_permission_branches_each_three_times_and_rejections_preserve_facts(self):
        for iteration in range(3):
            with self.subTest(iteration=iteration):
                r=self.reservation();pk=self.save(self.body([r]));self.assertEqual(self.decide(pk)[0],200)
                dual_r=self.reservation(self.dual);dual_pk=self.save(self.body([dual_r]));self.assertEqual(self.decide(dual_pk,self.dual)[0],200)
                self.save(self.body([r]),self.dual)
                before=list(Reservation.objects.order_by("pk").values());count=CoordinationPlan.objects.count()
                with self.assertRaises(c.maintenance.CoordinationError) as denied:
                    self.perform("create",self.body([r]),self.a)
                self.assertEqual(denied.exception.status,403)
                self.assertEqual(self.decide(pk,self.b)[0],403)
                temporary=self.user(f"revoked-{iteration}",True);temporary.groups.remove(self.admin_group)
                with self.assertRaises(c.maintenance.CoordinationError) as revoked:
                    self.perform("create",self.body([r]),temporary)
                self.assertEqual(revoked.exception.status,403)
                self.assertEqual(list(Reservation.objects.order_by("pk").values()),before);self.assertEqual(CoordinationPlan.objects.count(),count)
                self.evidence.append({"permission_round":iteration+1,"pure_admin_save":True,"member_own_confirmation":True,"dual_admin_save":True,
                    "dual_member_confirmation":True,"ordinary_admin_denied":403,"other_member_confirmation_denied":403,"revoked_admin_denied":403,"facts_unchanged":True})

    def test_admin_membership_add_remove_wait_for_execution_final_role_snapshot(self):
        r=self.reservation();pk=self.save(self.body([r]),self.dual);self.decide(pk)
        new_admin=self.user("new-coordinator")
        entered,proceed=Event(),Event();pids={};original=c.execute_changes
        def gated(*args):
            entered.set()
            if not proceed.wait(8):raise AssertionError("role-lock test did not release execution gate")
            return original(*args)
        def work(kind):
            connections.close_all()
            try:
                with connection.cursor() as cursor:cursor.execute("SELECT pg_backend_pid()");pids[kind]=cursor.fetchone()[0]
                if kind=="execute":return c.perform("execute",{"request_id":str(uuid4()),"expected_version":1,"expected_coordinator_revision":1},self.dual.pk,pk,AT)
                user=get_user_model().objects.get(pk=self.dual.pk if kind=="remove" else new_admin.pk)
                if kind=="remove":user.groups.remove(self.admin_group)
                else:user.groups.add(self.admin_group)
                return True
            finally:connections.close_all()
        def blocked(kind):
            if kind not in pids:return None
            with connection.cursor() as cursor:
                cursor.execute("SELECT pid,wait_event_type,wait_event,query FROM pg_stat_activity WHERE pid=%s",[pids[kind]])
                row=cursor.fetchone()
            return row if row and row[1]=="Lock" else None
        with patch.object(c,"execute_changes",side_effect=gated),ThreadPoolExecutor(max_workers=3) as pool:
            execution=pool.submit(work,"execute")
            try:
                self.assertTrue(entered.wait(8))
                removing=pool.submit(work,"remove");adding=pool.submit(work,"add")
                locks=[self.wait_until(lambda:blocked("remove")),self.wait_until(lambda:blocked("add"))]
                self.evidence.append({"pids":dict(pids),"membership_lock_waits":locks})
            finally:proceed.set()
            self.assertEqual(execution.result(8)[0],200);self.assertTrue(removing.result(8));self.assertTrue(adding.result(8))
        self.assertFalse(self.dual.groups.filter(name="admin").exists());self.assertTrue(new_admin.groups.filter(name="admin").exists())
        r.refresh_from_db();self.assertEqual(r.version,2)

    def test_invalid_utf8_nul_nonfinite_and_typed_fields_rejected_before_writing(self):
        r=self.reservation();body=self.body([r]);client,headers=self.session(self.admin)
        invalid=[{**body,"reason":"contains\x00nul"},{**body,"reason":"surrogate\ud800"},
            {**body,"wait_ids":[float("nan")]},{**body,"device_id":float("inf")},
            {**body,"reason":False},{**body,"adjustments":[{**body["adjustments"][0],"start_at":"no-zone"}]},
            {**body,"adjustments":[{**body["adjustments"][0],"minimum_memory_gb":True}]}]
        for payload in invalid:
            payload={**payload,"request_id":str(uuid4())}
            response=client.post("/api/coordination/plans/",json.dumps(payload,ensure_ascii=True),content_type="application/json",headers=headers)
            self.evidence.append({"invalid_payload":repr(payload),"status":response.status_code,"result":response.json()})
            self.assertEqual(response.status_code,400,response.content)
        self.assertFalse(CoordinationPlan.objects.exists());r.refresh_from_db();self.assertEqual(r.version,1)

    def test_member_overall_status_pending_or_disputed_while_own_records_redacted(self):
        a=self.wait();b=self.wait(self.b,seq=2);pk=self.save(self.body([b,a],"WAIT_ORDER"));self.decide(pk)
        plan=CoordinationPlan.objects.get(pk=pk)
        own=c.plan_data(plan,self.a.pk);self.assertEqual(own["status"],"PENDING")
        self.assertEqual([d["user_id"] for d in own["current_version"]["decisions"]],[self.a.pk])
        self.decide(pk,self.b,"DISAGREE")
        own=c.plan_data(plan,self.a.pk);self.assertEqual(own["status"],"DISPUTED")
        self.assertEqual([r["user_id"] for r in own["current_version"]["after"]],[self.a.pk])

    def test_reservation_snapshot_change_or_missing_is_stale_without_rewriting_history(self):
        r=self.reservation();pk=self.save(self.body([r]));self.decide(pk)
        before=self.current(pk)["current_version"]["before"]
        Reservation.objects.filter(pk=r.pk).update(version=2,min_memory_gb="9")
        self.assertEqual(self.current(pk)["status"],"STALE")
        self.assertEqual(self.current(pk)["current_version"]["before"],before)
        Reservation.objects.filter(pk=r.pk).delete()
        self.assertEqual(self.current(pk)["status"],"STALE")

    def test_production_recovery_loop_settles_disconnected_execution_and_expiration(self):
        from threading import Thread
        from .recovery import recovery_loop
        r=self.reservation();pk=self.save(self.body([r]));self.decide(pk)
        blocker=CoordinationRequest.objects.create(actor=self.admin,request_id=uuid4(),plan_id=pk,operation="execute",original_payload={},
            received_at=AT,deadline=AT+timedelta(seconds=30),entry=intake.register([(self.gpu.pk,self.t(18),self.t(20))],AT))
        status,result=self.execute(pk);self.assertEqual(status,202)
        request=CoordinationRequest.objects.get(request_id=result["request_id"])
        # Disconnected browser: no receipt query or direct settle call follows.
        stop=Event();worker=Thread(target=recovery_loop,args=(stop,),daemon=True)
        blocker.result={"code":"REJECTED"};blocker.save(update_fields=["result"])
        worker.start()
        try:
            def completed():
                request.refresh_from_db();return request.result
            self.wait_until(completed)
            self.assertEqual(request.result["code"],"ARRANGEMENT_APPLIED")
        finally:stop.set();worker.join(8)
        r.refresh_from_db();self.assertEqual(r.version,2)
        # A second committed execution loses its browser before the fixed deadline.
        r2=self.reservation(self.b,self.other);body=self.body([r2]);body["adjustments"][0]["device_id"]=self.other.pk
        pk2=self.save(body);self.decide(pk2,self.b)
        blocker2=CoordinationRequest.objects.create(actor=self.admin,request_id=uuid4(),plan_id=pk2,operation="execute",original_payload={},
            received_at=AT,deadline=AT+timedelta(seconds=30),entry=intake.register([(self.other.pk,self.t(18),self.t(20))],AT))
        status,result=self.execute(pk2);self.assertEqual(status,202);expired=CoordinationRequest.objects.get(request_id=result["request_id"])
        blocker2.result={"code":"REJECTED"};blocker2.save(update_fields=["result"]);self.clock=AT+timedelta(seconds=31)
        stop=Event();worker=Thread(target=recovery_loop,args=(stop,),daemon=True);worker.start()
        try:
            def completed_expiry():
                expired.refresh_from_db();return expired.result
            self.wait_until(completed_expiry);self.assertEqual(expired.result["code"],"EXECUTION_TIMEOUT")
        finally:stop.set();worker.join(8)
        self.assertFalse(worker.is_alive());r2.refresh_from_db();self.assertEqual(r2.version,1)
        self.evidence.append({"autonomous_success":request.result,"autonomous_timeout":expired.result})
