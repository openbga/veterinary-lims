"""Identifiers of other systems on accessions, animals and specimens, the laboratory's list of
those systems, and their database rules.

An identifier belongs to exactly one existing record: one of three foreign keys, the one its kind
names (a check), to records that are never deleted (their own apps refuse it), so no cascade can
reach one. Among identifiers that have not ended, a system gives a matching key to at most one
record of each kind (a partial unique index); the key is computed by the application
(external_ids.identifiers.identifier_key) and the database checks only that it is given.

The triggers keep an identifier's id, system, kind, record, who added it and when, and whether it
is a demonstration value, for good; an ended identifier is not changed again; a cancelled accession
and its specimens take no new or corrected identifier (the check reads the accession under a row
lock, so a cancellation and such a write cannot both commit unseen by the other) and refuse at an
isolation stricter than READ COMMITTED, as external_ids.services does. A system keeps its id and
code. Neither table is ever deleted from. Whether a chosen system is active, and an animal's
status, are the services' rules. reset_demo, and the test runner's flush, empty the tables with
TRUNCATE, which fires no trigger.

Reversing this migration is refused while any system or identifier, or any audit event of one,
exists (GUARD, the last operation, so the first run on the way down).
"""

import django.core.validators
import django.db.models.deletion
import django.db.models.functions.text
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

# Freeze core.blank_text.NOT_BLANK_PATTERN for this migration.
NOT_BLANK = "[^\\u0009\\u000a\\u000b\\u000c\\u000d\\u001c\\u001d\\u001e\\u001f\\u0020\\u0085\\u00a0\\u1680\\u2000\\u2001\\u2002\\u2003\\u2004\\u2005\\u2006\\u2007\\u2008\\u2009\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]"

CREATE = """
CREATE FUNCTION external_ids_identifier_rules() RETURNS trigger AS $$
DECLARE
    accession_status text;
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Identifiers of other systems are saved only at READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF NEW.id IS DISTINCT FROM OLD.id
            OR NEW.system_id IS DISTINCT FROM OLD.system_id
            OR NEW.kind IS DISTINCT FROM OLD.kind
            OR NEW.accession_id IS DISTINCT FROM OLD.accession_id
            OR NEW.animal_id IS DISTINCT FROM OLD.animal_id
            OR NEW.specimen_id IS DISTINCT FROM OLD.specimen_id
            OR NEW.created_at IS DISTINCT FROM OLD.created_at
            OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
            OR NEW.demonstration IS DISTINCT FROM OLD.demonstration
        THEN
            RAISE EXCEPTION 'An identifier keeps its system, record and who added it, and whether '
                'it is a demonstration value.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF OLD.ended_at IS NOT NULL AND NEW IS DISTINCT FROM OLD THEN
            RAISE EXCEPTION 'An ended identifier is not changed again.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF (TG_OP = 'INSERT' OR NEW.value IS DISTINCT FROM OLD.value)
        AND (NEW.accession_id IS NOT NULL OR NEW.specimen_id IS NOT NULL)
    THEN
        -- The accession as it stands, held until this transaction ends: a cancellation waits for
        -- this write, and a write made while a cancellation is under way waits and reads it.
        SELECT a.status INTO accession_status
        FROM accessions_accession a
        WHERE a.id = COALESCE(
            NEW.accession_id,
            (SELECT s.accession_id FROM accessions_specimen s WHERE s.id = NEW.specimen_id)
        )
        FOR SHARE;
        IF accession_status = 'cancelled' THEN
            RAISE EXCEPTION 'A cancelled accession and its specimens take no new or corrected '
                'identifier.' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER external_ids_identifier_rules
    BEFORE INSERT OR UPDATE ON external_ids_externalidentifier
    FOR EACH ROW EXECUTE FUNCTION external_ids_identifier_rules();

CREATE FUNCTION external_ids_system_rules() RETURNS trigger AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
        OR NEW.code IS DISTINCT FROM OLD.code
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
    THEN
        RAISE EXCEPTION 'A system keeps its id and code.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER external_ids_system_rules
    BEFORE UPDATE ON external_ids_externalsystem
    FOR EACH ROW EXECUTE FUNCTION external_ids_system_rules();

CREATE FUNCTION external_ids_record_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Systems and identifiers of other systems are kept, never deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER external_ids_identifier_is_kept
    BEFORE DELETE ON external_ids_externalidentifier
    FOR EACH ROW EXECUTE FUNCTION external_ids_record_is_kept();
CREATE TRIGGER external_ids_system_is_kept
    BEFORE DELETE ON external_ids_externalsystem
    FOR EACH ROW EXECUTE FUNCTION external_ids_record_is_kept();
"""
DROP = """
DROP TRIGGER IF EXISTS external_ids_system_is_kept ON external_ids_externalsystem;
DROP TRIGGER IF EXISTS external_ids_identifier_is_kept ON external_ids_externalidentifier;
DROP FUNCTION IF EXISTS external_ids_record_is_kept();
DROP TRIGGER IF EXISTS external_ids_system_rules ON external_ids_externalsystem;
DROP FUNCTION IF EXISTS external_ids_system_rules();
DROP TRIGGER IF EXISTS external_ids_identifier_rules ON external_ids_externalidentifier;
DROP FUNCTION IF EXISTS external_ids_identifier_rules();
"""

# Refuse the reverse while any record of this app, or any audit event of one, is kept. First hold
# both tables, in the order the writers take them (the system, then its identifiers: a writer under
# way finishes first, and none starts), then look. Plain SQL, self-contained; the last operation,
# so the first run on the way down.
GUARD = """
DO $$
BEGIN
    LOCK TABLE external_ids_externalsystem, external_ids_externalidentifier
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM external_ids_externalsystem)
        OR EXISTS (SELECT 1 FROM external_ids_externalidentifier)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type LIKE 'external\\_ids.%')
    THEN
        RAISE EXCEPTION 'Systems or identifiers of other systems, or their history, exist: this '
            'migration is not reversed while they are kept. Nothing of the external identifiers '
            'app was changed; a migration of another app unapplied before this refusal is applied '
            'again by running "manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        # The animal table comes through accessions (0001 depends on animals 0004). No direct
        # dependency on the latest animals migration: unapplying animals then meets its own
        # guard first, as before this app existed.
        ("accessions", "0004_specimen_database_rules"),
        ("core", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ExternalSystem",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "code",
                    models.CharField(
                        error_messages={"unique": "Another system already uses this code."},
                        help_text="The laboratory's short code, for example RVC-VISIT. Letters are saved as capitals. It never changes once saved.",
                        max_length=20,
                        unique=True,
                        validators=[
                            django.core.validators.RegexValidator(
                                "^[A-Z0-9][A-Z0-9_-]*$",
                                "Use capital letters, digits, hyphens and underscores, starting with a letter or digit.",
                            )
                        ],
                    ),
                ),
                (
                    "name",
                    models.CharField(
                        help_text="The system or organization that gives the numbers, for example Riverside Veterinary Clinic or State animal health records.",
                        max_length=120,
                    ),
                ),
                (
                    "scheme",
                    models.CharField(
                        help_text="Which of its numbers these are, for example Visit number, Requisition number or Accession number.",
                        max_length=80,
                    ),
                ),
                ("is_active", models.BooleanField(default=True, verbose_name="Active")),
                ("revision", models.PositiveIntegerField(default=1)),
                (
                    "created_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
            ],
            options={
                "verbose_name": "external system",
                "ordering": ["name", "scheme", "pk"],
                "constraints": [
                    models.UniqueConstraint(
                        django.db.models.functions.text.Lower("name"),
                        django.db.models.functions.text.Lower("scheme"),
                        condition=models.Q(("is_active", True)),
                        name="externalsystem_active_name_scheme",
                        violation_error_message="Another active system has this name and scheme.",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("code__regex", "^[A-Z0-9][A-Z0-9_-]*$")),
                        name="externalsystem_code_format",
                        violation_error_message="Use capital letters, digits, hyphens and underscores in the code.",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("name__regex", NOT_BLANK)),
                        name="externalsystem_name_given",
                        violation_error_message="Write the system's name.",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("scheme__regex", NOT_BLANK)),
                        name="externalsystem_scheme_given",
                        violation_error_message="Write the scheme.",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="ExternalIdentifier",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("accession", "Accession"),
                            ("animal", "Animal"),
                            ("specimen", "Specimen"),
                        ],
                        max_length=10,
                    ),
                ),
                (
                    "value",
                    models.CharField(
                        help_text="Exactly as the other system writes it.",
                        max_length=200,
                        verbose_name="identifier",
                    ),
                ),
                ("key", models.CharField(editable=False, max_length=600)),
                (
                    "created_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                ("ended_at", models.DateTimeField(blank=True, null=True)),
                ("end_reason", models.TextField(blank=True)),
                ("revision", models.PositiveIntegerField(default=1)),
                (
                    "demonstration",
                    models.BooleanField(
                        db_default=False,
                        default=False,
                        editable=False,
                        help_text="An invented value the demonstration seed added: marked as one "
                        "wherever it is shown. Set when the identifier is added and never changed.",
                    ),
                ),
                (
                    "accession",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="external_identifiers",
                        to="accessions.accession",
                    ),
                ),
                (
                    "animal",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="external_identifiers",
                        to="animals.animal",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "ended_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "specimen",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="external_identifiers",
                        to="accessions.specimen",
                    ),
                ),
                (
                    "system",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="identifiers",
                        to="external_ids.externalsystem",
                    ),
                ),
            ],
            options={
                "verbose_name": "external identifier",
                "ordering": ["system__name", "system__scheme", "created_at", "pk"],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("accession__isnull", False),
                                ("kind", "accession"),
                                ("animal__isnull", True),
                                ("specimen__isnull", True),
                            ),
                            models.Q(
                                ("animal__isnull", False),
                                ("kind", "animal"),
                                ("accession__isnull", True),
                                ("specimen__isnull", True),
                            ),
                            models.Q(
                                ("kind", "specimen"),
                                ("specimen__isnull", False),
                                ("accession__isnull", True),
                                ("animal__isnull", True),
                            ),
                            _connector="OR",
                        ),
                        name="externalidentifier_one_record",
                        violation_error_message="An identifier is on exactly one record of its kind.",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(("ended_at__isnull", True)),
                        fields=("system", "kind", "key"),
                        name="externalidentifier_once_per_system",
                        violation_error_message="Another record of this kind already carries this identifier of this system.",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("value__regex", NOT_BLANK), ("key__regex", NOT_BLANK)),
                        name="externalidentifier_value_given",
                        violation_error_message="Type the identifier as the other system writes it.",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("end_reason", ""),
                                ("ended_at__isnull", True),
                                ("ended_by__isnull", True),
                            ),
                            models.Q(
                                ("end_reason__regex", NOT_BLANK),
                                ("ended_at__isnull", False),
                                ("ended_by__isnull", False),
                            ),
                            _connector="OR",
                        ),
                        name="externalidentifier_end_complete",
                        violation_error_message="An ended identifier records when, by whom and why.",
                    ),
                ],
            },
        ),
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
