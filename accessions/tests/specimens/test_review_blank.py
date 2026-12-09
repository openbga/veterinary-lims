"""Independent review (2026-12-08, specimens): where the change decides that text is blank, and
whether that can disagree with the database. The services (`_text`, `_reason`) and the forms
(`CharField(strip=True)`) strip with Python's str.strip(); the database's check constraints use
`\\S`, whose class follows the server's locale (known, being replaced in core). A disagreement in
which the services accept text the database calls blank would be a finding; the reverse is the
known issue. Run on any server: the first test reads that server's own `\\s`.
Synthetic data only."""

import pytest
from django.core.exceptions import ValidationError
from django.db import connection

from accessions.specimen_models import RejectionReason, Specimen
from accessions.specimens import create_rejection_reason, decide_specimen, update_rejection_reason


def database_spaces():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT cp FROM generate_series(1, 1114111) AS cp "
            "WHERE (cp < 55296 OR cp > 57343) AND chr(cp) ~ '^\\s$'"
        )
        return {chr(row[0]) for row in cursor.fetchall()}


@pytest.mark.django_db
def test_the_services_call_blank_everything_the_database_calls_blank():
    """Every character this server's `\\s` matches is removed by str.strip(), so no text the
    services accept as given is refused by a `\\S` constraint as blank."""
    missed = sorted(f"U+{ord(ch):04X}" for ch in database_spaces() if ch.strip())
    assert not missed, f"the database calls these blank, the services do not: {missed}"


# Python blanks that a `\S` constraint may accept, depending on the server's locale: the
# information separators and NEXT LINE on the local server (PostgreSQL 17, C.UTF-8, macOS), NBSP
# on CI's postgres:17 (coordinator), the other no-break spaces where the locale is glibc's.
UNICODE_BLANKS = ["\x1c", "\x1f", "\x85", "\xa0", "\u2007", "\u202f", "\u3000 \xa0"]


@pytest.mark.django_db
@pytest.mark.parametrize("blank", UNICODE_BLANKS)
def test_the_services_refuse_text_that_is_only_unicode_blanks(cs, sup, add, leaked, blank):
    pending = add()
    for fields, field in (
        ({"decision": "deviation", "deviation": blank, "report_statement": "s"}, "deviation"),
        (
            {"decision": "deviation", "deviation": "d", "report_statement": blank},
            "report_statement",
        ),
        (
            {
                "decision": "rejected",
                "rejection_reason": leaked.pk,
                "reason_shown": leaked.label,
                "rejection_note": blank,
            },
            "rejection_note",
        ),
    ):
        with pytest.raises(ValidationError) as refused:
            decide_specimen(actor=cs, specimen_id=pending.pk, expected_revision=1, **fields)
        assert field in refused.value.message_dict, (repr(blank), field)
    with pytest.raises(ValidationError):
        create_rejection_reason(actor=sup, code="BLANK", label=blank)
    with pytest.raises(ValidationError):
        update_rejection_reason(
            actor=sup, reason_id=leaked.pk, expected_revision=1, reason="r", label=blank
        )
    with pytest.raises(ValidationError):
        update_rejection_reason(
            actor=sup, reason_id=leaked.pk, expected_revision=1, reason=blank, label="Other"
        )
    assert Specimen.objects.get().decision == "pending"
    assert list(RejectionReason.objects.values_list("label", flat=True)) == [leaked.label]
