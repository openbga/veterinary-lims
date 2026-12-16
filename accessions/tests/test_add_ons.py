"""The request, signed reading and check belong to the same atomic order placement."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from accessions.add_ons import CONFIRM, ONLY_ADD_ON, STALE, AddOn, add_on_state
from accessions.days import laboratory_date, laboratory_zone
from accessions.models import Accession
from accessions.order_forms import RequestTimeField
from accessions.order_models import AddOnRequest, OrderedTest
from accessions.services import correct_accession
from accessions.specimen_models import Specimen
from catalog.panels import create_panel
from core.models import AuditEvent

from .order_fixtures import cancel, place
from .test_order_concurrency import race
from .test_order_database import insert, refused
from .test_order_panels import change_panel, order_from, rename_test, world
from .test_order_views import drawn, hidden, inputs, is_checked, order_data, order_url
from .test_verify_order_recovery import drawn_fields, sign_back_in, submit_after_inactivity

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db

PERSON = "Dr. Morgan <Example>"


@pytest.fixture
def accession(receive, rex):
    start = timezone.now() - timedelta(days=1)
    return receive(animals=[rex], received_at=start, collected_on=laboratory_date(start))


@pytest.fixture
def screen(sup, chem, titre):
    return create_panel(actor=sup, code="EX", name="Example panel", tests=[chem, titre])


def request_for(specimen, **changes):
    current = Specimen.objects.select_related("accession").get(pk=specimen.pk)
    return AddOn(
        requester=PERSON,
        channel="telephone",
        requested_at=timezone.now(),
        sufficient=True,
        shown=add_on_state(current).digest,
    )._replace(**changes)


def record(actor, specimen, *tests, **changes):
    return place(
        actor, specimen, *tests, requested_by="add_on", add_on=request_for(specimen, **changes)
    )


@pytest.mark.parametrize("channel", ["telephone", "email", "portal_message"])
def test_request_and_one_attributed_check_survive_cancellation(
    cs, tech, specimen, chem, channel, client, make_user, clinic
):
    asked = timezone.now() - timedelta(hours=2)
    (order,) = record(tech, specimen, chem, channel=channel, requested_at=asked)
    assert order.is_add_on
    assert order.ordered_by == tech and asked < order.ordered_at
    with pytest.raises(ValidationError):
        cancel(cs, order, reason="  ")
    cancelled = cancel(cs, order, reason="Withdrawn by the practice.")
    request = cancelled.add_on
    assert (request.requester, request.channel, request.requested_at) == (PERSON, channel, asked)
    assert request.sufficient and cancelled.ordered_by == tech
    events = AuditEvent.objects.filter(object_type="accessions.orderedtest")
    assert events.count() == 2
    placed = events.get(action="orderedtest.ordered")
    withdrawn = events.get(action="orderedtest.cancelled")
    assert placed.actor == tech and withdrawn.actor == cs
    assert withdrawn.before == placed.after and withdrawn.reason == cancelled.cancel_reason
    assert (
        placed.after["add_on"]
        == withdrawn.after["add_on"]
        == {
            "channel": channel,
            "requested_at": asked.isoformat(),
            "sufficient": True,
            "checked_by": tech.pk,
            "checked_at": order.ordered_at.isoformat(),
        }
    )
    assert PERSON not in str(placed.after)
    detail = reverse("accessions:order-detail", args=[order.pk])
    client.force_login(make_user("reader", "billing"))
    page = client.get(detail).content.decode()
    assert page.count(escape(PERSON)) >= 2 and PERSON not in page
    assert "Enough specimen confirmed by" in page and request.get_channel_display() in page
    assert cancelled.cancel_reason in page
    client.force_login(make_user("portal", client=clinic))
    assert client.get(detail).status_code == 403
    assert client.post(order_url(specimen)).status_code == 403


def test_a_panel_has_one_check_and_an_audit_per_test_or_nothing(cs, specimen, screen):
    args = dict(requested_by="add_on", add_on=request_for(specimen))
    before = world()
    from accessions.orders import record_event

    def fail_second(**values):
        record_event(**values)
        if AddOnRequest.objects.count() == 2:
            raise RuntimeError("Audit unavailable")

    with (
        patch("accessions.orders.record_event", side_effect=fail_second),
        pytest.raises(RuntimeError),
    ):
        order_from(cs, specimen, screen, **args)
    assert world() == before and not AddOnRequest.objects.exists()
    first, other = order_from(cs, specimen, screen, **args)
    assert first.ordered_at == other.ordered_at
    assert first.add_on.requested_at == other.add_on.requested_at
    assert first.panel_revision_id == other.panel_revision_id == screen.current_revision_id
    assert first.add_on.requester == other.add_on.requester == PERSON
    assert AuditEvent.objects.filter(action="orderedtest.ordered").count() == 2
    cancel(cs, first)
    other.refresh_from_db()
    assert other.is_open and AddOnRequest.objects.count() == 2


def test_typed_request_is_required_only_for_an_add_on(cs, specimen, chem, accession):
    good = request_for(specimen)
    before = world()
    for field, invalid in {
        "requester": ["", "\u2003", "\0", "\ud800", 1, "x" * 161],
        "channel": ["", None, "text", True],
        "requested_at": [
            None,
            "yesterday",
            datetime(2025, 1, 1),
            accession.received_at,
            accession.received_at - timedelta(seconds=1),
            timezone.now() + timedelta(hours=1),
            datetime.max.replace(tzinfo=UTC),
        ],
        "sufficient": [False, 1, "yes", None],
        "shown": [None, "forged"],
    }.items():
        for value in invalid:
            with pytest.raises(ValidationError):
                place(
                    cs,
                    specimen,
                    chem,
                    requested_by="add_on",
                    add_on=good._replace(**{field: value}),
                )
    for arguments in (
        {"requested_by": "add_on"},
        {"requested_by": "add_on", "add_on": {}},
        {"add_on": good},
    ):
        with pytest.raises(ValidationError):
            place(cs, specimen, chem, **arguments)
    assert world() == before and not AddOnRequest.objects.exists()


def test_approval_cannot_be_reused_for_a_different_specimen_or_changed_order_set(
    cs, specimen, add, chem, titre
):
    other = add(decision="accepted")
    first = request_for(specimen)
    with pytest.raises(ValidationError, match=STALE):
        place(cs, other, chem, requested_by="add_on", add_on=first)
    (earlier,) = place(cs, other, chem)
    second = request_for(specimen)
    cancel(cs, earlier)
    for stale in (first, second):
        with pytest.raises(ValidationError, match=STALE):
            place(cs, specimen, titre, requested_by="add_on", add_on=stale)
    assert not AddOnRequest.objects.exists()


def test_accepted_deviation_is_allowed_but_pending_and_rejected_are_refused(cs, add, leaked, chem):
    for target in (
        add(),
        add(decision="rejected", rejection_reason=leaked, rejection_note="Synthetic example"),
    ):
        with pytest.raises(ValidationError, match="accepted specimen"):
            record(cs, target, chem)
    accepted = add(
        decision="deviation",
        deviation="Synthetic exception",
        client_consulted=True,
        client_asked=True,
        report_statement="Recorded exception.",
    )
    assert record(cs, accepted, chem)[0].add_on.requester == PERSON


def test_corrections_cannot_put_receipt_after_a_withdrawn_request(cs, specimen, chem, accession):
    (order,) = record(cs, specimen, chem)
    cancel(cs, order)
    with pytest.raises(ValidationError, match="Receipt must precede"):
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            received_at=order.add_on.requested_at,
            reason="Check receipt",
        )
    refused(
        "UPDATE accessions_accession SET received_at = %s WHERE id = %s",
        [order.add_on.requested_at, accession.pk],
        match="Receipt must precede",
    )


def test_database_requires_complete_immutable_request_and_an_add_on_order(
    cs, specimen, chem, titre
):
    moment = timezone.now()
    before = specimen.accession.received_at
    for values in (
        None,
        {"requester": "\u2003"},
        {"channel": "other"},
        {"sufficient": False},
        {"requested_at": before},
        {"requested_at": moment + timedelta(seconds=1)},
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            insert(specimen, chem, cs, requested_by="add_on", ordered_at=moment)
            if values is not None:
                data = dict(
                    requester="Example", channel="email", requested_at=moment, sufficient=True
                )
                AddOnRequest.objects.create(order=OrderedTest.objects.get(), **{**data, **values})
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    (ordinary,) = place(cs, specimen, titre)
    with pytest.raises(IntegrityError, match="Only an add-on"), transaction.atomic():
        AddOnRequest.objects.create(
            order=ordinary,
            requester="Example",
            channel="email",
            requested_at=moment,
            sufficient=True,
        )
    (order,) = record(cs, specimen, chem)
    for sql in (
        "UPDATE accessions_addonrequest SET requester = 'Other'",
        "UPDATE accessions_addonrequest SET requested_at = now()",
        "DELETE FROM accessions_addonrequest",
        "UPDATE accessions_orderedtest SET requested_by='submitter' WHERE requested_by = 'add_on'",
        "UPDATE accessions_orderedtest SET requested_by='add_on' WHERE requested_by = 'submitter'",
    ):
        refused(sql, match="add-on")
    assert AddOnRequest.objects.get().pk == order.pk


@pytest.mark.django_db(transaction=True)
def test_two_different_requests_on_one_specimen_recheck_the_order_set(
    cs, tech, specimen, chem, titre
):
    same_page = request_for(specimen)
    _, later = race(
        lambda: place(cs, specimen, chem, requested_by="add_on", add_on=same_page),
        lambda: place(tech, specimen, titre, requested_by="add_on", add_on=same_page),
    )
    assert isinstance(later, ValidationError) and STALE in later.messages
    assert AddOnRequest.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_removing_the_ordering_role_prevents_the_attestation(tech, specimen, chem):
    request = request_for(specimen)
    _, later = race(
        lambda: tech.groups.clear(),
        lambda: place(tech, specimen, chem, requested_by="add_on", add_on=request),
    )
    assert isinstance(later, PermissionDenied)
    assert not AddOnRequest.objects.exists()


@override_settings(TIME_ZONE="America/New_York")
def test_clock_is_local_and_requires_an_actual_time():
    with timezone.override("Asia/Tokyo"):
        field = RequestTimeField(input_formats=["%Y-%m-%dT%H:%M:%S"])
        assert field.clean("2026-07-01T08:32:17") == datetime(2026, 7, 1, 12, 32, 17, tzinfo=UTC)
        for value in ("2026-07-01", "2026-07-01T08:32:17Z", "2026-03-08T02:30:00"):
            with pytest.raises(ValidationError):
                field.clean(value)


@pytest.mark.parametrize("panel", [False, True])
def test_form_uses_signed_state_and_the_authenticated_checker(
    client, tech, cs, specimen, chem, screen, panel, add, titre
):
    client.force_login(tech)
    if panel:
        url = reverse("accessions:order-panel", args=[specimen.pk])
        data = {"panel": screen.pk, "priority": "routine"}
    else:
        url = order_url(specimen)
        data = order_data(drawn(client, specimen), tests=[chem])
    page = client.get(url).content.decode()
    asked = (timezone.now() - timedelta(hours=1)).replace(microsecond=0)

    def post(html, **changes):
        signed = {key: hidden(html, key) for key in ("shown", "expected_revision")}
        return client.post(url, {**data, **signed, **changes})

    data.update(
        requested_by="add_on",
        requester=PERSON,
        channel="portal_message",
        requested_at=asked.astimezone(laboratory_zone()).strftime("%Y-%m-%dT%H:%M:%S"),
        checked_by=cs.pk,
        ordered_by=cs.pk,
        ordered_at=asked.isoformat(),
    )
    for changes in ({"requested_by": "submitter"}, {"sufficient": "no"}, {"shown": "forged"}, {}):
        refused = post(page, **changes)
        assert refused.status_code == 200
        assert escape(PERSON) in refused.content.decode()
        assert not AddOnRequest.objects.exists()
    other = add(decision="accepted")
    place(cs, other, titre)
    stale = post(page, sufficient="on")
    assert STALE in stale.context["form"].non_field_errors()
    assert not stale.context["form"]["sufficient"].value()
    assert not AddOnRequest.objects.exists()
    assert post(stale.content.decode(), sufficient="on").status_code == 302
    rows = list(AddOnRequest.objects.select_related("order"))
    assert len(rows) == (2 if panel else 1)
    for row in rows:
        assert row.requested_at == asked and row.channel == "portal_message"
        assert row.order.ordered_by == tech and row.order.ordered_at > asked
    assert Accession.objects.get().status == "received"


@pytest.mark.django_db(transaction=True)
def test_a_returned_request_needs_a_new_confirmation(client, cs, specimen, chem):
    url = order_url(specimen)
    client.force_login(cs)
    original = drawn_fields(client.get(url).content.decode())
    asked = timezone.now() - timedelta(hours=1)
    answers = {
        "tests": [str(chem.pk)],
        "requested_by": "add_on",
        "requester": PERSON,
        "channel": "email",
        "requested_at": asked.astimezone(laboratory_zone()).strftime("%Y-%m-%dT%H:%M:%S"),
    }
    login_url = submit_after_inactivity(
        client, cs, url, {**original, **answers, "sufficient": "on"}
    )
    form = sign_back_in(client, cs, login_url, url).context["form"]
    for key, answer in answers.items():
        assert form[key].value() == answer
    assert not form["sufficient"].value()
    assert not AddOnRequest.objects.exists()


@pytest.mark.parametrize("panel", [False, True])
@pytest.mark.parametrize("source", ["add_on", "submitter"])
def test_catalog_change_needs_a_new_confirmation_for_the_revised_tests(
    client, cs, sup, specimen, chem, titre, screen, panel, source
):
    client.force_login(cs)
    if panel:
        change_panel(sup, screen, tests=[chem])
        url = reverse("accessions:order-panel", args=[specimen.pk])
        choice, chosen = "panel", screen
    else:
        url = order_url(specimen)
        choice, chosen = "tests", chem
    page = client.get(url).content.decode()
    asked = timezone.now() - timedelta(hours=1)
    data = {
        choice: str(chosen.pk),
        "priority": "routine",
        "requested_by": "add_on",
        "requester": PERSON,
        "channel": "email",
        "requested_at": asked.astimezone(laboratory_zone()).strftime("%Y-%m-%dT%H:%M:%S"),
    }

    def save(html, **changes):
        signed = {key: hidden(html, key) for key in ("shown", "expected_revision")}
        return client.post(url, {**data, **signed, **changes})

    if panel:
        change_panel(sup, screen, tests=[chem, titre])
    else:
        rename_test(sup, chem, "Updated test")
    refused = save(page, requested_by=source, sufficient="on")
    assert refused.status_code == 200
    redrawn = refused.content.decode()
    if source == "add_on":
        assert "changed in the catalog" in redrawn
    else:
        assert ONLY_ADD_ON in redrawn
    assert refused.context["form"]["requester"].value() == PERSON
    assert is_checked(redrawn, choice, chosen.pk)
    (confirmation,) = inputs(redrawn, "sufficient")
    assert " checked" not in confirmation
    assert not OrderedTest.objects.exists()
    again = save(redrawn)
    assert again.status_code == 200 and CONFIRM in again.context["form"].errors["sufficient"]
    assert not OrderedTest.objects.exists()
    assert save(again.content.decode(), sufficient="on").status_code == 302
    expected = {chem.pk, titre.pk} if panel else {chem.pk}
    assert set(AddOnRequest.objects.values_list("order__test_id", flat=True)) == expected
