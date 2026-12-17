"""Synthetic external references used across service, report and concurrency checks."""

import pytest

from accessions.models import Accession
from accessions.pool_selectors import member_choices
from accessions.pools import correct_pool, record_pool
from accessions.specimens import add_specimen
from animals.models import Animal
from catalog.lab_tests import update_test


def receipt(kind):
    return {
        "specimen_type": kind.pk,
        "type_shown": kind.name,
        "coolant_state": "none",
        "containers": 1,
        "decision": "accepted",
    }


def source_records(actor, accession, kind):
    return [
        add_specimen(actor=actor, accession_id=accession.pk, subject=subject, **receipt(kind))
        for subject in accession.subjects.order_by("sequence")
    ]


@pytest.fixture
def sources(cs, receive, rex, rex2, serum, clinic, dog):
    third = Animal.objects.create(number="AN-000904", client=clinic, species=dog, sex="unknown")
    return source_records(cs, receive(animals=[rex, rex2, third]), serum)


def choice(actor, accession, target=None):
    return member_choices(
        actor=actor, accession=Accession.objects.get(pk=accession.pk), pool_specimen=target
    )


def store(actor, members, reference="EXT-A", **kwargs):
    first = members[0]
    values = {
        "actor": actor,
        "accession_id": first.accession_id,
        "reference": reference,
        "members": [s.pk for s in members],
        "pool_shown": choice(actor, first.accession).claim,
        **receipt(first.specimen_type),
    }
    return record_pool(**(values | kwargs))


def amend(actor, target, members, **kwargs):
    target.refresh_from_db()
    values = {
        "actor": actor,
        "accession_id": target.accession_id,
        "specimen_id": target.pk,
        "members": [s.pk for s in members],
        "reason": "Corrected the supplied list",
        "pool_shown": choice(actor, target.accession, target).claim,
    }
    return correct_pool(**(values | kwargs))


def set_limit(actor, test, members):
    test.refresh_from_db()
    return update_test(
        actor=actor,
        test_id=test.pk,
        expected_revision=test.revision,
        reason="Record the supplied limit",
        pool_member_limit=len(members),
    )
