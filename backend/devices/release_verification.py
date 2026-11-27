"""Three independent account-bound release verification actions under the GPU lock."""
from copy import deepcopy
from datetime import datetime

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import is_aware, now

from . import matching, starts, uses
from .application import same_payload
from .availability import can_handoff, contact_data, optional_timestamp, visible_contacts
from .maintenance import fail, identity, request_uuid
from .models import (Device, DeviceUse, Notification, ProxyRelease, ReleaseVerification,
                     ReleaseVerificationRequest, Reservation)


def verification_data(row):
    if row is None:
        return None
    return {key: getattr(row, key) for key in ('id', 'usage_id', 'device_id', 'version', 'marked_by_id',
        'origin', 'reason', 'reservation_ids', 'release_event_id', 'verified_by_id', 'evidence', 'task_finished', 'gpu_free')} | {
        key: optional_timestamp(getattr(row, key)) for key in ('marked_at', 'obstruction_from_at', 'original_released_at', 'completed_at')
    } | {'qualified': row.completed_at is not None and row.task_finished is True and row.gpu_free is True}


def proxy_data(row):
    if row is None:
        return None
    return {key: getattr(row, key) for key in ('id', 'usage_id', 'verification_id', 'original_user_id', 'actor_id', 'evidence')} | {
        'released_at': row.released_at.isoformat()}


def case_data(usage):
    history = list(usage.verifications.order_by('version', 'pk'))
    owner = get_user_model().objects.filter(pk=usage.user_id, is_active=True).first()
    return {'usage': uses.use_data(usage), 'owner_id': usage.user_id, 'version': usage.verification_version,
        'pending': usage.release_pending_verification, 'contact': contact_data(owner, visible_contacts([usage.user_id])),
        'verification': verification_data(history[-1] if history else None),
        'history': [verification_data(row) for row in history],
        'proxy_release': proxy_data(ProxyRelease.objects.filter(usage=usage).first())}


def public_result(result):
    """Receipts freeze business facts; private contact disclosure is always current."""
    result = deepcopy(result)
    case = result.get('case')
    if case:
        # Older committed receipts predate these immutable provenance fields.
        # Project only the additive metadata; preserve every frozen business fact.
        for snapshot in [*case.get('history', []), case.get('verification')]:
            if snapshot and ('origin' not in snapshot or 'obstruction_from_at' not in snapshot):
                source = ReleaseVerification.objects.filter(pk=snapshot['id'], usage_id=case['usage']['id']).first()
                if source:
                    snapshot.setdefault('origin', source.origin)
                    snapshot.setdefault('obstruction_from_at', optional_timestamp(source.obstruction_from_at))
        owner = get_user_model().objects.filter(pk=case['owner_id'], is_active=True).first()
        case['contact'] = contact_data(owner, visible_contacts([case['owner_id']]))
    return result


def attach_blocked_reservations(usage, row, checked_at):
    linked = set(row.reservation_ids)
    for reservation in Reservation.objects.filter(device_id=usage.device_id, started_at__isnull=True,
            start_at__lte=checked_at).exclude(pk=usage.reservation_id).select_related('device'):
        unreleased_overlap = usage.start_at < reservation.end_at and (usage.released_at is None or usage.released_at > reservation.start_at)
        verified_end = row.completed_at if row.task_finished and row.gpu_free else None
        pending_overlap = row.obstruction_from_at < reservation.end_at and (verified_end is None or verified_end > reservation.start_at)
        if not (unreleased_overlap or pending_overlap):
            continue
        window = starts.registration_window(reservation, checked_at)
        reasons = window.blockers + reservation.start_reasons
        if (window.preserved or reservation.status == 'UNABLE_TO_START') and any(
                item.get('code') in {'USE_NOT_RELEASED', 'RELEASE_PENDING_VERIFICATION'}
                and starts.reason_contact_id(item) == usage.user_id for item in reasons):
            linked.add(reservation.pk)
    if linked != set(row.reservation_ids):
        row.reservation_ids = sorted(linked)
        row.save(update_fields=['reservation_ids'])


def description(payload, key):
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip() or '\x00' in value:
        fail('INVALID_INPUT', '请填写线下反馈或核实依据', 400)
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        fail('INVALID_INPUT', '描述含无效字符', 400)
    return value.strip()


def change(usage_id, operation, payload, actor_id):
    request_id = request_uuid(payload)
    version = payload.get('expected_version')
    if type(version) is not int or version < 0 or 'expected_released_at' not in payload:
        fail('INVALID_INPUT', '请提供当前版本和原释放快照', 400)
    snapshot = payload['expected_released_at']
    if snapshot is not None:
        try:
            if not isinstance(snapshot, str) or '\x00' in snapshot or not is_aware(datetime.fromisoformat(snapshot)):
                raise ValueError
            snapshot.encode('utf-8')
        except (TypeError, ValueError, OverflowError):
            fail('INVALID_INPUT', '原释放快照须为空或含时区的有效时间', 400)
    value = description(payload, 'reason') if operation == 'mark' else description(payload, 'evidence') if operation == 'verify' else None
    if operation == 'verify' and any(type(payload.get(key)) is not bool for key in ('task_finished', 'gpu_free')):
        fail('INVALID_INPUT', '请明确任务结束与GPU腾出两项结论', 400)
    device_id = DeviceUse.objects.filter(pk=usage_id).values_list('device_id', flat=True).first()
    if device_id is None:
        fail('USE_NOT_FOUND', '找不到原用卡记录', 404)
    with transaction.atomic():
        device = Device.objects.select_for_update(no_key=True).get(pk=device_id)
        involved = {actor_id}
        involved.update(DeviceUse.objects.filter(device=device).values_list('user_id', flat=True))
        involved.update(Reservation.objects.filter(device=device).values_list('user_id', flat=True))
        involved.update(get_user_model().objects.filter(is_active=True, groups__name='admin').values_list('pk', flat=True))
        accounts = matching._lock_waits(device_id, extra_accounts=involved)
        identity(accounts[actor_id], 'admin')
        previous = ReleaseVerificationRequest.objects.filter(actor_id=actor_id, request_id=request_id).first()
        if previous:
            if previous.usage_id != usage_id or previous.operation != operation or not same_payload(previous.original_payload, payload):
                fail('REQUEST_ID_ALREADY_USED', '原编号已绑定其他核实操作', 409)
            return previous.http_status, public_result(previous.result)
        usage = DeviceUse.objects.select_related('device__server', 'reservation').get(pk=usage_id)
        if usage.device_id != device_id:
            fail('STALE_VERIFICATION', '原用卡设备已变，请刷新并保留输入')
        row = usage.verifications.order_by('-version', '-pk').first()
        checked_at = now()
        if checked_at < usage.start_at or matching.clock_uncertain(device_id, checked_at) or (row and checked_at < (row.completed_at or row.marked_at)):
            fail('VERIFICATION_CLOCK_UNCERTAIN', '时间早于已确认事实，请保留原编号稍后重试', 503)
        rejection = None
        if DeviceUse.objects.filter(device_id=device_id, start_at__lte=checked_at).filter(
                Q(start_at__gt=usage.start_at) | Q(start_at=usage.start_at, pk__gt=usage.pk)).exists():
            rejection = ('STALE_VERIFICATION', '该GPU已有后继用卡，请刷新，原输入已保留')
        elif version != usage.verification_version or payload['expected_released_at'] != optional_timestamp(usage.released_at):
            rejection = ('STALE_VERIFICATION', '原用卡或核实版本已变，请刷新，输入已保留')
        elif operation == 'mark' and usage.release_pending_verification and row is not None:
            rejection = ('VERIFICATION_ALREADY_PENDING', '已有待核实记录，请刷新后处理')
        elif operation != 'mark' and row is None:
            rejection = ('VERIFICATION_REQUIRED', '请先独立标记待核实')
        elif operation == 'verify' and not usage.release_pending_verification:
            rejection = ('VERIFICATION_REQUIRED', '本次核实已完成，请刷新')
        elif operation == 'proxy' and not (row.completed_at and row.task_finished and row.gpu_free) :
            rejection = ('VERIFICATION_NOT_QUALIFIED', '须先确认任务结束且GPU腾出并保存依据')
        if rejection:
            status, code, message = 409, *rejection
        else:
            status = 200
            # Settle expiry against the original open interval before clearing it.
            reservations = list(Reservation.objects.filter(device=device, status='CONFIRMED', started_at__isnull=True).select_related('device').order_by('pk'))
            for reservation in reservations:
                starts.advance_window(reservation, starts.registration_window(reservation, checked_at), checked_at,
                    pending=starts.timely_ingress(reservation, checked_at, None))
            if row is not None:
                attach_blocked_reservations(usage, row, checked_at)
            if operation == 'mark':
                usage.verification_version += 1
                row = ReleaseVerification.objects.create(usage=usage, device=device, version=usage.verification_version,
                    marked_at=checked_at, marked_by_id=actor_id, reason=value, original_released_at=usage.released_at,
                    origin='LEGACY_ADOPTED' if usage.release_pending_verification else 'EXPLICIT_MARK',
                    obstruction_from_at=(usage.released_at or usage.start_at) if usage.release_pending_verification else checked_at,
                    release_event=getattr(usage, 'release_match', None),
                    reservation_ids=[r.pk for r in reservations if r.status == Reservation.Status.CONFIRMED
                        and r.start_at <= checked_at < r.end_at and r.pk != usage.reservation_id])
                usage.release_pending_verification = True
                usage.release_verified_at = None
                code, message = 'RELEASE_MARKED', '已标记释放待核实'
            elif operation == 'verify':
                # A negative conclusion stays in history; a new pending episode captures the next investigation.
                if row.completed_at is not None:
                    row = ReleaseVerification.objects.create(usage=usage, device=device, version=usage.verification_version,
                        marked_at=row.marked_at, marked_by_id=row.marked_by_id, reason=row.reason,
                        origin=row.origin, obstruction_from_at=row.obstruction_from_at,
                        original_released_at=row.original_released_at, reservation_ids=row.reservation_ids)
                row.completed_at, row.verified_by_id, row.evidence = checked_at, actor_id, value
                row.release_event = getattr(usage, 'release_match', None)
                row.task_finished, row.gpu_free = payload['task_finished'], payload['gpu_free']
                row.save()
                usage.verification_version += 1
                if row.task_finished and row.gpu_free:
                    usage.release_pending_verification = False
                    usage.release_verified_at = checked_at
                code, message = 'RELEASE_VERIFIED', '已保存核实依据与结论'
            elif usage.released_at is not None:
                code, message = 'RELEASE_ALREADY_RECORDED', '原使用者已登记释放，保留原时刻'
            else:
                uses.settle_release(usage, checked_at)
                audit = ProxyRelease.objects.create(usage=usage, verification=row, original_user_id=usage.user_id,
                    actor_id=actor_id, evidence=row.evidence, released_at=checked_at)
                recipients = {usage.user_id} | set(Reservation.objects.filter(pk__in=row.reservation_ids).values_list('user_id', flat=True))
                Notification.objects.bulk_create([Notification(recipient_id=uid, device=device, usage=usage,
                    proxy_release=audit, kind='PROXY_RELEASE', trigger_at=checked_at, created_at=checked_at,
                    event_key=f'PROXY_RELEASE:{audit.pk}') for uid in recipients])
                usage.verification_version += 1
                code, message = 'PROXY_RELEASED', '已代登记释放'
            usage.save(update_fields=['verification_version', 'release_pending_verification', 'release_verified_at'])
            if operation == 'mark':
                from .notifications import scan_device
                scan_device(device_id)
            if can_handoff(device_id, checked_at):
                for reservation in reservations:
                    starts.advance_window(reservation, starts.registration_window(reservation, checked_at), checked_at,
                        pending=starts.timely_ingress(reservation, checked_at, None))
                transaction.on_commit(lambda: resume_matching(device_id), robust=True)
        result = {'request_id': str(request_id), 'code': code, 'message': message, 'decided_at': checked_at.isoformat(),
            'device_id': device_id, 'case': case_data(usage), 'can_handoff': can_handoff(device_id, checked_at)}
        result['case']['contact'] = None
        ReleaseVerificationRequest.objects.create(actor_id=actor_id, request_id=request_id, usage=usage,
            operation=operation, original_payload=payload, http_status=status, result=result)
        return status, public_result(result)


def resume_matching(device_id):
    from .models import DeviceUseReleaseMatch
    from .claims import _rematch
    for event_id in DeviceUseReleaseMatch.objects.filter(usage__device_id=device_id).order_by('pk').values_list('pk', flat=True):
        matching.process_event(release_event_id=event_id)
    _rematch(device_id)
