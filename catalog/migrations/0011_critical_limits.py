"""Optional, exact critical limits stay with their reference interval."""

from django.db import migrations, models

import catalog.interval_models

CREATE = """
ALTER TABLE catalog_referenceinterval
    ADD CONSTRAINT refinterval_critical_low_digits
        CHECK (scale(critical_low) <= 6 AND abs(critical_low) < 1000000000000),
    ADD CONSTRAINT refinterval_critical_high_digits
        CHECK (scale(critical_high) <= 6 AND abs(critical_high) < 1000000000000);

CREATE FUNCTION catalog_fixed_critical_limits() RETURNS trigger AS $$
BEGIN
    IF OLD.critical_low::text IS DISTINCT FROM NEW.critical_low::text
        OR OLD.critical_high::text IS DISTINCT FROM NEW.critical_high::text
    THEN
        RAISE EXCEPTION 'Critical limits never change. End the interval and add another.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER catalog_fixed_critical_limits
    BEFORE UPDATE ON catalog_referenceinterval
    FOR EACH ROW EXECUTE FUNCTION catalog_fixed_critical_limits();
"""

DROP = """
LOCK TABLE catalog_referenceinterval IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM catalog_referenceinterval
        WHERE critical_low IS NOT NULL OR critical_high IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'catalog.0011_critical_limits cannot be unapplied while critical limits exist.'
            USING ERRCODE = 'object_in_use';
    END IF;
END;
$$;
DROP TRIGGER catalog_fixed_critical_limits ON catalog_referenceinterval;
DROP FUNCTION catalog_fixed_critical_limits();
ALTER TABLE catalog_referenceinterval
    DROP CONSTRAINT refinterval_critical_low_digits,
    DROP CONSTRAINT refinterval_critical_high_digits;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0010_calculation_settings"),
    ]

    operations = [
        migrations.AddField(
            model_name="referenceinterval",
            name="critical_high",
            field=catalog.interval_models.ExactDecimalField(
                blank=True,
                decimal_places=6,
                max_digits=18,
                null=True,
                verbose_name="Critical high limit",
            ),
        ),
        migrations.AddField(
            model_name="referenceinterval",
            name="critical_low",
            field=catalog.interval_models.ExactDecimalField(
                blank=True,
                decimal_places=6,
                max_digits=18,
                null=True,
                verbose_name="Critical low limit",
            ),
        ),
        migrations.AddConstraint(
            model_name="referenceinterval",
            constraint=models.CheckConstraint(
                condition=models.Q(("critical_low__lte", models.F("critical_high"))),
                name="refinterval_critical_order",
                violation_error_message="The critical low limit cannot exceed the critical high limit.",
            ),
        ),
        migrations.RunSQL(CREATE, DROP),
    ]
