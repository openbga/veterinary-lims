"""PostgreSQL enforces the same required-text rules in every database locale."""

import pytest
from django.db import IntegrityError, transaction
from django.db.migrations.loader import MigrationLoader
from django.db.models import Q

from core.blank_text import NOT_BLANK_PATTERN, WHITESPACE
from external_ids.models import ExternalIdentifier, ExternalSystem

from .helpers import insert_identifier, run


@pytest.mark.parametrize(
    ("model", "name", "condition"),
    [
        (ExternalSystem, "externalsystem_name_given", Q(name__regex=NOT_BLANK_PATTERN)),
        (ExternalSystem, "externalsystem_scheme_given", Q(scheme__regex=NOT_BLANK_PATTERN)),
        (
            ExternalIdentifier,
            "externalidentifier_value_given",
            Q(value__regex=NOT_BLANK_PATTERN) & Q(key__regex=NOT_BLANK_PATTERN),
        ),
        (
            ExternalIdentifier,
            "externalidentifier_end_complete",
            Q(ended_at__isnull=True, ended_by__isnull=True, end_reason="")
            | Q(
                ended_at__isnull=False, ended_by__isnull=False, end_reason__regex=NOT_BLANK_PATTERN
            ),
        ),
    ],
)
def test_model_and_migration_use_the_shared_pattern_for_required_text(model, name, condition):
    state = MigrationLoader(None).project_state(("external_ids", "0001_external_identifiers"))
    migrated = state.models["external_ids", model._meta.model_name]
    for constraints in (model._meta.constraints, migrated.options["constraints"]):
        assert next(rule for rule in constraints if rule.name == name).condition == condition


@pytest.fixture(
    params=["", " ", "\u00a0", "\u2003", "\u3000\t", WHITESPACE],
    ids=["empty", "space", "no-break-space", "em-space", "mixed", "all-whitespace"],
)
def blank(request):
    return request.param


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["name", "scheme"])
def test_database_refuses_blank_system_text(visits, field, blank):
    with pytest.raises(IntegrityError, match=f"externalsystem_{field}_given"), transaction.atomic():
        run(
            f"UPDATE external_ids_externalsystem SET {field} = %s WHERE id = %s", [blank, visits.pk]
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("field", "constraint"),
    [
        ("value", "externalidentifier_value_given"),
        ("key", "externalidentifier_value_given"),
        ("end_reason", "externalidentifier_end_complete"),
    ],
)
def test_database_refuses_blank_identifier_text(visits, cs, rex, field, constraint, blank):
    values = {"value": "Example-1", "key": "example-1", "end_reason": "Corrected", field: blank}
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        insert_identifier(visits, cs, animal=rex, ended=True, **values)


@pytest.mark.django_db
def test_database_accepts_nonblank_text_among_spaces(visits, cs, rex):
    text = "\u00a0X\u2003"
    run(
        "UPDATE external_ids_externalsystem SET name = %s, scheme = %s WHERE id = %s",
        [text, text, visits.pk],
    )
    row = insert_identifier(
        visits, cs, animal=rex, value=text, key=text, ended=True, end_reason=text
    )
    identifier = ExternalIdentifier.objects.select_related("system").get(pk=row)
    assert (
        identifier.system.name,
        identifier.system.scheme,
        identifier.value,
        identifier.key,
        identifier.end_reason,
    ) == (text,) * 5
