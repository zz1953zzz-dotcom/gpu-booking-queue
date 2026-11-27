from django.db import transaction

from .models import Device, Server


@transaction.atomic
def register_device(*, server, gpu_identifier, model, memory_gb):
    server, _ = Server.objects.get_or_create(name=server)
    return Device.objects.get_or_create(
        server=server,
        gpu_identifier=gpu_identifier,
        defaults={"model": model, "memory_gb": memory_gb},
    )


@transaction.atomic
def fill_missing_fields(device_id, *, model, memory_gb):
    device = Device.objects.select_for_update(of=("self",)).select_related("server").get(pk=device_id)
    filled_fields = []
    unchanged_fields = []
    for field, value in (("model", model), ("memory_gb", memory_gb)):
        if value is None:
            continue
        original = getattr(device, field)
        if original is None:
            setattr(device, field, value)
            filled_fields.append(field)
        elif original != value:
            unchanged_fields.append(field)

    if filled_fields:
        device.save(update_fields=filled_fields)
    return device, filled_fields, unchanged_fields
