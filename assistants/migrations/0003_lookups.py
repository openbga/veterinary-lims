"""Look-ups: groups and classes in the policy, the classes a person approved, and the record
opened or the rows returned by each call. An approval's classes never change, as its tools."""

import django.contrib.postgres.fields
from django.db import migrations, models

_KEPT = """
CREATE OR REPLACE FUNCTION keep_assistant_approval() RETURNS trigger AS $$
BEGIN
    IF OLD.ended_at IS NOT NULL OR
        (NEW.id, NEW.user_id, NEW.client_id, NEW.client_name, NEW.registration_id,
         NEW.redirect_uri, NEW.resource, NEW.tools, NEW.approved_at, NEW.expires_at, NEW.standing
         {extra})
        IS DISTINCT FROM
        (OLD.id, OLD.user_id, OLD.client_id, OLD.client_name, OLD.registration_id,
         OLD.redirect_uri, OLD.resource, OLD.tools, OLD.approved_at, OLD.expires_at, OLD.standing
         {extra_old}) THEN
        RAISE EXCEPTION 'An approval cannot be changed or revived';
    END IF;
    IF (NEW.ended_at IS NULL AND (NEW.ended_by_id IS NOT NULL OR NEW.end_reason <> ''))
        OR (NEW.ended_at IS NOT NULL AND btrim(NEW.end_reason) = '') THEN
        RAISE EXCEPTION 'An ended connection needs a reason';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
SQL = _KEPT.format(extra=", NEW.classes", extra_old=", OLD.classes")
REVERSE = _KEPT.format(extra="", extra_old="")


def _codes():
    return django.contrib.postgres.fields.ArrayField(
        base_field=models.CharField(max_length=80), blank=True, default=list, size=None
    )


class Migration(migrations.Migration):
    dependencies = [("assistants", "0002_protect_history")]

    operations = [
        migrations.AddField(model_name="activity", name="classes", field=_codes()),
        migrations.AddField(
            model_name="activity",
            name="object_id",
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name="activity",
            name="object_type",
            field=models.CharField(blank=True, max_length=80),
        ),
        migrations.AddField(
            model_name="activity", name="row_count", field=models.PositiveIntegerField(null=True)
        ),
        migrations.AddField(model_name="connection", name="classes", field=_codes()),
        migrations.AddField(model_name="policy", name="classes", field=_codes()),
        migrations.AddField(model_name="policy", name="groups", field=_codes()),
        migrations.AlterField(
            model_name="activity",
            name="outcome",
            field=models.CharField(
                choices=[
                    ("allowed", "Allowed"),
                    ("denied", "Refused"),
                    ("invalid", "Invalid request"),
                    ("limited", "Rate limited"),
                    ("not_found", "Not found"),
                ],
                max_length=12,
            ),
        ),
        migrations.RunSQL(SQL, REVERSE),
    ]
