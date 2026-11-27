from django.db import migrations, models


def retain_existing_boundaries(apps, schema_editor):
    Row = apps.get_model('devices', 'ReleaseVerification')
    Row.objects.using(schema_editor.connection.alias).update(obstruction_from_at=models.F('marked_at'))


class Migration(migrations.Migration):
    dependencies = [('devices', '0025_release_verification_release_link')]
    operations = [
        migrations.AddField(model_name='releaseverification', name='origin', field=models.CharField(default='EXPLICIT_MARK', max_length=20, choices=[('EXPLICIT_MARK', 'EXPLICIT_MARK'), ('LEGACY_ADOPTED', 'LEGACY_ADOPTED')])),
        migrations.AddField(model_name='releaseverification', name='obstruction_from_at', field=models.DateTimeField(null=True)),
        migrations.RunPython(retain_existing_boundaries, migrations.RunPython.noop),
        migrations.AlterField(model_name='releaseverification', name='obstruction_from_at', field=models.DateTimeField()),
    ]
