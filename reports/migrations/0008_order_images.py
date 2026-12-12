"""A change to the printed images on a reopened order can itself be a correction."""

from django.db import migrations

CREATE = """
CREATE FUNCTION reports_printed_images(manifest jsonb) RETURNS jsonb AS $$
    SELECT jsonb_agg(jsonb_build_array(item -> 'caption', item -> 'sha256') ORDER BY position)
    FROM jsonb_array_elements(manifest) WITH ORDINALITY AS images(item, position)
$$ LANGUAGE sql IMMUTABLE;

ALTER FUNCTION reports_needs_correction(bigint) RENAME TO reports_needs_correction_before_images;
CREATE FUNCTION reports_needs_correction(test_id bigint) RETURNS boolean AS $$
    SELECT reports_needs_correction_before_images(test_id) AND NOT EXISTS (
        SELECT FROM reports_amendmenttarget t
        JOIN reports_reportedorder p ON p.id = t.reported_id
        JOIN results_review r ON r.id = p.review_id
        WHERE p.order_id = test_id
          AND reports_printed_images(r.image_manifest) IS DISTINCT FROM
              reports_printed_images(results_image_manifest(test_id))
          AND NOT EXISTS (SELECT FROM reports_reportversion WHERE amendment_id = t.amendment_id)
    )
$$ LANGUAGE sql STABLE;

-- Compare only reports with images. The issuing service takes the accession row
-- first. Every reported order is separately bound to its exact accepting review.
CREATE FUNCTION reports_check_images() RETURNS trigger AS $$
DECLARE
    expected jsonb;
    actual jsonb;
BEGIN
    SELECT jsonb_agg(jsonb_build_object(
        'order', o.id, 'images', (
            SELECT jsonb_agg(jsonb_build_object(
                'caption', item -> 'caption', 'sha256', f.sha256,
                'jpeg', replace(encode(f.rendition, 'base64'), chr(10), ''),
                'width', f.width, 'height', f.height
            ) ORDER BY position)
            FROM jsonb_array_elements(r.image_manifest) WITH ORDINALITY AS pictures(item, position)
            JOIN results_orderfile f ON f.attachment_id = (item ->> 'file')::bigint
                AND f.order_id = o.id
        )
    ) ORDER BY o.id)
    INTO expected
    FROM accessions_orderedtest o
    JOIN LATERAL (
        SELECT image_manifest FROM results_review WHERE order_id = o.id ORDER BY number DESC LIMIT 1
    ) r ON true
    WHERE o.accession_id = NEW.accession_id AND o.status = 'reviewed' AND r.image_manifest IS NOT NULL;
    SELECT jsonb_agg(jsonb_build_object('order', test -> 'order', 'images', test -> 'images')
                     ORDER BY test -> 'order')
    INTO actual FROM jsonb_array_elements(NEW.content::jsonb -> 'specimens') specimen,
        jsonb_array_elements(specimen -> 'tests') test WHERE test ? 'images';
    IF actual IS DISTINCT FROM expected THEN
        RAISE EXCEPTION 'Release exactly the reviewed order images and captions.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_verified_images BEFORE INSERT ON reports_reportversion
    FOR EACH ROW EXECUTE FUNCTION reports_check_images();
"""

DROP = """
DROP TRIGGER reports_verified_images ON reports_reportversion;
DROP FUNCTION reports_check_images();
DROP FUNCTION reports_needs_correction(bigint);
ALTER FUNCTION reports_needs_correction_before_images(bigint) RENAME TO reports_needs_correction;
DROP FUNCTION reports_printed_images(jsonb);
"""

GUARD = """
DO $$
BEGIN
    LOCK TABLE results_orderfile IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT FROM results_orderfile) THEN
        RAISE EXCEPTION 'reports.0008_order_images cannot be unapplied while order files exist. '
            'Run "manage.py migrate" to restore later migrations.' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("reports", "0007_narrative"),
        ("results", "0010_order_images"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
