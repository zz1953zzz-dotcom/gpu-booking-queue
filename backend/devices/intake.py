"""Shared, atomic multi-GPU admission; no business locks are taken here."""
from django.db import connection
from django.db.models import Q
from django.utils.timezone import now

from .models import ApplicationRecoveryFence, IntakeEntry, IntakePeriod


def admission_lock():
    # A single short transaction serializes registration of whole batches. GPU
    # row locks are deliberately acquired only after this transaction commits.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(211, 0)")


def register(periods, received_at, application=None):
    entry = IntakeEntry.objects.create(created_at=received_at, application=application)
    IntakePeriod.objects.bulk_create([
        IntakePeriod(entry=entry, device_id=device, start_at=start, end_at=end)
        for device, start, end in set(periods)
    ])
    return entry


def has_predecessor(entry, checked_at=None):
    checked_at = checked_at or now()
    overlap = Q(pk__in=[])
    for period in entry.periods.all():
        overlap |= Q(periods__device_id=period.device_id, periods__start_at__lt=period.end_at,
                     periods__end_at__gt=period.start_at)
    live_application = Q(application__status="PROCESSING") & ~Q(application_id__in=
        ApplicationRecoveryFence.objects.filter(result__isnull=False).values("application_id"))
    live_maintenance = Q(maintenance__result__isnull=True, maintenance__deadline__gt=checked_at,
                         maintenance__isnull=False)
    live_coordination = Q(coordination__result__isnull=True, coordination__deadline__gt=checked_at,
                          coordination__isnull=False)
    application_overlap = overlap
    if entry.application_id is not None:
        # Ordinary applications share admission order on their target GPU only.
        # Source periods remain registered for coordination with maintenance;
        # two ordinary moves to different targets must not serialize on a source.
        application = entry.application
        application_overlap = Q(
            application__device_id=application.device_id,
            application__start_at__lt=application.end_at,
            application__end_at__gt=application.start_at,
        )
    return IntakeEntry.objects.filter(
        (application_overlap & live_application) | (overlap & (live_maintenance | live_coordination)), pk__lt=entry.pk,
    ).exists()


def application_predecessor(application):
    entry = IntakeEntry.objects.filter(application=application).first()
    return entry is not None and has_predecessor(entry)
