"""The handover rule as the history is read: a correction may leave the following transfer naming
the old recipient only when the entry signed next corrects that transfer to the same name."""

from datetime import UTC, datetime

import pytest
from django.core.exceptions import ValidationError

from accessions.models import Accession
from accessions.specimen_models import Specimen
from core import signoffs
from core.models import SignOff
from custody.chain import STALE, Chain, Unverified, facts
from custody.models import CustodyEvent

ACCESSION = Accession(pk=2, number="26-000002")
SIGNER = {"id": 7, "name": "Sam Example", "username": "sam", "roles": "Client services"}


def entry(number, transfer, handed_by, handed_to, *, corrects=None, hour=10):
    return CustodyEvent(
        pk=100 + number,
        case_id=ACCESSION.pk,
        specimen_id=1,
        number=number,
        transfer=transfer,
        corrects_id=corrects.pk if corrects else None,
        handed_by=handed_by,
        handed_to=handed_to,
        occurred_at=datetime(2026, 12, 1, hour, tzinfo=UTC),
        seal="EX-16",
        reason="Misspelled the recipient" if corrects else "",
        recorded_by_id=SIGNER["id"],
    )


def chain():
    return Chain(Specimen(pk=1, accession_id=ACCESSION.pk, code="26-000002-1"))


def sign(history, event):
    """Sign `event` as the next entry of `history` in memory, as signoffs.sign would."""
    signed_at = datetime(2026, 12, 2, tzinfo=UTC)
    content = signoffs._content(
        record_type="custody.custodyevent",
        record_id=event.pk,
        facts=facts(ACCESSION, history.specimen, event, history.checksum),
        meaning="approved",
        signer=SIGNER,
        signed_at=signed_at,
    )
    event.signature = SignOff(
        record_type="custody.custodyevent",
        record_id=event.pk,
        meaning="approved",
        signed_by_id=SIGNER["id"],
        signer_name=SIGNER["name"],
        signer_username=SIGNER["username"],
        signer_roles=SIGNER["roles"],
        signed_at=signed_at,
        content=content,
        checksum=signoffs.checksum_of(content),
    )
    history.verify(ACCESSION, event)
    return event


def misspelled():
    """Transfer 1 names "Lee Exmple" as its recipient, and transfer 2 as the person handing over."""
    history = chain()
    first = sign(history, entry(1, 1, "Sky Example", "Lee Exmple"))
    second = sign(history, entry(2, 2, "Lee Exmple", "Jo Example", hour=12))
    return history, first, second


def test_a_handover_correction_verifies_and_names_its_other_entry():
    history, first, second = misspelled()
    third = sign(history, entry(3, 1, "Sky Example", "Lee Example", corrects=first))
    assert history.pending is third
    fourth = sign(history, entry(4, 2, "Lee Example", "Jo Example", corrects=second, hour=12))
    history.close()
    assert history.pending is None and history.holder == "Jo Example"
    assert history.transfers == {1: third, 2: fourth}
    assert history.corrected == {first.pk: 3, second.pk: 4}
    assert (third.paired_with, fourth.paired_with) == (4, 3)
    assert first.paired_with is None and second.paired_with is None


@pytest.mark.parametrize("following", ["nothing", "new transfer", "same transfer again"])
def test_a_lone_correction_that_breaks_the_chain_does_not_verify(following):
    history, first, second = misspelled()
    third = sign(history, entry(3, 1, "Sky Example", "Lee Example", corrects=first))
    if following == "nothing":
        # The history ends with half a handover correction.
        with pytest.raises(Unverified):
            history.close()
        return
    if following == "new transfer":
        after = entry(4, 3, "Jo Example", "Sam Example", hour=14)
    else:
        after = entry(4, 1, "Sky Example", "Lee Example", corrects=third)
        after.seal = "EX-17"
    with pytest.raises(Unverified):
        sign(history, after)


def test_signing_leaves_a_handover_open_only_as_the_first_of_a_pair():
    history, first, second = misspelled()
    renamed = entry(3, 1, "Sky Example", "Lee Example", corrects=first)
    with pytest.raises(ValidationError) as refused:
        history.check_next(renamed)
    assert "handed_to" in refused.value.message_dict
    assert history.check_next(renamed, pair=True) is True
    # The giver of the following transfer alone cannot change: the preceding transfer disagrees.
    giver = entry(3, 2, "Lee Example", "Jo Example", corrects=second, hour=12)
    for pair in (False, True):
        with pytest.raises(ValidationError) as refused:
            history.check_next(giver, pair=pair)
        assert "handed_by" in refused.value.message_dict
    # A correction that keeps the chain agreeing leaves nothing open.
    sealed = entry(3, 1, "Sky Example", "Lee Exmple", corrects=first)
    sealed.seal = "EX-17"
    assert history.check_next(sealed, pair=True) is False
    # Once a pair is open, only the correction of the following transfer may come next.
    sign(history, renamed)
    with pytest.raises(ValidationError, match=STALE):
        history.check_next(entry(4, 3, "Jo Example", "Sam Example", hour=14))
