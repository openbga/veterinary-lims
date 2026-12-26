"""Authorization on the direct addresses of every page that records of a DERIVED demonstration
specimen reach: the specimen, derive and correct-derived pages and the accession page (accessions),
the accession's labels page (labels), the section worklist and an order's pages (results), the
turnaround worklist, and the identifier pages of an identifier on the derived specimen and Find
(external_ids).

The expected table below is written out here, from the permission modules and their existing
access tests, and is not computed from them:

    page                                tech    client services  no role  portal own/other
    specimen-detail                     yes     yes              refuse   refuse
    derived-add (child as parent)       yes     yes              refuse   refuse
    derived-correct (the child)         refuse  yes              refuse   refuse
    accession detail                    yes     yes              refuse   refuse
    labels:accession                    yes     yes              refuse   refuse
    results:worklist, results:order     yes     yes              refuse   refuse
    results:enter / comment / complete  yes     refuse           refuse   refuse
    turnaround worklist                 yes     yes              refuse   refuse
    external_ids add / correct / end    refuse  yes              refuse   refuse
    external_ids detail and Find        yes     yes              refuse   refuse

Sources: accessions/specimen_permissions.py (RECORD_ROLES = client services, technologist,
supervisor: derive; CORRECT_ROLES = RECEIVE_ROLES = client services, supervisor: correct derived),
labels/permissions.py (PRINT_ROLES = RECORD_ROLES), results/permissions.py (ENTRY_ROLES =
technologist, pathologist, supervisor; every staff role reads), turnaround/permissions.py
(require_reader = any staff role), external_ids/permissions.py (CHANGE_ROLES for a specimen =
RECEIVE_ROLES; every staff role reads) and accounts/roles.py (a portal account and an account with
no role hold no role). A refused page answers 403; a refused POST changes nothing.
"""

import pytest
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.order_models import OrderedTest
from accessions.specimen_models import DerivedKind, Specimen
from accessions.tests.conftest import *  # noqa: F403  the accessions fixtures
from accessions.tests.language_fixtures import shown as words_of
from accessions.tests.order_fixtures import *  # noqa: F403  their order fixtures
from accessions.tests.order_fixtures import place
from authorizations.tests.helpers import authorize
from core.models import AuditEvent
from external_ids.models import ExternalIdentifier, ExternalSystem
from external_ids.services import add_identifier
from labels.models import LabelPrint
from results.models import Result
from results.tests.conftest import enter
from turnaround.models import WorkingWeek

pytestmark = pytest.mark.django_db

TECH, CS, NOROLE, OWN, OTHER = "technologist", "client_services", "norole", "p-own", "p-other"
ACCOUNTS = (TECH, CS, NOROLE, OWN, OTHER)

# page -> the accounts that may open it (everyone else is refused with 403).
EXPECTED = {
    "specimen-detail": {TECH, CS},
    "derived-add": {TECH, CS},
    "derived-correct": {CS},
    "accession-detail": {TECH, CS},
    "labels": {TECH, CS},
    "results-worklist": {TECH, CS},
    "results-order": {TECH, CS},
    "results-enter": {TECH},
    "results-comment": {TECH},
    "results-complete": {TECH},
    "turnaround-worklist": {TECH, CS},
    "external-add": {CS},
    "external-detail": {TECH, CS},
    "external-correct": {CS},
    "external-end": {CS},
    "external-find": {TECH, CS},
}
# The pages with a form that is posted.
POSTED = (
    "derived-add",
    "derived-correct",
    "labels",
    "results-enter",
    "results-comment",
    "results-complete",
    "external-add",
    "external-correct",
    "external-end",
)
# Pages that show the derived specimen's identifier as text.
SHOWS_CODE = tuple(EXPECTED)


@pytest.fixture
def world(cs, tech, sup, add, serum, accession, clinpath, chem, clinic, other, make_user):
    """A demonstration received specimen, a derived child of it, an order of the test on the
    child with a result, an identifier on the child, and the five accounts."""
    WorkingWeek.objects.create(mask=127)
    received = add(decision="accepted", is_demonstration=True)
    child = add_derived_specimen(
        actor=cs,
        parent_id=received.pk,
        expected_revision=received.revision,
        kind=DerivedKind.ALIQUOT,
        made_on=laboratory_today(),
        specimen_type=serum,
        type_shown=serum.name,
    )
    assert child.parent_id == received.pk
    assert child.is_demonstration and child.display_code == f"{child.code} (demonstration)"
    (order,) = place(tech, child, chem)
    authorize(sup, tech, clinpath)
    enter(tech, order, {"NA": "140"})
    system = ExternalSystem.objects.create(
        code="RVC-VISIT", name="Riverside Veterinary Clinic", scheme="Visit number"
    )
    identifier = add_identifier(
        actor=cs,
        kind="specimen",
        record_id=child.pk,
        system=system.pk,
        value="VISIT-4471",
        system_shown=str(system),
    )
    accounts = {
        TECH: make_user("t", "technologist"),
        CS: make_user("c", "client_services"),
        NOROLE: make_user("norole", is_staff=True),
        OWN: make_user("p-own", client=clinic),
        OTHER: make_user("p-other", client=other),
    }
    authorize(sup, accounts[TECH], clinpath)
    return {
        "child": child,
        "accession": accession,
        "order": order,
        "section": clinpath,
        "identifier": identifier,
        "system": system,
        "accounts": accounts,
    }


def _addresses(world):
    child, accession, order = world["child"], world["accession"], world["order"]
    identifier = world["identifier"]
    return {
        "specimen-detail": reverse("accessions:specimen-detail", args=[child.pk]),
        "derived-add": reverse("accessions:derived-add", args=[child.pk]),
        "derived-correct": reverse("accessions:derived-correct", args=[child.pk]),
        "accession-detail": reverse("accessions:detail", args=[accession.pk]),
        "labels": reverse("labels:accession", args=[accession.pk]),
        "results-worklist": reverse("results:worklist", args=[world["section"].pk]),
        "results-order": reverse("results:order", args=[order.pk]),
        "results-enter": reverse("results:enter", args=[order.pk]),
        "results-comment": reverse("results:comment", args=[order.pk]),
        "results-complete": reverse("results:complete", args=[order.pk]),
        "turnaround-worklist": reverse("turnaround:worklist"),
        "external-add": reverse("external_ids:add", args=["specimen", child.pk]),
        "external-detail": reverse("external_ids:detail", args=[identifier.pk]),
        "external-correct": reverse("external_ids:correct", args=[identifier.pk]),
        "external-end": reverse("external_ids:end", args=[identifier.pk]),
        "external-find": reverse("external_ids:find") + "?q=VISIT-4471",
    }


def _posted(name, world):
    """What the page's form would post, plausibly, so that only the refusal can stop it."""
    child, order, identifier = world["child"], world["order"], world["identifier"]
    current = OrderedTest.objects.get(pk=order.pk).revision
    return {
        "derived-add": {
            "expected_revision": child.revision,
            "kind": DerivedKind.ALIQUOT,
            "made_on": laboratory_today().isoformat(),
        },
        "derived-correct": {
            "expected_revision": child.revision,
            "kind": DerivedKind.SLIDE,
            "made_on": laboratory_today().isoformat(),
            "reason": "Wrong kind",
        },
        "labels": {"specimens": [child.pk], "copies": 1, "shown": "x"},
        "results-enter": {"expected_revision": current, "NA": "150"},
        "results-comment": {"expected_revision": 0, "text": "A comment", "reason": ""},
        "results-complete": {"expected_revision": current},
        "external-add": {"system": world["system"].pk, "value": "VISIT-9", "shown": "x"},
        "external-correct": {
            "expected_revision": identifier.revision,
            "value": "VISIT-5",
            "reason": "Typing mistake",
        },
        "external-end": {"expected_revision": identifier.revision, "reason": "No longer used"},
    }[name]


def _counts():
    return {
        "audit events": AuditEvent.objects.count(),
        "label prints": LabelPrint.objects.count(),
        "results": Result.objects.count(),
        "identifiers": ExternalIdentifier.objects.count(),
        "specimens": Specimen.objects.count(),
        "identifier state": list(
            ExternalIdentifier.objects.order_by("pk").values_list("pk", "value", "revision")
        ),
        "specimen state": list(Specimen.objects.order_by("pk").values_list("pk", "revision")),
        "order state": list(OrderedTest.objects.order_by("pk").values_list("pk", "revision")),
    }


@pytest.mark.parametrize("name", list(EXPECTED))
def test_a_page_opens_only_for_the_accounts_the_table_allows(client, world, name):
    client.raise_request_exception = False  # a 500 is a finding, not an exception of the test
    url = _addresses(world)[name]
    child = world["child"]
    problems = {}
    for account in ACCOUNTS:
        client.force_login(world["accounts"][account])
        got = client.get(url)
        if account in EXPECTED[name]:
            if got.status_code != 200:
                problems[(account, "GET")] = f"expected 200, got {got.status_code}"
            elif name in SHOWS_CODE and child.display_code not in words_of(got.content.decode()):
                problems[(account, "GET")] = "200 without the identifier's demonstration label"
        elif got.status_code != 403:
            problems[(account, "GET")] = f"expected 403, got {got.status_code}"
        client.logout()
    assert not problems, (name, problems)


@pytest.mark.parametrize("name", POSTED)
def test_a_refused_post_is_refused_and_changes_nothing(client, world, name):
    client.raise_request_exception = False
    url = _addresses(world)[name]
    problems = {}
    for account in ACCOUNTS:
        if account in EXPECTED[name]:
            continue
        client.force_login(world["accounts"][account])
        before = _counts()
        got = client.post(url, _posted(name, world))
        if got.status_code != 403:
            problems[(account, "POST")] = f"expected 403, got {got.status_code}"
        after = _counts()
        changed = {key: (before[key], after[key]) for key in before if before[key] != after[key]}
        if changed:
            problems[(account, "changed")] = changed
        client.logout()
    assert not problems, (name, problems)


def test_the_refused_accounts_are_not_signed_in_as_a_role(client, world):
    """The table rests on these accounts: the portal accounts and the staff account without a role
    hold nothing, and the demonstration child is the derived one the table is about."""
    child = world["child"]
    assert child.parent_id is not None and child.is_demonstration
    for account in (NOROLE, OWN, OTHER):
        assert not world["accounts"][account].groups.exists()
    assert world["accounts"][OWN].client_id == world["accession"].submitter_id
    assert world["accounts"][OTHER].client_id != world["accession"].submitter_id
