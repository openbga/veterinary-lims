import pytest
from django.core.exceptions import ValidationError

from external_ids.selectors import identifier_carriers, record_identifiers
from external_ids.services import correct_identifier, end_identifier


def test_add_correct_end_and_reuse(add, accession, specimen, rex, visits, referral, cs):
    first = add(accession, visits, " V-1023 ")
    assert first.value == "V-1023" and first.key == "v-1023"
    add(specimen, referral, "R 77")
    add(rex, visits, "V-1023")  # another kind: allowed
    with pytest.raises(ValidationError):
        add(accession, visits, "v-1023")
    fixed = correct_identifier(
        actor=cs, identifier_id=first.pk, expected_revision=1, value="V-1024", reason="Typo"
    )
    assert fixed.revision == 2
    assert [i.value for i in record_identifiers(accession)] == ["V-1024"]
    end_identifier(actor=cs, identifier_id=first.pk, expected_revision=2, reason="Wrong record")
    assert not identifier_carriers(visits, "v-1024").exists()
    assert record_identifiers(accession, include_ended=True).count() == 1
