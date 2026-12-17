"""New orders after a complete report wait for a final, separate from any amendment."""

import json
from functools import partial

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings
from django.urls import reverse
from django.utils import timezone

from accessions.add_ons import AMENDMENT_OPEN, STALE
from accessions.models import Accession, Status
from accessions.order_models import AddOnRequest, OrderedTest
from accessions.tests.order_fixtures import cancel, place
from accessions.tests.test_add_ons import PERSON, record, request_for
from accessions.tests.test_order_concurrency import race
from accessions.tests.test_order_database import insert
from core.models import AuditEvent
from reports import amendments
from reports.add_ons import FINAL_REQUIRED
from reports.models import Amendment, Kind, ReportedOrder, ReportVersion
from reports.tests.conftest import claim_now, finish, pdf_text, release
from reports.tests.delivery_migrations import assert_no_deliveries, before_recipients
from reports.tests.test_amendments import REASON, amend
from reports.tests.test_database import next_row, refused, row_of
from reports.tests.test_upgrade import rows

pytestmark = pytest.mark.django_db


@pytest.fixture
def original(accession, reviewed_order, releaser):
    return release(releaser, accession).version


@pytest.fixture
def extra(make_test, clinpath, serum):
    return make_test("EXTRA", "Synthetic additional observation", clinpath, [], [serum])


@pytest.mark.parametrize("amended", [False, True])
def test_after_a_complete_release_add_ons_need_a_final_successor_and_private_provenance(
    client, accession, original, releaser, sup, tech, cs, specimen, titre, extra, amended
):
    previous = original
    if amended:
        amend(sup, accession, details={"client_reference": "Updated reference"})
        previous = release(releaser, accession).version
        assert previous.amendment_id and previous.is_final
    frozen = row_of(previous)
    old_claim = amendments.proposal(accession.pk).claim
    one, two = record(cs, specimen, titre, extra, channel="portal_message")
    accession.refresh_from_db()
    assert accession.status == Status.PRELIMINARY and amendments.proposal(accession.pk) is None
    with pytest.raises(ValidationError, match="latest released report"):
        amend(sup, accession, shown=old_claim, details={"client_reference": "Later correction"})
    with pytest.raises(IntegrityError, match="new add-ons"), transaction.atomic():
        Amendment.objects.create(
            base=previous, opened_by=sup, reason=REASON, details={}, target_count=1
        )
    finish(one, tech, releaser)
    note = FINAL_REQUIRED.format(code=previous.code)
    with pytest.raises(ValidationError) as err:
        release(releaser, accession)
    assert note in err.value.messages
    assert ReportVersion.objects.count() == previous.number
    refused(
        next_row(previous, kind="preliminary", orders_count=previous.orders_count + 2),
        match="final replacement",
    )
    client.force_login(releaser)
    url = reverse("reports:release", args=[accession.pk])
    assert note in client.get(url).context["refusals"]
    cancel(cs, two)
    accession.refresh_from_db()
    assert accession.status == Status.PRELIMINARY
    assert PERSON not in client.get(url).content.decode()
    replacement = release(releaser, accession).version
    accession.refresh_from_db()
    assert replacement.kind == Kind.FINAL and accession.status == Status.FINAL
    assert not replacement.amendment_id and "amendment" not in json.loads(replacement.content)
    assert json.loads(replacement.release)["replaces"][-1] == previous.code
    assert row_of(previous) == frozen
    text = " ".join(pdf_text(replacement.pdf))
    assert previous.code in text
    for private in (PERSON, REASON, "portal_message"):
        assert private not in replacement.content + replacement.release + text
    assert amendments.proposal(accession.pk).base == replacement


@pytest.mark.parametrize("amended", [False, True])
def test_all_cancelled_restores_the_exact_previous_status(
    original, accession, releaser, sup, cs, specimen, titre, extra, amended
):
    previous = original
    if amended:
        amend(sup, accession, details={"client_reference": "Corrected first"})
        previous = release(releaser, accession).version
    first, second = record(cs, specimen, titre, extra)
    cancel(cs, first)
    accession.refresh_from_db()
    assert accession.status == Status.PRELIMINARY
    cancel(cs, second)
    accession.refresh_from_db()
    assert accession.status == (Status.AMENDED if amended else Status.FINAL)
    with pytest.raises(ValidationError, match="Nothing new"):
        release(releaser, accession)
    assert amendments.proposal(accession.pk).base == previous
    assert AddOnRequest.objects.count() == 2


def test_before_final_add_ons_keep_ordinary_preliminary_release_rules(
    reviewed_order, accession, releaser, tech, cs, specimen, titre, extra
):
    (ordinary,) = place(cs, specimen, extra)
    first = release(releaser, accession).version
    assert first.kind == Kind.PRELIMINARY
    (added,) = record(cs, specimen, titre)
    finish(added, tech, releaser)
    second = release(releaser, accession).version
    assert second.kind == Kind.PRELIMINARY
    assert second.reported_orders.get(order=ordinary).state == "pending"


@pytest.mark.parametrize("withdraw", [False, True])
def test_a_pending_add_on_waits_for_publication_or_cancellation_before_amendment(
    reviewed_order, accession, releaser, tech, sup, cs, specimen, titre, extra, withdraw
):
    (ordinary,) = place(cs, specimen, extra)
    (added,) = record(cs, specimen, titre)
    first = release(releaser, accession).version
    assert first.kind == Kind.PRELIMINARY
    assert first.reported_orders.get(order=added).state == "pending"

    def still_outstanding():
        assert amendments.proposal(accession.pk) is None
        with pytest.raises(ValidationError, match="latest released report"):
            amend(sup, accession, shown="stale", details={"client_reference": "Revised"})
        with pytest.raises(IntegrityError, match="new add-ons"), transaction.atomic():
            Amendment.objects.create(
                base=first, opened_by=sup, reason=REASON, details={}, target_count=1
            )
        assert not Amendment.objects.exists()

    still_outstanding()
    if withdraw:
        cancel(cs, added)
        base = first
    else:
        finish(added, tech, releaser)
        still_outstanding()
        base = release(releaser, accession).version
        assert base.kind == Kind.PRELIMINARY and not base.amendment_id
        assert base.reported_orders.get(order=added).state == "reviewed"
    assert base.reported_orders.get(order=ordinary).state == "pending"
    assert amendments.proposal(accession.pk).base == base
    instruction = amend(sup, accession, details={"client_reference": "Revised"})
    assert instruction.base == base


def test_open_detail_amendment_disables_add_on_only_and_stale_order_form_fails(
    original, accession, sup, client, cs, specimen, titre, extra
):
    old = request_for(specimen)
    amend(sup, accession, details={"client_reference": "Corrected"})
    client.force_login(cs)
    for name in ("order-add", "order-panel"):
        page = client.get(reverse(f"accessions:{name}", args=[specimen.pk]))
        assert AMENDMENT_OPEN in page.content.decode()
        radios = list(page.context["form"]["requested_by"])
        assert all("disabled" not in str(choice) for choice in radios[:2])
        assert 'value="add_on"' in str(radios[2]) and "disabled" in str(radios[2])
    with pytest.raises(ValidationError, match=AMENDMENT_OPEN):
        place(cs, specimen, titre, requested_by="add_on", add_on=old)
    with pytest.raises(IntegrityError, match="open amendment"), transaction.atomic():
        insert(specimen, titre, cs, requested_by="add_on", ordered_at=timezone.now())
    assert place(cs, specimen, extra)[0].is_open
    assert not AddOnRequest.objects.exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("amend_first", [True, False])
def test_amendment_and_add_on_take_turns_on_the_accession(
    original, accession, sup, cs, specimen, titre, amend_first
):
    correction = partial(
        amend,
        sup,
        accession,
        shown=amendments.proposal(accession.pk).claim,
        details={"client_reference": "Corrected"},
    )
    addition = partial(
        place, cs, specimen, titre, requested_by="add_on", add_on=request_for(specimen)
    )
    _, later = race(correction, addition) if amend_first else race(addition, correction)
    assert isinstance(later, ValidationError)
    assert Amendment.objects.exists() == amend_first
    assert AddOnRequest.objects.exists() != amend_first


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("release_first", [True, False])
def test_a_release_and_an_add_on_recheck_their_claims_after_waiting(
    accession, reviewed_order, releaser, cs, specimen, titre, release_first
):
    publication = partial(release, releaser, accession, shown=claim_now(accession))
    addition = partial(
        place, cs, specimen, titre, requested_by="add_on", add_on=request_for(specimen)
    )
    _, later = race(publication, addition) if release_first else race(addition, publication)
    assert isinstance(later, ValidationError)
    if release_first:
        assert STALE in later.messages
    assert ReportVersion.objects.exists() == release_first
    assert AddOnRequest.objects.exists() != release_first


@pytest.mark.django_db(transaction=True)
def test_upgrade_keeps_complete_history_and_reverse_refuses_to_drop_a_request(request):
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    # The predecessor keeps the necropsy case migrations, which add a column the release below
    # writes; they do not depend on the add-on migrations.
    prior = [("accessions", "0052_amended_reports"), ("reports", "0009_necropsy_cases")]
    try:
        MigrationExecutor(connection).migrate(prior)
        assert "accessions_addonrequest" not in connection.introspection.table_names()
        # The predecessor's order, report and amendment columns are unchanged.
        with (
            modify_settings(INSTALLED_APPS={"remove": ["referrals", "billing", "holds"]}),
            before_recipients(),
        ):
            original = request.getfixturevalue("original")
            accession = request.getfixturevalue("accession")
            sup = request.getfixturevalue("sup")
            amend(sup, accession, details={"client_reference": "Earlier correction"})
            previous = release(request.getfixturevalue("releaser"), accession).version
        earlier = (Accession, OrderedTest, ReportVersion, ReportedOrder, Amendment, AuditEvent)
        frozen = rows(*earlier)
        MigrationExecutor(connection).migrate(latest)
        assert rows(*earlier) == frozen and not AddOnRequest.objects.exists()
        assert_no_deliveries()
        (order,) = record(
            sup, request.getfixturevalue("specimen"), request.getfixturevalue("titre")
        )
        with pytest.raises(IntegrityError, match="manage.py migrate"):
            MigrationExecutor(connection).migrate(prior)
        assert AddOnRequest.objects.get().order == order
        assert rows(ReportVersion)["reports.ReportVersion"] == frozen["reports.ReportVersion"]
        assert json.loads(previous.release)["replaces"] == [original.code]
    finally:
        MigrationExecutor(connection).migrate(latest)
