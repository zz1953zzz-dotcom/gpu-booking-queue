"""Short, account-bound cancellation decisions tied to the original wait round."""
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils.timezone import now

from . import claims
from .application import parse_request_id, same_payload, valid_device_id
from .models import ClaimAllocation, ClaimHold, Device, DeviceWait, MatchHandoff, WaitCancellation, WaitCancelRequest
from .starts import active_member
from .waiting import QUOTA_STATUSES


CANCEL_FIELDS = {"request_id", "expected_status", "expected_allocation_id"}


class RequestIdAlreadyUsed(Exception):
    pass


def normalize(payload):
    request_id = parse_request_id(payload.get("request_id"))
    if request_id is None:
        raise ValueError("请提供有效的取消请求编号（UUID）")
    if payload.get("expected_status") not in QUOTA_STATUSES:
        raise ValueError("请提供原等待的占名额状态快照")
    allocation_id = payload.get("expected_allocation_id")
    if "expected_allocation_id" not in payload or (allocation_id is not None and not valid_device_id(allocation_id)):
        raise ValueError("请提供原分配编号或 null")
    if payload["expected_status"] in {"READY", "PROCESSING"} and allocation_id is None:
        raise ValueError("待领取或领取处理中必须绑定原分配编号")
    return request_id


def original_response(receipt, wait_id, payload):
    if receipt.wait_id != wait_id or not same_payload(receipt.original_payload, payload):
        raise RequestIdAlreadyUsed
    return receipt.http_status, receipt.result


def request_data(receipt):
    return {"server_time": now().isoformat(), "request_id": str(receipt.request_id),
            "wait_id": receipt.wait_id, "original_payload": receipt.original_payload,
            "result": receipt.result}


def _rematch(cancellation_id):
    from .matching import refresh_handoff
    event = WaitCancellation.objects.select_related("wait").get(pk=cancellation_id)
    handoff, _ = MatchHandoff.objects.get_or_create(device_id=event.wait.device_id,
        release_event=None, cancellation_event=None, application_event=None, wait_cancellation_event=event)
    return refresh_handoff(handoff.pk, nowait=True)


def _lock(seed, account_id):
    device = Device.objects.select_for_update(of=("self",), no_key=True).select_related("server").get(pk=seed.device_id)
    account = get_user_model().objects.select_for_update(no_key=True).get(pk=account_id)
    list(ClaimHold.objects.filter(allocation__wait_id=seed.pk).order_by("pk").select_for_update(no_key=True))
    waiting = DeviceWait.objects.select_for_update().get(pk=seed.pk, user_id=account_id)
    allocations = list(ClaimAllocation.objects.filter(wait_id=seed.pk).order_by("pk").select_for_update())
    return device, account, waiting, allocations


def cancel_wait(wait_id, *, account_id, payload):
    request_id = parse_request_id(payload.get("request_id"))
    account = get_user_model().objects.get(pk=account_id)
    if not active_member(account):
        raise PermissionError("仅当前有效组员可取消本人的等待")
    # Replay first, including malformed changed parameters; never retarget UUIDs.
    receipt = WaitCancelRequest.objects.filter(account_id=account_id, request_id=request_id).first() if request_id else None
    if receipt is not None:
        return original_response(receipt, wait_id, payload)
    request_id = normalize(payload)
    seed = DeviceWait.objects.get(pk=wait_id, user_id=account_id)
    with transaction.atomic():
        device, account, waiting, allocations = _lock(seed, account_id)
        if not active_member(account):
            raise PermissionError("仅当前有效组员可取消本人的等待")
        receipt = WaitCancelRequest.objects.select_for_update().filter(account_id=account_id, request_id=request_id).first()
        if receipt is not None:
            return original_response(receipt, wait_id, payload)
        latest = allocations[-1] if allocations else None
        target = next((item for item in allocations if item.pk == payload["expected_allocation_id"]), None)
        checked_at = now()
        allocation_result = None
        applied = False
        code = "WAIT_CANCEL_STALE"
        message = "等待或分配快照已变化，请刷新后明确确认取消当前记录"
        decided_at = checked_at
        if payload["expected_status"] in {"READY", "PROCESSING"}:
            if target is not None:
                target.wait = waiting
                waiting.device = device
                target.hold = ClaimHold.objects.get(pk=target.hold_id)
                def decision_clock():
                    nonlocal decided_at
                    decided_at = now()
                    return decided_at
                advanced = claims._advance(target, checked_at, clock=decision_clock)
                if advanced is None:
                    _, allocation_result = claims._settle(target, "CANCELLED", decided_at, rematch=False)
                else:
                    _, allocation_result = advanced
                applied = target.outcome == "CANCELLED"
                code = "WAIT_CANCELLED" if applied else "WAIT_CANCEL_NOT_APPLIED"
                message = "已取消等待" if applied else allocation_result["message"] + "；原取消未应用，请刷新后另行确认当前等待"
                decided_at = target.decided_at
        elif (not any(item.active for item in allocations)
              and (latest.pk if latest else None) == payload["expected_allocation_id"]):
            if waiting.status == "CANCELLED":
                applied = True
                fact = WaitCancellation.objects.filter(wait=waiting).first()
                decided_at = fact.cancelled_at if fact else (
                    latest.decided_at if latest is not None and latest.outcome == "CANCELLED" else None)
                message = "已取消等待" if decided_at is not None else "历史等待已取消，原取消时刻未知"
            elif waiting.status in {"WAITING", "AFFECTED"} and waiting.status == payload["expected_status"]:
                ClaimHold.objects.filter(allocation__wait=waiting).exclude(status="CLOSED").update(status="CLOSED")
                DeviceWait.objects.filter(pk=wait_id).update(status="CANCELLED")
                waiting.status = "CANCELLED"
                applied = True
                message = "已取消等待"
            if applied:
                code = "WAIT_CANCELLED"
        if applied:
            # Unknown legacy timestamps stay unknown; do not fabricate a fact.
            if decided_at is not None:
                fact, created = WaitCancellation.objects.get_or_create(wait=waiting, defaults={"cancelled_at": decided_at})
                decided_at = fact.cancelled_at
                if created:
                    transaction.on_commit(lambda pk=fact.pk: _rematch(pk), robust=True)
            status, wait_status = 200, "CANCELLED"
        else:
            status, wait_status = 409, allocation_result["wait_status"] if allocation_result else waiting.status
        result = {"code": code, "request_id": str(request_id), "wait_id": wait_id,
                  "expected_status": payload["expected_status"], "expected_allocation_id": payload["expected_allocation_id"],
                  "decided_at": decided_at.isoformat() if decided_at else None,
                  "message": message, "wait_status": wait_status}
        if allocation_result is not None:
            result["allocation_result"] = allocation_result
        WaitCancelRequest.objects.create(account=account, request_id=request_id, wait=waiting,
            original_payload=payload, decided_at=decided_at, http_status=status, result=result)
        return status, result
