"""A changed susceptibility on a reopened order is a correction, as other values are."""

from django.db import migrations

CREATE = """
-- Compare the reported drugs without their catalog revision counters, as findings are.
CREATE FUNCTION reports_susceptibility_values(copy jsonb) RETURNS jsonb AS $$
    SELECT jsonb_set(copy, '{rows}', COALESCE((
        SELECT jsonb_agg(item #- '{drug,revision}' ORDER BY position)
        FROM jsonb_array_elements(copy -> 'rows') WITH ORDINALITY AS items(item, position)
    ), '[]'::jsonb))
$$ LANGUAGE sql IMMUTABLE STRICT;

-- Wrap the layer reports 0008 named, below the referrals item's own wrapper of
-- reports_needs_correction: the layers are joined by AND, and each migration then unwraps only
-- its own layer, whichever of the two is reversed first.
ALTER FUNCTION reports_needs_correction_before_images(bigint)
    RENAME TO reports_needs_correction_before_susceptibility;
CREATE FUNCTION reports_needs_correction_before_images(test_id bigint) RETURNS boolean AS $$
    SELECT reports_needs_correction_before_susceptibility(test_id) AND NOT EXISTS (
        SELECT FROM reports_amendmenttarget t
        JOIN reports_reportedorder p ON p.id = t.reported_id
        JOIN results_resultrevision v ON v.id = t.original_id
        JOIN results_result r ON r.id = v.result_id
        WHERE p.order_id = test_id AND r.revision > v.number
          AND reports_susceptibility_values(r.susceptibility)
              IS DISTINCT FROM reports_susceptibility_values(v.susceptibility)
          AND reports_amendment_open(t.amendment_id)
    )
$$ LANGUAGE sql STABLE;
"""

DROP = """
DROP FUNCTION reports_needs_correction_before_images(bigint);
ALTER FUNCTION reports_needs_correction_before_susceptibility(bigint)
    RENAME TO reports_needs_correction_before_images;
DROP FUNCTION reports_susceptibility_values(jsonb);
"""


class Migration(migrations.Migration):
    dependencies = [
        ("reports", "0019_merge_0009_necropsy_cases_0018_merge"),
        ("results", "0013_susceptibility"),
    ]

    operations = [migrations.RunSQL(CREATE, DROP)]
