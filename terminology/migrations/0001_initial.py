"""The code maps table and its database rules.

terminology.services refuses each of these earlier, with a message; the database refuses them
whatever path makes the change (a save, queryset.update, raw SQL):

- A map's id, what it points at (kind, local code, code system), its first day, whether it is a
  demonstration value, and who added it when, never change. Its code, display text, release and
  note can be corrected. Its end, once given, is never removed. No map is ever deleted: ending is
  the only way one stops applying.
- An end is not given or moved to a day already past, and an end reached no longer moves (a
  correction of the code, display text, release or note applies to every day the map is in use,
  and is not refused here). The database has no laboratory clock. It reads the UTC date, (now() AT TIME ZONE 'UTC')::date, which no session's time zone
  moves and which is within one day of any laboratory's day, and refuses conservatively: an end
  moved to earlier than the UTC date - 1, and any change to an end on the UTC date + 1 or earlier
  (it may already have been reached in the laboratory's zone). terminology.services is the exact
  rule. A new map with both days past is accepted: it adds an answer for those days.
- A map's code system and code each hold a character that is not whitespace: NOT_BLANK below,
  core.blank_text's pattern, which names every whitespace code point and so answers the same on
  every server whatever its locale (rule 28).
- At most one map of a record and a code system (capitals ignored) is in use on any day. The check
  takes the advisory lock of the key's bucket first (namespace 19580, the low four bits of the
  hashtext of kind, local code and the lower-cased system: one of 16, services.KEY_BUCKETS), as
  terminology.services does, so two such maps saved at the same time are decided one after the
  other and the second is refused. It reads under that lock, which is sound
  only when each statement sees what the previous holder committed, so it refuses at an isolation
  stricter than READ COMMITTED.

The function is this migration's own (terminology_codemap_*). reset_demo, and the test runner's
flush, empty the table with TRUNCATE, which fires no trigger.

Raw SQL is not an application path. An UPDATE of a map's end written by hand takes the row's lock
and then, in this trigger, its bucket's lock: the opposite order to terminology.services, which
takes the bucket first. Such an UPDATE run while the application changes the same map can
deadlock; PostgreSQL then cancels one of the two, and nothing is saved by it.

Unapplying this migration drops the table and its rules, so it is refused while any map, or any
audit event of a map or of a map import, exists (REFUSE_WHILE_KEPT, the last operation, so on the
reverse it runs first). An empty database unapplies cleanly.
"""

import django.db.models.deletion
import django.db.models.functions.text
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import terminology.models

# core.blank_text.NOT_BLANK_PATTERN as written here (rule 28): every whitespace code point
# named, so the answer is the same on every server. A literal, not an import, so that a later
# change there is a new migration.
NOT_BLANK = "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]"

RULES = r"""
CREATE FUNCTION terminology_codemap_rules() RETURNS trigger AS $$
DECLARE
    utc_day date := (now() AT TIME ZONE 'UTC')::date;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'A code map is never deleted: end it instead.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF NEW.id IS DISTINCT FROM OLD.id
            OR NEW.local_kind IS DISTINCT FROM OLD.local_kind
            OR NEW.local_code IS DISTINCT FROM OLD.local_code
            OR NEW.system IS DISTINCT FROM OLD.system
            OR NEW.valid_from IS DISTINCT FROM OLD.valid_from
            OR NEW.is_demo IS DISTINCT FROM OLD.is_demo
            OR NEW.created_at IS DISTINCT FROM OLD.created_at
            OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
        THEN
            RAISE EXCEPTION 'What a code map points at and its first day never change once '
                'saved. End it and add another.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF OLD.valid_to IS NOT NULL AND NEW.valid_to IS NULL THEN
            RAISE EXCEPTION 'A code map''s end, once given, is never removed.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.valid_to IS NOT DISTINCT FROM OLD.valid_to THEN
            RETURN NEW;
        END IF;
        -- No laboratory clock here: the UTC date is within a day of any laboratory's day, so
        -- these refuse up to a day earlier than terminology.services, which is exact.
        IF OLD.valid_to IS NOT NULL AND OLD.valid_to <= utc_day + 1 THEN
            RAISE EXCEPTION 'A code map''s end within a day of today, or past, no longer moves: '
                'it may already have been reached.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.valid_to < utc_day - 1 THEN
            RAISE EXCEPTION 'A code map''s end is not set earlier than yesterday: a map is '
                'not ended on a day already past.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted')
    THEN
        RAISE EXCEPTION 'Code maps are saved only at READ COMMITTED isolation: at a stricter '
            'level the check for another map in use on the same days reads a snapshot taken '
            'before the key''s lock.'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM pg_advisory_xact_lock(
        19580, hashtext(NEW.local_kind || '|' || NEW.local_code || '|' || lower(NEW.system)) & 15
    );
    IF (NEW.valid_to IS NULL OR NEW.valid_to > NEW.valid_from) AND EXISTS (
        SELECT 1 FROM terminology_codemap AS m
        WHERE m.local_kind = NEW.local_kind
            AND m.local_code = NEW.local_code
            AND lower(m.system) = lower(NEW.system)
            AND m.id IS DISTINCT FROM NEW.id
            AND (m.valid_to IS NULL OR m.valid_to > m.valid_from)
            AND (m.valid_to IS NULL OR NEW.valid_from < m.valid_to)
            AND (NEW.valid_to IS NULL OR m.valid_from < NEW.valid_to)
    ) THEN
        RAISE EXCEPTION 'Another code map of this record and code system is in use on some of '
            'the same days.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER terminology_codemap_rules
    BEFORE INSERT OR UPDATE ON terminology_codemap
    FOR EACH ROW EXECUTE FUNCTION terminology_codemap_rules();
CREATE TRIGGER terminology_codemap_is_kept
    BEFORE DELETE ON terminology_codemap
    FOR EACH ROW EXECUTE FUNCTION terminology_codemap_rules();
"""
DROP_RULES = """
DROP TRIGGER IF EXISTS terminology_codemap_is_kept ON terminology_codemap;
DROP TRIGGER IF EXISTS terminology_codemap_rules ON terminology_codemap;
DROP FUNCTION IF EXISTS terminology_codemap_rules();
"""

# Plain SQL on purpose: nothing here reads application code that may change later. The last
# operation, so on the reverse it runs first, before any rule or the table is dropped.
REFUSE_WHILE_KEPT = """
DO $$
BEGIN
    -- Wait for every transaction writing maps, then count what it committed: without the lock,
    -- a map added in a transaction still open would not be seen here, and the table would be
    -- dropped once it ends while its audit event stays. A map's audit event, and an import's,
    -- is written in the same transaction as a map row, so holding the table holds them too. The
    -- migration's transaction keeps the lock until it ends, so nothing is written between this
    -- check and the drop.
    LOCK TABLE terminology_codemap IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM terminology_codemap)
        OR EXISTS (
            SELECT 1 FROM core_auditevent
            WHERE object_type IN ('terminology.codemap', 'terminology.import')
        )
    THEN
        RAISE EXCEPTION 'terminology.0001_initial cannot be unapplied: the database holds code '
            'maps, or the recorded history of one or of a map import. Dropping the table would '
            'keep that history and attach it to new maps with the same ids. Run '
            '"manage.py migrate terminology" to apply the terminology migrations again.'
            USING ERRCODE = 'object_in_use';
    END IF;
END
$$;
"""


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("core", "__first__"),
    ]

    operations = [
        migrations.CreateModel(
            name="CodeMap",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "local_kind",
                    models.CharField(
                        choices=[
                            ("species", "Species"),
                            ("breed", "Breed"),
                            ("specimen_type", "Specimen type"),
                            ("test", "Test"),
                            ("component", "Test component"),
                            ("unit", "Unit"),
                            ("organism", "Organism"),
                            ("choice_value", "Result choice"),
                        ],
                        help_text="Which of the laboratory's lists the record is on.",
                        max_length=20,
                        verbose_name="Kind of record",
                    ),
                ),
                (
                    "local_code",
                    models.CharField(
                        help_text="The laboratory's code of the record. A breed, a test component and a result choice are written with the code they belong to first: DOG/BEAGLE, CBC/WBC, POS-NEG/POS.",
                        max_length=41,
                        verbose_name="Local code",
                    ),
                ),
                (
                    "system",
                    models.CharField(
                        help_text="The external code system, for example LOINC, SNOMED CT, UCUM, a NAHLN value set or another system the laboratory names. Capitals are ignored when systems are compared.",
                        max_length=120,
                        validators=[terminology.models.printed_text],
                        verbose_name="Code system",
                    ),
                ),
                (
                    "code",
                    models.CharField(
                        help_text="The code in that system, exactly as the system writes it.",
                        max_length=100,
                        validators=[terminology.models.printed_text],
                    ),
                ),
                (
                    "display",
                    models.CharField(
                        blank=True,
                        help_text="Optional. The system's display text for the code, as its release writes it.",
                        max_length=255,
                        validators=[terminology.models.printed_text],
                        verbose_name="Display text",
                    ),
                ),
                (
                    "system_release",
                    models.CharField(
                        blank=True,
                        help_text="Optional. The release or version of the system the code comes from.",
                        max_length=80,
                        validators=[terminology.models.printed_text],
                        verbose_name="Release",
                    ),
                ),
                (
                    "valid_from",
                    models.DateField(
                        help_text="The first day the map applies. It never changes once saved.",
                        verbose_name="In use from",
                    ),
                ),
                (
                    "valid_to",
                    models.DateField(
                        blank=True,
                        help_text="Optional. The first day the map no longer applies. Leave empty while it has no end.",
                        null=True,
                        verbose_name="Ends on",
                    ),
                ),
                (
                    "note",
                    models.TextField(
                        blank=True,
                        help_text="Optional. Why this code was chosen, or a reference the laboratory keeps. Do not put a person's contact details here.",
                        max_length=1000,
                    ),
                ),
                (
                    "is_demo",
                    models.BooleanField(
                        default=False, editable=False, verbose_name="Demonstration value"
                    ),
                ),
                ("revision", models.PositiveIntegerField(default=1)),
                (
                    "created_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["local_kind", "local_code", "system", "valid_from", "pk"],
                "constraints": [
                    models.UniqueConstraint(
                        models.F("local_kind"),
                        models.F("local_code"),
                        django.db.models.functions.text.Lower("system"),
                        models.F("valid_from"),
                        name="codemap_key_first_day",
                        violation_error_message="This record already has a map in this system from that day.",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            (
                                "local_kind__in",
                                [
                                    "species",
                                    "breed",
                                    "specimen_type",
                                    "test",
                                    "component",
                                    "unit",
                                    "organism",
                                    "choice_value",
                                ],
                            )
                        ),
                        name="codemap_local_kind",
                        violation_error_message="Choose a kind of record from the list.",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("local_code__regex", "^[A-Z0-9][A-Z0-9_-]*(/[A-Z0-9][A-Z0-9_-]*)?$")
                        ),
                        name="codemap_local_code_format",
                        violation_error_message="Use capital letters, digits, hyphens and underscores in the local code, with one slash between two codes.",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("local_code__contains", "/"),
                                ("local_kind__in", ("breed", "component", "choice_value")),
                            ),
                            models.Q(
                                models.Q(
                                    ("local_kind__in", ("breed", "component", "choice_value")),
                                    _negated=True,
                                ),
                                models.Q(("local_code__contains", "/"), _negated=True),
                            ),
                            _connector="OR",
                        ),
                        name="codemap_local_code_parts",
                        violation_error_message="A breed, a test component and a result choice are written with the code they belong to first and a slash; other records with their code alone.",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("system__regex", NOT_BLANK),
                            ("code__regex", NOT_BLANK),
                        ),
                        name="codemap_system_and_code_given",
                        violation_error_message="Give the code system and the code.",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("valid_to__isnull", True),
                            ("valid_to__gte", models.F("valid_from")),
                            _connector="OR",
                        ),
                        name="codemap_ends_after_start",
                        violation_error_message="The end cannot be before the first day in use.",
                    ),
                ],
            },
        ),
        migrations.RunSQL(RULES, DROP_RULES),
        migrations.RunSQL(migrations.RunSQL.noop, REFUSE_WHILE_KEPT),
    ]
