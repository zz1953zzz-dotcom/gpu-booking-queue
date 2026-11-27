from django.db import migrations


def replace_contact_details(reasons):
    result = []
    for reason in reasons:
        if isinstance(reason, dict) and "contact" in reason:
            reason = reason.copy()
            contact = reason.pop("contact")
            user_id = contact.get("user_id") if isinstance(contact, dict) else None
            reason.setdefault("contact_user_id", user_id)
        result.append(reason)
    return result


def remove_cached_start_contacts(apps, schema_editor):
    alias = schema_editor.connection.alias
    reservation = apps.get_model("devices", "Reservation")
    request = apps.get_model("devices", "ReservationStartRequest")

    for item in reservation.objects.using(alias).exclude(start_reasons=[]).only("start_reasons").iterator():
        sanitized = replace_contact_details(item.start_reasons)
        if sanitized != item.start_reasons:
            item.start_reasons = sanitized
            item.save(using=alias, update_fields=["start_reasons"])

    for item in request.objects.using(alias).filter(result__has_key="blockers").only("result").iterator():
        sanitized = replace_contact_details(item.result["blockers"])
        if sanitized != item.result["blockers"]:
            item.result["blockers"] = sanitized
            item.save(using=alias, update_fields=["result"])


class Migration(migrations.Migration):
    dependencies = [("devices", "0008_reservation_start")]
    operations = [migrations.RunPython(remove_cached_start_contacts, migrations.RunPython.noop)]
