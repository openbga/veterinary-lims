"""The issuer and subject use the same blank-text rule in the model and in PostgreSQL."""

import pytest
from django.db import IntegrityError, transaction
from django.db.migrations.loader import MigrationLoader
from django.db.models import Q

from accounts.models import SingleSignOnLink
from core.blank_text import NOT_BLANK_PATTERN, WHITESPACE

RULE = "single_sign_on_identity_given"


def test_identity_constraint_matches_the_shared_pattern_in_model_and_migration():
    expected = Q(issuer__regex=NOT_BLANK_PATTERN) & Q(subject__regex=NOT_BLANK_PATTERN)
    state = MigrationLoader(None).project_state(("accounts", "0004_single_sign_on"))
    migrated = state.models["accounts", "singlesignonlink"]
    for constraints in (SingleSignOnLink._meta.constraints, migrated.options["constraints"]):
        assert next(c.condition for c in constraints if c.name == RULE) == expected


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["issuer", "subject"])
@pytest.mark.parametrize(
    "blank",
    ["", " ", "\t\r", "\u00a0", "\u2003", WHITESPACE],
    ids=["empty", "space", "tab-and-return", "no-break-space", "em-space", "every-space"],
)
def test_database_refuses_blank_identity_fields(staff, field, blank):
    fields = {"issuer": "https://identity.example.invalid", "subject": " S 1 ", field: blank}
    with pytest.raises(IntegrityError, match=RULE), transaction.atomic():
        SingleSignOnLink.objects.bulk_create([SingleSignOnLink(user=staff, **fields)])
    assert not SingleSignOnLink.objects.filter(user=staff).exists()


@pytest.mark.django_db
def test_database_accepts_identity_fields_with_a_nonblank_character(staff):
    issuer, subject = "\u2003X\u00a0", " S 1 "
    SingleSignOnLink.objects.bulk_create(
        [SingleSignOnLink(user=staff, issuer=issuer, subject=subject)]
    )
    link = SingleSignOnLink.objects.get(user=staff)
    assert (link.issuer, link.subject) == (issuer, subject)
