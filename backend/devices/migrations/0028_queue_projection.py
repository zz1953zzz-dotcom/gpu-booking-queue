from django.db import migrations


SQL = """
CREATE FUNCTION coordination_queue_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP = 'INSERT' THEN
   PERFORM id FROM devices_device WHERE id=NEW.device_id FOR UPDATE;
   SELECT CASE WHEN coalesce(max(effective_order),0)=0 THEN 0 ELSE max(effective_order)+1 END
     INTO NEW.effective_order FROM devices_devicewait WHERE device_id=NEW.device_id;
   UPDATE devices_device SET queue_generation=queue_generation+1 WHERE id=NEW.device_id;
   RETURN NEW;
 ELSIF TG_OP = 'DELETE' THEN
   UPDATE devices_device SET queue_generation=queue_generation+1 WHERE id=OLD.device_id;
   RETURN OLD;
 ELSIF (OLD.status, OLD.device_id, OLD.effective_order, OLD.user_id, OLD.registered_at, OLD.sequence, OLD.duration_minutes)
       IS DISTINCT FROM (NEW.status, NEW.device_id, NEW.effective_order, NEW.user_id, NEW.registered_at, NEW.sequence, NEW.duration_minutes) THEN
   UPDATE devices_device SET queue_generation=queue_generation+1 WHERE id IN (OLD.device_id,NEW.device_id);
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER coordination_queue_change BEFORE INSERT OR UPDATE OR DELETE ON devices_devicewait
 FOR EACH ROW EXECUTE FUNCTION coordination_queue_change();
"""


class Migration(migrations.Migration):
    dependencies = [("devices", "0027_arrangement_coordination")]
    operations = [migrations.RunSQL(SQL, "DROP TRIGGER coordination_queue_change ON devices_devicewait; DROP FUNCTION coordination_queue_change();")]
