"""Animals, their identifiers and the animal number counter.

Unapplying this migration drops the three tables. It refuses while any animal, identifier or
audit event of one exists: the events would otherwise stay behind under the ids that the next
animals recorded after reapplying it take again, and show on their pages as their history. Empty
tables are dropped as usual.
"""

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

import animals.models

# Run first when this migration is unapplied (it is the last operation), before any table goes.
KEEP_RECORDED_ANIMALS = """
DO $$
DECLARE
    animals bigint := (SELECT count(*) FROM animals_animal);
    identifiers bigint := (SELECT count(*) FROM animals_animalidentifier);
    events bigint := (
        SELECT count(*) FROM core_auditevent
        WHERE object_type IN ('animals.animal', 'animals.animalidentifier')
    );
BEGIN
    IF animals + identifiers + events > 0 THEN
        RAISE EXCEPTION
            'Refusing to unapply animals.0003: % animals, % identifiers and % audit events of '
            'them are recorded. Their history would attach to the animals recorded after it is '
            'applied again.', animals, identifiers, events
            USING ERRCODE = 'restrict_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("animals", "0002_database_rules"),
        ("clients", "0002_database_rules"),
        ("core", "0001_initial"),  # core_auditevent, which the reverse guard reads
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AnimalNumberCounter",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("key", models.CharField(max_length=40, unique=True)),
                ("last", models.PositiveBigIntegerField(default=0)),
            ],
            options={
                "abstract": False,
            },
        ),
        migrations.CreateModel(
            name="Animal",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("number", models.CharField(editable=False, max_length=20, unique=True)),
                (
                    "name",
                    models.CharField(
                        blank=True,
                        help_text="The name the client uses. Leave blank for an animal known by its identifiers.",
                        max_length=80,
                        verbose_name="Animal name",
                    ),
                ),
                (
                    "breed_text",
                    models.CharField(
                        blank=True,
                        help_text="For a breed not on the species' list, or a cross, as the submitter wrote it.",
                        max_length=80,
                        verbose_name="Breed as written",
                    ),
                ),
                (
                    "sex",
                    models.CharField(
                        choices=[
                            ("male", "Male"),
                            ("female", "Female"),
                            ("male_castrated", "Castrated male"),
                            ("female_spayed", "Spayed female"),
                            ("unknown", "Unknown"),
                        ],
                        default="unknown",
                        max_length=20,
                    ),
                ),
                (
                    "birth_date",
                    models.DateField(blank=True, null=True, verbose_name="Date of birth"),
                ),
                (
                    "estimated_age_value",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="When the date of birth is not known.",
                        max_digits=6,
                        null=True,
                        verbose_name="Estimated age",
                    ),
                ),
                (
                    "estimated_age_unit",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("days", "Days"),
                            ("weeks", "Weeks"),
                            ("months", "Months"),
                            ("years", "Years"),
                        ],
                        max_length=10,
                        verbose_name="Age unit",
                    ),
                ),
                (
                    "estimated_age_given_on",
                    models.DateField(
                        blank=True,
                        help_text="The day the estimate was true, so the age can be worked out on later days.",
                        null=True,
                        verbose_name="Age given on",
                    ),
                ),
                (
                    "markings",
                    models.TextField(
                        blank=True,
                        help_text="As the submitter describes them, for example Black and tan, white blaze.",
                        max_length=500,
                        verbose_name="Colour and markings",
                    ),
                ),
                (
                    "owner_name",
                    models.CharField(
                        blank=True,
                        help_text="For a practice's patient. Not shown in the change history.",
                        max_length=160,
                        verbose_name="Owner's name",
                    ),
                ),
                ("is_active", models.BooleanField(default=True, verbose_name="Active")),
                ("revision", models.PositiveIntegerField(default=1)),
                (
                    "created_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    "breed",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="animals",
                        to="animals.breed",
                    ),
                ),
                (
                    "client",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="animals",
                        to="clients.client",
                        verbose_name="client organization",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "species",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="animals",
                        to="animals.species",
                    ),
                ),
            ],
            options={
                "ordering": ["-pk"],
            },
        ),
        migrations.CreateModel(
            name="AnimalIdentifier",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "scheme",
                    models.CharField(
                        choices=[
                            ("ain", "Official animal identification number (AIN)"),
                            ("microchip", "Microchip"),
                            ("nues_tag", "NUES ear tag"),
                            ("ear_tag", "Ear tag"),
                            ("tattoo", "Tattoo"),
                            ("brand", "Brand"),
                            ("registration", "Registration number"),
                            ("client_own", "Client's own number"),
                            ("other", "Other"),
                        ],
                        max_length=20,
                    ),
                ),
                (
                    "value",
                    models.CharField(
                        help_text="Exactly as written on the tag, chip or form, apart from spaces before or after it. Compared by its letters and digits only.",
                        max_length=60,
                        verbose_name="Identifier",
                    ),
                ),
                (
                    "value_key",
                    models.GeneratedField(
                        db_persist=True,
                        expression=animals.models.IdentifierKey(models.F("value")),
                        output_field=models.CharField(max_length=60),
                    ),
                ),
                ("is_active", models.BooleanField(default=True, verbose_name="Active")),
                ("revision", models.PositiveIntegerField(default=1)),
                (
                    "created_at",
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    "animal",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="identifiers",
                        to="animals.animal",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-is_active", "pk"],
            },
        ),
        migrations.AddConstraint(
            model_name="animal",
            constraint=models.CheckConstraint(
                condition=models.Q(("number__regex", "^AN-[0-9]{6,}$")),
                name="animal_number_format",
                violation_error_message="An animal number is AN- and at least six digits.",
            ),
        ),
        migrations.AddConstraint(
            model_name="animal",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("sex__in", ["male", "female", "male_castrated", "female_spayed", "unknown"])
                ),
                name="animal_sex_value",
                violation_error_message="Choose a sex from the list.",
            ),
        ),
        migrations.AddConstraint(
            model_name="animal",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("birth_date__isnull", True),
                    ("estimated_age_value__isnull", True),
                    _connector="OR",
                ),
                name="animal_age_one_way",
                violation_error_message="Give a date of birth or an estimated age, not both.",
            ),
        ),
        migrations.AddConstraint(
            model_name="animal",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("estimated_age_given_on__isnull", True),
                        ("estimated_age_unit", ""),
                        ("estimated_age_value__isnull", True),
                    ),
                    models.Q(
                        ("estimated_age_given_on__isnull", False),
                        ("estimated_age_unit__in", ["days", "weeks", "months", "years"]),
                        ("estimated_age_value__gte", 0),
                        ("estimated_age_value__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="animal_estimated_age_complete",
                violation_error_message="An estimated age needs its number, its unit and the day it was given.",
            ),
        ),
        migrations.AddConstraint(
            model_name="animal",
            constraint=models.CheckConstraint(
                condition=models.Q(("breed__isnull", True), ("breed_text", ""), _connector="OR"),
                name="animal_breed_one_way",
                violation_error_message="Choose a breed from the list or write one, not both.",
            ),
        ),
        migrations.AddConstraint(
            model_name="animalidentifier",
            constraint=models.UniqueConstraint(
                models.F("animal"),
                models.F("scheme"),
                animals.models.IdentifierKey(models.F("value")),
                condition=models.Q(("is_active", True)),
                name="animal_identifier_active",
                violation_error_message="This animal already has this identifier.",
            ),
        ),
        migrations.AddConstraint(
            model_name="animalidentifier",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "scheme__in",
                        [
                            "ain",
                            "microchip",
                            "nues_tag",
                            "ear_tag",
                            "tattoo",
                            "brand",
                            "registration",
                            "client_own",
                            "other",
                        ],
                    )
                ),
                name="animal_identifier_scheme",
                violation_error_message="Choose a scheme from the list.",
            ),
        ),
        migrations.AddConstraint(
            model_name="animalidentifier",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("value__regex", "[A-Za-z0-9]"), ("value__regex", "^\\S(.*\\S)?$")
                ),
                name="animal_identifier_value",
                violation_error_message="Write the identifier, without spaces before or after it.",
            ),
        ),
        migrations.AddConstraint(
            model_name="animalidentifier",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("scheme", "ain"), _negated=True),
                    ("value__regex", "^ *([0-9] *){15}$"),
                    _connector="OR",
                ),
                name="animal_identifier_ain_format",
                violation_error_message="An official animal identification number is 15 digits, for example 840 003 456 789 012.",
            ),
        ),
        migrations.AddConstraint(
            model_name="animalidentifier",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("scheme", "microchip"), _negated=True),
                    ("value__regex", "^ *([0-9] *){9,15}$"),
                    _connector="OR",
                ),
                name="animal_identifier_microchip_format",
                violation_error_message="A microchip number is 9 to 15 digits.",
            ),
        ),
        migrations.RunSQL(migrations.RunSQL.noop, KEEP_RECORDED_ANIMALS),
    ]
