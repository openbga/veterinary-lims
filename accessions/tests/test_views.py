"""The accession pages: who reads, receives, corrects, cancels and numbers, the two-step receipt
with its new-animal rows and "save anyway", stale forms, the list's filters and query count, the
record page with its copied animal details and history, and the animals lookup."""

import datetime
import html
import json

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession, AccessionSettings, Subject
from accessions.services import (
    ACCESSION_CHANGED,
    CANCELLED,
    NO_ANIMALS,
    cancel_accession,
    correct_accession,
    receive_accession,
)
from animals.models import Animal
from animals.services import add_identifier
from core.models import AuditEvent

from .conftest import NOT_RECEIVERS, READERS, RECEIVERS

pytestmark = pytest.mark.django_db

CHIP = "985112003456789"
CHIP_SPACED = "985 112 003 456 789"
CHANGED_NUMBERING = "The numbering changed. Reload and review the current prefix."
LICENCES = ("SYN-LIC-111", "SYN-LIC-222")
OWNER_NAMES = ("Pat Synthetic", "Sam Synthetic")


def text(response):
    return html.unescape(response.content.decode())


def minute(moment):
    return timezone.localtime(moment).strftime("%Y-%m-%dT%H:%M")


@pytest.fixture
def received_at():
    """A moment a few minutes ago, on today's date in the laboratory's time zone."""
    now = timezone.now().replace(second=0, microsecond=0)
    moment = now - datetime.timedelta(minutes=2)
    if timezone.localdate(moment) != timezone.localdate(now):
        moment = now
    return moment


@pytest.fixture
def accession(receive, rex, received_at):
    return receive(
        animals=[rex.pk],
        received_at=received_at,
        collected_on=timezone.localdate(received_at),
        client_reference="REF-OLD",
    )


@pytest.fixture
def chosen(other, dog):
    """An animal of another organization, which the receipt of the clinic must refuse."""
    return Animal.objects.create(number="AN-000903", client=other, species=dog, name="Stranger")


def receive_data(user, clinic, received_at, **changes):
    """A valid second-step post with no animals chosen and no new rows."""
    data = {
        "animal-TOTAL_FORMS": "0",
        "animal-INITIAL_FORMS": "0",
        "received_by": user.pk,
        "bill_to": clinic.pk,
        "collected_on": timezone.localdate(received_at).isoformat(),
        "received_at": minute(received_at),
        "route": "courier",
        "priority": "routine",
        "purpose": "diagnostic",
        "client_reference": "",
        "history": "",
    }
    return {**data, **changes}


def drawn_value(response, name):
    """The value of the hidden field `name` as the page draws it (what a browser posts back)."""
    import re

    found = re.search(rf'name="{re.escape(name)}" value="([^"]*)"', response.content.decode())
    return found.group(1) if found else ""


def row(index, **values):
    prefix = f"animal-{index}-"
    return {prefix + name: value for name, value in values.items()}


def correct_data(record, **changes):
    data = {
        "expected_revision": record.revision,
        "reason": "Correction",
        "submitter_site": record.submitter_site_id or "",
        "veterinarian": record.veterinarian_id or "",
        "veterinarian_licence": record.veterinarian_licence,
        "owner": record.owner_id or "",
        "owner_name": record.owner_name,
        "bill_to": record.bill_to_id,
        "client_reference": record.client_reference,
        "collected_on": record.collected_on.isoformat(),
        "received_at": minute(record.received_at),
        "received_by": record.received_by_id,
        "route": record.route,
        "priority": record.priority,
        "purpose": record.purpose,
        "history": record.history,
    }
    return {**data, **changes}


def receive_url(clinic, **query):
    query = {"submitter": clinic.pk, **query}
    return reverse("accessions:receive") + "?" + "&".join(f"{k}={v}" for k, v in query.items())


def lookup_url(*clients, **params):
    query = [("client", pk) for pk in clients] + list(params.items())
    return (
        reverse("lookup", args=["accession-animals"]) + "?" + "&".join(f"{k}={v}" for k, v in query)
    )


def pages(record, clinic):
    """name -> (address, who may open it): read by every staff role, receive, or numbering."""
    return {
        "list": (reverse("accessions:list"), "read"),
        "detail": (reverse("accessions:detail", args=[record.pk]), "read"),
        "lookup": (lookup_url(clinic.pk), "read"),
        "receive-start": (reverse("accessions:receive"), "receive"),
        "receive-details": (receive_url(clinic), "receive"),
        "correct": (reverse("accessions:correct", args=[record.pk]), "receive"),
        "cancel": (reverse("accessions:cancel", args=[record.pk]), "receive"),
        "numbering": (reverse("accessions:numbering"), "numbering"),
    }


def allowed(role, kind):
    if kind == "read":
        return role in READERS
    if kind == "receive":
        return role in RECEIVERS
    return role == "admin"


def refused_posts(record, user, clinic, received_at):
    return {
        "receive-details": (
            receive_url(clinic),
            receive_data(
                user,
                clinic,
                received_at,
                **row(0, client=clinic.pk, species=record.subjects.get().species_id, sex="male"),
                **{"animal-TOTAL_FORMS": "1", "animals": [record.subjects.get().animal_id]},
            ),
        ),
        "correct": (
            reverse("accessions:correct", args=[record.pk]),
            correct_data(record, client_reference="REFUSED"),
        ),
        "cancel": (
            reverse("accessions:cancel", args=[record.pk]),
            {"expected_revision": record.revision, "reason": "Refused"},
        ),
        "numbering": (
            reverse("accessions:numbering"),
            {"expected_revision": 1, "reason": "Refused", "number_prefix": "ZZ"},
        ),
    }


def state():
    return (
        Accession.objects.count(),
        Subject.objects.count(),
        Animal.objects.count(),
        AuditEvent.objects.count(),
        AccessionSettings.objects.count(),
    )


# --- Who may open what -------------------------------------------------------------------------


@pytest.mark.parametrize("role", READERS)
def test_each_staff_role_opens_exactly_the_pages_it_may(client, make_user, accession, clinic, role):
    client.force_login(make_user(f"staff-{role}", role))
    for name, (url, kind) in pages(accession, clinic).items():
        expected = 200 if allowed(role, kind) else 403
        assert client.get(url).status_code == expected, (role, name)


@pytest.mark.parametrize("role", READERS)
def test_the_buttons_follow_the_role(client, make_user, accession, role):
    client.force_login(make_user(f"staff-{role}", role))
    listing = client.get(reverse("accessions:list")).content.decode()
    record = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
    # The page also carries the form surfaces' address patterns, so look for the links.
    assert (f'href="{reverse("accessions:receive")}"' in listing) is (role in RECEIVERS)
    assert (f'href="{reverse("accessions:numbering")}"' in listing) is (role == "admin")
    for name in ("correct", "cancel"):
        link = f'href="{reverse(f"accessions:{name}", args=[accession.pk])}"'
        assert (link in record) is (role in RECEIVERS)


@pytest.mark.parametrize("role", NOT_RECEIVERS)
def test_roles_that_only_read_cannot_submit_a_change(
    client, make_user, cs, accession, clinic, received_at, role
):
    client.force_login(make_user(f"reader-{role}", role))
    before = state()
    for name, (url, data) in refused_posts(accession, cs, clinic, received_at).items():
        assert client.post(url, data).status_code == 403, name
    assert state() == before
    accession.refresh_from_db()
    assert accession.client_reference == "REF-OLD" and accession.status == "received"


@pytest.mark.parametrize("role", ("supervisor", "client_services"))
def test_receivers_other_than_the_admin_cannot_set_the_numbering(
    client, make_user, cs, accession, clinic, received_at, role
):
    client.force_login(make_user(f"receiver-{role}", role))
    before = state()
    url, data = refused_posts(accession, cs, clinic, received_at)["numbering"]
    assert client.post(url, data).status_code == 403
    assert state() == before


@pytest.mark.parametrize("role", RECEIVERS)
def test_each_receiving_role_can_receive_correct_and_cancel(
    client, make_user, cs, rex, clinic, receive, received_at, role
):
    client.force_login(make_user(f"receiver-{role}", role))
    first = client.post(
        receive_url(clinic),
        receive_data(cs, clinic, received_at, animals=[rex.pk]),
    )
    assert first.status_code == 302
    record = Accession.objects.get()
    assert (
        client.post(
            reverse("accessions:correct", args=[record.pk]),
            correct_data(record, client_reference="REF-NEW"),
        ).status_code
        == 302
    )
    record.refresh_from_db()
    assert record.client_reference == "REF-NEW"
    cancelled = client.post(
        reverse("accessions:cancel", args=[record.pk]),
        {"expected_revision": record.revision, "reason": "Entered twice"},
    )
    assert cancelled.status_code == 302
    record.refresh_from_db()
    assert record.status == "cancelled"


def test_staff_without_a_role_and_portal_accounts_are_refused_everywhere(
    client, make_user, cs, accession, clinic, received_at
):
    before = state()
    for account in (
        make_user("norole", is_staff=True, is_superuser=True),
        make_user("portal", client=clinic),
    ):
        client.force_login(account)
        for name, (url, _kind) in pages(accession, clinic).items():
            assert client.get(url).status_code == 403, (account.username, name)
        for name, (url, data) in refused_posts(accession, cs, clinic, received_at).items():
            assert client.post(url, data).status_code == 403, (account.username, name)
    assert state() == before


def test_visitors_who_are_not_signed_in_are_sent_to_sign_in(
    client, cs, accession, clinic, received_at
):
    before = state()
    for name, (url, _kind) in pages(accession, clinic).items():
        response = client.get(url)
        assert response.status_code == 302, name
        assert reverse("account_login") in response["Location"], name
    for name, (url, data) in refused_posts(accession, cs, clinic, received_at).items():
        response = client.post(url, data)
        assert response.status_code == 302, name
        assert reverse("account_login") in response["Location"], name
    assert state() == before


def test_an_account_whose_role_was_removed_after_the_form_was_drawn_cannot_save(
    client, make_user, accession
):
    keeper = make_user("leaving", "client_services")
    client.force_login(keeper)
    url = reverse("accessions:correct", args=[accession.pk])
    assert client.get(url).status_code == 200
    keeper.groups.clear()
    before = state()
    response = client.post(url, correct_data(accession, client_reference="REFUSED"))
    assert response.status_code == 403
    assert state() == before


# --- Receiving: the first step -----------------------------------------------------------------


def test_receiving_without_a_submitter_shows_the_start_page(client, cs):
    client.force_login(cs)
    response = client.get(reverse("accessions:receive"))
    assert response.status_code == 200
    assert "accessions/receive_start.html" in [t.name for t in response.templates]


def test_an_inactive_submitter_is_refused_on_the_start_form(client, cs, clinic):
    type(clinic).objects.filter(pk=clinic.pk).update(is_active=False)
    client.force_login(cs)
    response = client.get(receive_url(clinic))
    assert response.status_code == 200
    assert "accessions/receive_start.html" in [t.name for t in response.templates]
    assert "submitter" in response.context["form"].errors


def test_an_unknown_submitter_is_refused_on_the_start_form(client, cs):
    client.force_login(cs)
    response = client.get(reverse("accessions:receive") + "?submitter=999999")
    assert "accessions/receive_start.html" in [t.name for t in response.templates]
    assert "submitter" in response.context["form"].errors


def test_a_submitter_leads_to_the_details_with_the_organizations_named(client, cs, clinic, farm):
    client.force_login(cs)
    response = client.get(receive_url(clinic, owner=farm.pk))
    assert "accessions/receive_form.html" in [t.name for t in response.templates]
    body = text(response)
    assert clinic.name in body and farm.name in body
    assert "owner_name" not in response.context["form"].fields  # the organization is named instead


def test_an_owner_that_is_the_submitter_is_no_other_owner(client, cs, clinic):
    client.force_login(cs)
    response = client.get(receive_url(clinic, owner=clinic.pk))
    assert response.context["owner"] is None


def test_change_organizations_shows_the_start_form_again_with_the_choice_kept(client, cs, clinic):
    client.force_login(cs)
    response = client.get(receive_url(clinic, change=1))
    assert response.status_code == 200
    assert "accessions/receive_start.html" in [t.name for t in response.templates]
    assert not response.context["form"].errors
    assert clinic.name in text(response)
    empty = client.get(reverse("accessions:receive") + "?submitter=&change=1")
    assert "accessions/receive_start.html" in [t.name for t in empty.templates]


# --- Receiving: the second step ----------------------------------------------------------------


def test_receiving_an_accession_goes_to_its_record_and_names_its_number(
    client, cs, clinic, rex, received_at
):
    client.force_login(cs)
    response = client.post(
        receive_url(clinic),
        receive_data(cs, clinic, received_at, animals=[rex.pk], client_reference="REF-1"),
        follow=True,
    )
    record = Accession.objects.get()
    assert response.redirect_chain == [(reverse("accessions:detail", args=[record.pk]), 302)]
    assert f"Accession {record.number} received with 1 animal." in text(response)
    assert record.client_reference == "REF-1" and record.submitter == clinic
    assert record.subjects.get().animal == rex
    event = AuditEvent.objects.get(action="accession.received")
    assert event.actor == cs and event.object_id == str(record.pk)


def test_receiving_with_an_owner_organization_offers_and_takes_its_animals(
    client, cs, clinic, farm, rex, cow, received_at
):
    client.force_login(cs)
    page = client.get(receive_url(clinic, owner=farm.pk))
    offered = {animal.pk for animal in page.context["form"].fields["animals"].queryset}
    assert offered == {rex.pk, cow.pk}
    response = client.post(
        receive_url(clinic, owner=farm.pk),
        receive_data(cs, clinic, received_at, animals=[rex.pk, cow.pk]),
    )
    assert response.status_code == 302
    record = Accession.objects.get()
    assert record.owner == farm and record.subjects.count() == 2


def test_an_animal_of_another_organization_is_refused_by_the_form(
    client, cs, clinic, rex, chosen, received_at
):
    client.force_login(cs)
    response = client.post(
        receive_url(clinic),
        receive_data(cs, clinic, received_at, animals=[rex.pk, chosen.pk]),
    )
    assert response.status_code == 200
    assert "animals" in response.context["form"].errors
    assert (
        Accession.objects.count() == 0
        and AuditEvent.objects.filter(action="accession.received").count() == 0
    )


def test_no_animal_and_no_new_row_asks_for_at_least_one(client, cs, clinic, received_at):
    client.force_login(cs)
    response = client.post(receive_url(clinic), receive_data(cs, clinic, received_at))
    assert response.status_code == 200
    assert "Choose at least one animal" in text(response)
    assert NO_ANIMALS in response.context["form"].errors["animals"]
    assert Accession.objects.count() == 0


def test_add_new_animal_posts_back_without_saving_and_keeps_what_was_typed(
    client, cs, clinic, rex, received_at
):
    client.force_login(cs)
    data = receive_data(
        cs,
        clinic,
        received_at,
        animals=[rex.pk],
        client_reference="REF-KEPT",
        history="Coughing for a week",
        add_animal="1",
    )
    response = client.post(receive_url(clinic), data)
    assert response.status_code == 200
    body = text(response)
    assert "New animal 1" in body and "REF-KEPT" in body and "Coughing for a week" in body
    assert response.context["formset"].total_form_count() == 1
    assert not response.context["form"].errors
    assert Accession.objects.count() == 0 and AuditEvent.objects.count() == 0
    second = client.post(
        receive_url(clinic),
        {**data, "animal-TOTAL_FORMS": "1", **row(0, name="Typed name", client=clinic.pk)},
    )
    assert "New animal 2" in text(second) and "Typed name" in text(second)
    assert Accession.objects.count() == 0


def test_removing_the_middle_of_three_rows_moves_the_later_rows_up(
    client, cs, clinic, dog, received_at
):
    client.force_login(cs)
    rows = {}
    for index, name in enumerate(("First", "Second", "Third")):
        rows.update(row(index, client=clinic.pk, species=dog.pk, sex="male", name=name))
    data = receive_data(
        cs, clinic, received_at, **rows, remove_animal="1", **{"animal-TOTAL_FORMS": "3"}
    )
    response = client.post(receive_url(clinic), data)
    assert response.status_code == 200
    formset = response.context["formset"]
    assert formset.total_form_count() == 2
    assert [form["name"].value() for form in formset.forms] == ["First", "Third"]
    assert [form["species"].value() for form in formset.forms] == [str(dog.pk)] * 2
    body = text(response)
    assert "New animal 2" in body and "New animal 3" not in body and "Second" not in body
    assert Accession.objects.count() == 0 and Animal.objects.count() == 0


def test_removing_the_last_row_and_a_row_that_is_not_there(client, cs, clinic, dog, received_at):
    client.force_login(cs)
    rows = {**row(0, name="Only", client=clinic.pk), "animal-TOTAL_FORMS": "1"}
    last = client.post(
        receive_url(clinic), receive_data(cs, clinic, received_at, **rows, remove_animal="0")
    )
    assert last.context["formset"].total_form_count() == 0
    missing = client.post(
        receive_url(clinic), receive_data(cs, clinic, received_at, **rows, remove_animal="7")
    )
    assert missing.context["formset"].total_form_count() == 1


def test_a_new_animal_is_recorded_on_the_receipt_with_its_identifier(
    client, cs, clinic, dog, received_at
):
    client.force_login(cs)
    data = receive_data(
        cs,
        clinic,
        received_at,
        **row(
            0,
            client=clinic.pk,
            species=dog.pk,
            sex="female",
            name="Newcomer",
            identifier_scheme="microchip",
            identifier_value=CHIP_SPACED,
        ),
        **{"animal-TOTAL_FORMS": "1"},
    )
    assert client.post(receive_url(clinic), data).status_code == 302
    animal = Animal.objects.get()
    assert animal.name == "Newcomer" and animal.client == clinic
    assert animal.identifiers.get().value == CHIP_SPACED
    assert Accession.objects.get().subjects.get().animal == animal


def test_a_blank_new_animal_row_is_skipped(client, cs, clinic, farm, rex, received_at):
    client.force_login(cs)
    for organization in (clinic, farm):  # choosing the row's organization alone is still blank
        data = receive_data(
            cs,
            clinic,
            received_at,
            animals=[rex.pk],
            **row(0, client=organization.pk, species="", sex="unknown", name=""),
            **{"animal-TOTAL_FORMS": "1"},
        )
        response = client.post(receive_url(clinic, owner=farm.pk), data)
        assert response.status_code == 302, organization
    assert Animal.objects.count() == 1
    assert [record.subjects.count() for record in Accession.objects.all()] == [1, 1]


def test_an_identifier_another_animal_holds_offers_save_anyway_and_confirming_saves(
    client, cs, clinic, dog, rex, received_at
):
    add_identifier(actor=cs, animal_id=rex.pk, scheme="microchip", value=CHIP_SPACED)
    client.force_login(cs)
    data = receive_data(
        cs,
        clinic,
        received_at,
        **row(
            0,
            client=clinic.pk,
            species=dog.pk,
            sex="female",
            name="Lookalike",
            identifier_scheme="microchip",
            identifier_value=CHIP,
        ),
        **{"animal-TOTAL_FORMS": "1"},
    )
    held = client.post(receive_url(clinic), data)
    assert held.status_code == 200
    body = text(held)
    assert "Check identifier" in body and rex.number in body and "save anyway" in body
    assert "confirm_duplicates" in held.context["form"].fields
    assert "Lookalike" in body  # what was typed is kept
    assert Accession.objects.count() == 0 and Animal.objects.count() == 1
    token = drawn_value(held, "animal-0-confirmation")
    assert token and drawn_value(held, "confirm_duplicates_offered") == "1"
    # Ticking the box with a token the page did not carry confirms nothing.
    refused = client.post(
        receive_url(clinic),
        {**data, "confirm_duplicates": "on", "confirm_duplicates_offered": "1"},
    )
    assert refused.status_code == 200 and Accession.objects.count() == 0
    saved = client.post(
        receive_url(clinic),
        {
            **data,
            "confirm_duplicates": "on",
            "confirm_duplicates_offered": "1",
            "animal-0-confirmation": token,
        },
    )
    assert saved.status_code == 302
    assert Animal.objects.count() == 2 and Accession.objects.get().subjects.count() == 1


def test_a_new_animal_row_error_is_shown_on_that_row(client, cs, clinic, dog, received_at):
    client.force_login(cs)
    data = receive_data(
        cs,
        clinic,
        received_at,
        **row(0, client=clinic.pk, species=dog.pk, sex="male", name="Fine"),
        **row(1, client=clinic.pk, species=dog.pk, sex="male", identifier_scheme="microchip"),
        **{"animal-TOTAL_FORMS": "2"},
    )
    response = client.post(receive_url(clinic), data)
    assert response.status_code == 200
    forms = response.context["formset"].forms
    assert not forms[0].errors
    assert "identifier_value" in forms[1].errors
    assert "Write the identifier, or clear its scheme." in text(response)
    assert Accession.objects.count() == 0 and Animal.objects.count() == 0


def test_a_new_animal_the_service_refuses_is_shown_on_its_row_and_nothing_is_kept(
    client, cs, clinic, dog, received_at
):
    client.force_login(cs)
    collected = timezone.localdate(received_at) - datetime.timedelta(days=3)
    data = receive_data(
        cs,
        clinic,
        received_at,
        collected_on=collected.isoformat(),
        **row(0, client=clinic.pk, species=dog.pk, sex="male", name="Fine"),
        **row(
            1,
            client=clinic.pk,
            species=dog.pk,
            sex="male",
            name="Too young",
            birth_date=timezone.localdate(received_at).isoformat(),
        ),
        **{"animal-TOTAL_FORMS": "2"},
    )
    response = client.post(receive_url(clinic), data)
    assert response.status_code == 200
    forms = response.context["formset"].forms
    assert not forms[0].errors and "birth_date" in forms[1].errors
    assert Accession.objects.count() == 0 and Animal.objects.count() == 0
    assert AuditEvent.objects.count() == 0


def test_a_detail_the_service_refuses_is_shown_on_the_form(client, cs, clinic, rex, received_at):
    client.force_login(cs)
    tomorrow = timezone.localdate(received_at) + datetime.timedelta(days=1)
    response = client.post(
        receive_url(clinic),
        receive_data(cs, clinic, received_at, animals=[rex.pk], collected_on=tomorrow.isoformat()),
    )
    assert response.status_code == 200
    assert "collected_on" in response.context["form"].errors
    assert Accession.objects.count() == 0


# --- Correcting --------------------------------------------------------------------------------


def test_a_correction_is_saved_with_its_reason(client, cs, accession):
    client.force_login(cs)
    url = reverse("accessions:correct", args=[accession.pk])
    form = client.get(url)
    assert form.status_code == 200 and "REF-OLD" in text(form)
    response = client.post(
        url,
        correct_data(accession, client_reference="REF-NEW", reason="Typed it wrongly"),
        follow=True,
    )
    assert response.redirect_chain == [(reverse("accessions:detail", args=[accession.pk]), 302)]
    assert "Corrections recorded with their reason." in text(response)
    accession.refresh_from_db()
    assert accession.client_reference == "REF-NEW" and accession.revision == 2
    event = AuditEvent.objects.get(action="accession.corrected")
    assert event.reason == "Typed it wrongly" and event.actor == cs
    assert event.before["client_reference"] == "REF-OLD"
    assert event.after["client_reference"] == "REF-NEW"


def test_a_correction_needs_a_reason(client, cs, accession):
    client.force_login(cs)
    url = reverse("accessions:correct", args=[accession.pk])
    no_reason = client.post(url, correct_data(accession, client_reference="X", reason=""))
    assert no_reason.status_code == 200 and "reason" in no_reason.context["form"].errors
    accession.refresh_from_db()
    assert accession.revision == 1 and accession.client_reference == "REF-OLD"
    assert AuditEvent.objects.filter(action="accession.corrected").count() == 0


def test_a_correction_with_nothing_changed_is_refused(client, cs, accession):
    client.force_login(cs)
    url = reverse("accessions:correct", args=[accession.pk])
    unchanged = client.post(url, correct_data(accession))
    assert unchanged.status_code == 200
    assert "Change at least one detail before saving." in text(unchanged)
    accession.refresh_from_db()
    assert accession.revision == 1
    assert AuditEvent.objects.filter(action="accession.corrected").count() == 0


def test_the_history_of_a_correction_lists_only_what_changed(client, cs, accession):
    client.force_login(cs)
    client.post(
        reverse("accessions:correct", args=[accession.pk]),
        correct_data(accession, client_reference="REF-NEW"),
    )
    entries = client.get(reverse("accessions:detail", args=[accession.pk])).context["history"]
    assert entries[-1]["title"] == "Details corrected"
    assert entries[-1]["changes"] == [("Client's reference", "REF-OLD", "REF-NEW")]


def test_a_stale_correction_says_the_accession_changed_and_keeps_the_input(client, cs, accession):
    client.force_login(cs)
    url = reverse("accessions:correct", args=[accession.pk])
    assert client.get(url).status_code == 200
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=1,
        reason="Someone else",
        client_reference="REF-THEIRS",
    )
    stale = client.post(
        url, correct_data(accession, client_reference="REF-MINE", reason="My reason")
    )
    body = text(stale)
    assert stale.status_code == 200
    assert "This accession changed" in body and ACCESSION_CHANGED in body
    assert "REF-MINE" in body and "My reason" in body
    accession.refresh_from_db()
    assert accession.client_reference == "REF-THEIRS" and accession.revision == 2


def test_a_stale_invalid_correction_says_it_changed(client, cs, accession):
    client.force_login(cs)
    url = reverse("accessions:correct", args=[accession.pk])
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=1,
        reason="Someone else",
        client_reference="REF-THEIRS",
    )
    stale = client.post(url, correct_data(accession, reason=""))
    assert stale.status_code == 200 and ACCESSION_CHANGED in text(stale)
    assert "reason" in stale.context["form"].errors


def test_a_cancelled_accession_cannot_be_corrected(client, cs, accession):
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Gone")
    client.force_login(cs)
    url = reverse("accessions:correct", args=[accession.pk])
    for response in (
        client.get(url, follow=True),
        client.post(url, correct_data(accession, client_reference="REF-NEW"), follow=True),
    ):
        assert response.redirect_chain == [(reverse("accessions:detail", args=[accession.pk]), 302)]
        assert CANCELLED in text(response)
    accession.refresh_from_db()
    assert accession.client_reference == "REF-OLD"
    assert AuditEvent.objects.filter(action="accession.corrected").count() == 0


def test_the_correction_of_an_accession_that_does_not_exist_is_not_found(client, cs):
    client.force_login(cs)
    for name in ("correct", "cancel", "detail"):
        assert client.get(reverse(f"accessions:{name}", args=[999999])).status_code == 404


def test_the_history_shows_a_changed_reference_and_hides_the_licence_and_owners_name(
    client, cs, make_user, receive, rex, vet, site, received_at
):
    admin = make_user("adm", "admin")
    record = receive(
        animals=[rex.pk],
        received_at=received_at,
        collected_on=timezone.localdate(received_at),
        client_reference="OLD-REF",
        veterinarian=vet,
        veterinarian_licence=LICENCES[0],
        owner_name=OWNER_NAMES[0],
    )
    client.force_login(admin)
    response = client.post(
        reverse("accessions:correct", args=[record.pk]),
        correct_data(
            record,
            client_reference="NEW-REF",
            veterinarian_licence=LICENCES[1],
            owner_name=OWNER_NAMES[1],
            submitter_site=site.pk,
            reason="Read the form again",
        ),
        follow=True,
    )
    assert response.status_code == 200
    entries = response.context["history"]
    assert [entry["title"] for entry in entries] == ["Accession received", "Details corrected"]
    changes = entries[1]["changes"]
    assert ("Client's reference", "OLD-REF", "NEW-REF") in changes
    assert ("Licence or accreditation number", "Not shown", "Changed") in changes
    assert ("Owner's name", "Not shown", "Changed") in changes
    assert ("Site", "—", site.name) in changes
    assert entries[1]["reason"] == "Read the form again" and entries[1]["actor"] == admin
    body = text(response)
    assert "OLD-REF" in body and "NEW-REF" in body
    assert "Not shown" in body and "Changed" in body
    for old in (LICENCES[0], OWNER_NAMES[0]):
        assert old not in body  # the first values are not in the page's history either
    for event in AuditEvent.objects.filter(object_id=str(record.pk)):
        payload = json.dumps([event.before, event.after])
        for secret in (*LICENCES, *OWNER_NAMES):
            assert secret not in payload, (event.action, secret)
    corrected = AuditEvent.objects.get(action="accession.corrected")
    assert corrected.after["veterinarian_licence_changed"] is True
    assert corrected.after["owner_name_changed"] is True


def test_the_history_of_a_received_accession_lists_its_animals(client, cs, accession, rex):
    client.force_login(cs)
    entries = client.get(reverse("accessions:detail", args=[accession.pk])).context["history"]
    assert [entry["title"] for entry in entries] == ["Accession received"]
    assert rex.number in entries[0]["detail"]


# --- Cancelling --------------------------------------------------------------------------------


def test_cancelling_records_the_reason_and_keeps_the_number(client, cs, accession):
    client.force_login(cs)
    url = reverse("accessions:cancel", args=[accession.pk])
    assert client.get(url).status_code == 200
    response = client.post(
        url, {"expected_revision": accession.revision, "reason": "Entered twice"}, follow=True
    )
    assert response.redirect_chain == [(reverse("accessions:detail", args=[accession.pk]), 302)]
    body = text(response)
    assert f"Accession {accession.number} cancelled." in body
    assert "Entered twice" in body and "cancelled" in body.lower()
    accession.refresh_from_db()
    assert accession.status == "cancelled" and accession.cancelled_by == cs
    assert accession.cancel_reason == "Entered twice" and accession.revision == 2
    event = AuditEvent.objects.get(action="accession.cancelled")
    assert event.reason == "Entered twice" and event.after["status"] == "cancelled"
    # No more buttons on a cancelled record.
    assert f'href="{reverse("accessions:cancel", args=[accession.pk])}"' not in body


def test_cancelling_needs_a_reason(client, cs, accession):
    client.force_login(cs)
    response = client.post(
        reverse("accessions:cancel", args=[accession.pk]),
        {"expected_revision": accession.revision, "reason": "  "},
    )
    assert response.status_code == 200 and "reason" in response.context["form"].errors
    accession.refresh_from_db()
    assert accession.status == "received"


def test_a_stale_cancellation_says_the_accession_changed_and_cancels_nothing(client, cs, accession):
    client.force_login(cs)
    url = reverse("accessions:cancel", args=[accession.pk])
    assert client.get(url).status_code == 200
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=1,
        reason="Someone else",
        client_reference="REF-THEIRS",
    )
    stale = client.post(url, {"expected_revision": 1, "reason": "My reason"})
    assert stale.status_code == 200
    assert "This accession changed" in text(stale) and "My reason" in text(stale)
    accession.refresh_from_db()
    assert accession.status == "received" and accession.revision == 2
    invalid = client.post(url, {"expected_revision": 1, "reason": ""})
    assert ACCESSION_CHANGED in text(invalid)


def test_cancelling_a_cancelled_accession_redirects_with_the_message(client, cs, accession):
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Gone")
    client.force_login(cs)
    url = reverse("accessions:cancel", args=[accession.pk])
    for response in (
        client.get(url, follow=True),
        client.post(url, {"expected_revision": 2, "reason": "Again"}, follow=True),
    ):
        assert response.redirect_chain == [(reverse("accessions:detail", args=[accession.pk]), 302)]
        assert CANCELLED in text(response)
    assert AuditEvent.objects.filter(action="accession.cancelled").count() == 1


# --- Numbering ---------------------------------------------------------------------------------


def test_the_admin_saves_the_prefix_in_capitals(client, make_user, receive, rex):
    admin = make_user("adm", "admin")
    client.force_login(admin)
    url = reverse("accessions:numbering")
    assert client.get(url).status_code == 200
    response = client.post(
        url,
        {"expected_revision": 1, "reason": "Our laboratory code", "number_prefix": "vd"},
        follow=True,
    )
    assert response.redirect_chain == [(reverse("accessions:list"), 302)]
    assert "Accession numbering saved. New numbers use it." in text(response)
    assert AccessionSettings.objects.get().number_prefix == "VD"
    event = AuditEvent.objects.get(action="accession_numbering.updated")
    assert event.after == {"number_prefix": "VD"} and event.reason == "Our laboratory code"
    assert receive(animals=[rex.pk]).number.startswith("VD")
    assert 'value="VD"' in text(client.get(url))


def test_a_prefix_that_is_not_letters_is_refused_with_a_field_error(client, make_user):
    client.force_login(make_user("adm", "admin"))
    response = client.post(
        reverse("accessions:numbering"),
        {"expected_revision": 1, "reason": "Trying", "number_prefix": "V1"},
    )
    assert response.status_code == 200
    assert (
        "Use up to four capital letters A to Z." in response.context["form"].errors["number_prefix"]
    )
    assert not AccessionSettings.objects.filter(number_prefix="V1").exists()
    assert AuditEvent.objects.filter(action="accession_numbering.updated").count() == 0
    too_long = client.post(
        reverse("accessions:numbering"),
        {"expected_revision": 1, "reason": "Trying", "number_prefix": "ABCDE"},
    )
    assert too_long.status_code == 200 and too_long.context["form"].errors


def test_a_stale_numbering_form_is_refused(client, make_user):
    admin = make_user("adm", "admin")
    client.force_login(admin)
    url = reverse("accessions:numbering")
    client.get(url)
    assert (
        client.post(
            url, {"expected_revision": 1, "reason": "First", "number_prefix": "VD"}
        ).status_code
        == 302
    )
    stale = client.post(url, {"expected_revision": 1, "reason": "Mine", "number_prefix": "ZZ"})
    assert stale.status_code == 200 and CHANGED_NUMBERING in text(stale)
    assert AccessionSettings.objects.get().number_prefix == "VD"


def test_saving_the_prefix_it_already_has_is_refused(client, make_user):
    client.force_login(make_user("adm", "admin"))
    url = reverse("accessions:numbering")
    client.post(url, {"expected_revision": 1, "reason": "First", "number_prefix": "VD"})
    same = client.post(url, {"expected_revision": 2, "reason": "Again", "number_prefix": "vd"})
    assert same.status_code == 200 and "Change at least one detail before saving." in text(same)


# --- The list ----------------------------------------------------------------------------------


@pytest.fixture
def book(cs, clinic, farm, other, rex, cow, dog, cattle):
    """Three accessions: the clinic's with Rex, the clinic's for the farm's cow (STAT), and
    another clinic's, cancelled, with an animal wearing an ear tag."""
    add_identifier(actor=cs, animal_id=rex.pk, scheme="microchip", value=CHIP_SPACED)
    bessie = Animal.objects.create(number="AN-000903", client=other, species=dog, name="Bessie")
    add_identifier(actor=cs, animal_id=bessie.pk, scheme="ear_tag", value="T 77 A")

    def moment(month):
        return timezone.make_aware(datetime.datetime(2026, month, 10, 9, 0))

    def day(month):
        return datetime.date(2026, month, 9)

    first = receive_accession(
        actor=cs,
        submitter_id=clinic.pk,
        animals=[rex.pk],
        received_at=moment(1),
        collected_on=day(1),
        route="courier",
        client_reference="REF-ALPHA",
    )
    second = receive_accession(
        actor=cs,
        submitter_id=clinic.pk,
        owner=farm,
        animals=[cow.pk],
        received_at=moment(2),
        collected_on=day(2),
        route="mail",
        priority="stat",
        client_reference="R-BETA 2",
    )
    third = receive_accession(
        actor=cs,
        submitter_id=other.pk,
        animals=[bessie.pk],
        received_at=moment(3),
        collected_on=day(3),
        route="drop_off",
    )
    cancel_accession(actor=cs, accession_id=third.pk, expected_revision=1, reason="Entered twice")
    return {"alpha": first, "beta": second, "gamma": third}


def listed(http, **params):
    response = http.get(reverse("accessions:list"), params)
    assert response.status_code == 200
    return [record.number for record in response.context["page_obj"]]


def numbers_of(book, *names):
    return sorted(book[name].number for name in names)


def test_the_list_shows_every_accession_newest_received_first(client, cs, book):
    client.force_login(cs)
    assert listed(client) == [book[name].number for name in ("gamma", "beta", "alpha")]
    body = text(client.get(reverse("accessions:list")))
    for expected in (book["alpha"].number, "Example Clinic", "REF-ALPHA", "Rex", "Dog", "STAT"):
        assert expected in body


@pytest.mark.parametrize(
    ("params", "found"),
    [
        ({"status": "received"}, ["alpha", "beta"]),
        ({"status": "cancelled"}, ["gamma"]),
        ({"priority": "stat"}, ["beta"]),
        ({"priority": "routine"}, ["alpha", "gamma"]),
        ({"received_from": "2026-02-01"}, ["beta", "gamma"]),
        ({"received_to": "2026-02-28"}, ["alpha", "beta"]),
        ({"received_from": "2026-02-01", "received_to": "2026-02-28"}, ["beta"]),
        ({"status": "received", "priority": "stat"}, ["beta"]),
        ({"status": "cancelled", "priority": "stat"}, []),
    ],
)
def test_the_list_filters_by_status_priority_and_received_dates(client, cs, book, params, found):
    client.force_login(cs)
    assert sorted(listed(client, **params)) == numbers_of(book, *found)


def test_the_client_filter_matches_the_submitter_or_the_owner_organization(
    client, cs, book, clinic, farm, other
):
    client.force_login(cs)
    assert sorted(listed(client, client=clinic.pk)) == numbers_of(book, "alpha", "beta")
    assert listed(client, client=farm.pk) == [book["beta"].number]  # owner, not submitter
    assert listed(client, client=other.pk) == [book["gamma"].number]
    assert listed(client, client=farm.pk, priority="routine") == []


def test_the_list_searches_numbers_references_animal_names_and_identifiers(client, cs, book):
    client.force_login(cs)
    cases = {
        book["alpha"].number: ["alpha"],
        book["alpha"].number.lower(): ["alpha"],
        "alpha": ["alpha"],
        "R-BETA": ["beta"],
        "rex": ["alpha"],
        "Bessie": ["gamma"],
        "AN-000902": ["beta"],
        CHIP: ["alpha"],
        CHIP_SPACED: ["alpha"],
        "985 112": ["alpha"],
        "985-112 003": ["alpha"],
        "t77a": ["gamma"],
        "t 77": ["gamma"],
        "nobody": [],
        "985 999": [],
    }
    for query, found in cases.items():
        assert sorted(listed(client, q=query)) == numbers_of(book, *found), query


def test_the_search_lists_an_accession_once_when_several_of_its_animals_match(
    client, cs, clinic, dog, receive
):
    animals = [
        Animal.objects.create(number=f"AN-00100{n}", client=clinic, species=dog, name=f"Twin {n}")
        for n in (1, 2)
    ]
    record = receive(animals=[animal.pk for animal in animals])
    client.force_login(cs)
    assert listed(client, q="twin") == [record.number]


@pytest.mark.parametrize(
    "params",
    [
        {"status": "lost"},
        {"priority": "urgent"},
        {"client": "999999"},
        {"client": "x"},
        {"received_from": "not-a-date"},
        {"received_to": "2026-13-45"},
        {"received_from": "2026-03-01", "received_to": "2026-01-01"},
    ],
)
def test_a_filter_that_is_not_valid_shows_no_rows(client, cs, book, params):
    client.force_login(cs)
    assert listed(client, **params) == []
    response = client.get(reverse("accessions:list"), params)
    assert response.context["filter_form"].errors


def test_the_list_sorts_by_its_columns(client, cs, book):
    client.force_login(cs)
    alpha, beta, gamma = (book[name].number for name in ("alpha", "beta", "gamma"))
    assert listed(client, sort="number") == [alpha, beta, gamma]
    assert listed(client, sort="-number") == [gamma, beta, alpha]
    assert listed(client, sort="received") == [alpha, beta, gamma]
    assert listed(client, sort="-priority")[0] == beta


def test_the_list_pages_and_keeps_its_query_count_with_more_rows_than_one_page(
    client, cs, clinic, dog, rex, received_at, django_assert_max_num_queries
):
    def add_accessions(start, count):
        records = Accession.objects.bulk_create(
            Accession(
                number=f"26-{n:06d}",
                year=2026,
                sequence=n,
                submitter=clinic,
                bill_to=clinic,
                collected_on=datetime.date(2026, 1, 2),
                received_at=received_at - datetime.timedelta(minutes=n),
                received_by=cs,
                route="courier",
                client_reference=f"Reference {n}",
            )
            for n in range(start, start + count)
        )
        animals = Animal.objects.bulk_create(
            Animal(number=f"AN-{n + 5000:06d}", client=clinic, species=dog, name=f"Example {n}")
            for n in range(start, start + count)
        )
        Subject.objects.bulk_create(
            Subject(accession=record, sequence=1, animal=animal, species=dog, sex="male")
            for record, animal in zip(records, animals, strict=True)
        )

    client.force_login(cs)
    url = reverse("accessions:list")
    add_accessions(1, 3)
    client.get(url, {"per_page": 25})  # warm caches and save the page size once
    with CaptureQueriesContext(connection) as few:
        assert len(client.get(url, {"per_page": 25}).context["page_obj"]) == 3
    few_queries = len(few)  # read now: the next request resets the connection's query log
    add_accessions(4, 57)
    with CaptureQueriesContext(connection) as many:
        response = client.get(url, {"per_page": 25})
    many_queries = len(many)
    page = response.context["page_obj"]
    assert page.paginator.count == 60 and len(page) == 25 and page.paginator.num_pages == 3
    assert many_queries == few_queries  # no query per row
    last = client.get(url, {"per_page": 25, "page": 3}).context["page_obj"]
    assert len(last) == 10
    with django_assert_max_num_queries(few_queries + 1):
        client.get(url, {"per_page": 25, "q": "Example"})
    assert "Example 4" in response.content.decode()  # the animals are named on the rows


# --- An accession's page -----------------------------------------------------------------------


def test_the_record_shows_its_details_animals_and_identifiers(
    client, cs, make_user, receive, rex, cow, farm, vet, site, received_at
):
    add_identifier(actor=cs, animal_id=rex.pk, scheme="microchip", value=CHIP_SPACED)
    record = receive(
        animals=[rex.pk, cow.pk],
        owner=farm,
        veterinarian=vet,
        submitter_site=site,
        received_at=received_at,
        collected_on=timezone.localdate(received_at),
        client_reference="REF-SHOWN",
        history="Off feed for two days",
        priority="stat",
    )
    client.force_login(make_user("pathologist-reader", "pathologist"))
    response = client.get(reverse("accessions:detail", args=[record.pk]))
    body = text(response)
    for expected in (
        record.number,
        "Example Clinic",
        "Example Farm",
        "Main clinic",
        "Synthetic Veterinarian",
        "REF-SHOWN",
        "Off feed for two days",
        "STAT",
        rex.number,
        cow.number,
        CHIP_SPACED,
    ):
        assert expected in body, expected
    assert [subject.animal for subject in response.context["subjects"]] == [rex, cow]


def test_the_record_shows_the_animals_details_as_copied_even_after_the_animal_changes(
    client, cs, accession, rex, cattle
):
    client.force_login(cs)
    url = reverse("accessions:detail", args=[accession.pk])
    subject = accession.subjects.get()
    assert subject.age_text
    before = client.get(url)
    assert "Dog" in text(before) and "Beagle" in text(before)
    assert "Castrated male" in text(before) and subject.age_text in text(before)
    Animal.objects.filter(pk=rex.pk).update(
        species=cattle, breed=None, sex="female", birth_date=datetime.date(2010, 6, 6)
    )
    after = client.get(url)
    body = text(after)
    assert "Dog" in body and "Beagle" in body and "Castrated male" in body
    assert subject.age_text in body
    assert "Cattle" not in body and "Spayed female" not in body
    shown = after.context["subjects"][0]
    assert shown.species.common_name == "Dog" and shown.breed.name == "Beagle"
    assert shown.sex == "male_castrated" and shown.age_text == subject.age_text
    assert shown.animal.species_id == cattle.pk  # the animal's record itself did change


def test_a_cancelled_accession_shows_who_cancelled_it_and_why(client, cs, accession):
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Duplicate")
    client.force_login(cs)
    body = text(client.get(reverse("accessions:detail", args=[accession.pk])))
    assert "Cancelled" in body and "Duplicate" in body and "never given again" in body
    assert [
        e["title"]
        for e in client.get(reverse("accessions:detail", args=[accession.pk])).context["history"]
    ] == ["Accession received", "Accession cancelled"]


# --- The animals lookup ------------------------------------------------------------------------


@pytest.fixture
def stock(cs, clinic, farm, other, rex, cow, dog, cattle):
    gone = Animal.objects.create(
        number="AN-000904", client=clinic, species=dog, name="Retired", is_active=False
    )
    stranger = Animal.objects.create(number="AN-000905", client=other, species=dog, name="Fremd")
    add_identifier(actor=cs, animal_id=rex.pk, scheme="microchip", value=CHIP_SPACED)
    return {"rex": rex, "cow": cow, "gone": gone, "stranger": stranger}


def found(http, url):
    response = http.get(url)
    assert response.status_code == 200
    return {result["value"] for result in response.json()["results"]}


def test_the_lookup_offers_only_active_animals_of_the_organizations_given(
    client, cs, clinic, farm, other, stock
):
    client.force_login(cs)
    assert found(client, lookup_url(clinic.pk)) == {str(stock["rex"].pk)}
    assert found(client, lookup_url(clinic.pk, farm.pk)) == {
        str(stock["rex"].pk),
        str(stock["cow"].pk),
    }
    assert found(client, lookup_url(other.pk)) == {str(stock["stranger"].pk)}
    assert found(client, lookup_url()) == set()
    assert found(client, lookup_url("x", "")) == set()


def test_the_lookup_reads_no_more_than_two_organizations(client, cs, clinic, farm, other, stock):
    client.force_login(cs)
    assert found(client, lookup_url(clinic.pk, farm.pk, other.pk)) == {
        str(stock["rex"].pk),
        str(stock["cow"].pk),
    }


def test_the_lookup_finds_by_name_number_or_identifier(client, cs, clinic, farm, stock):
    client.force_login(cs)
    rex_id = {str(stock["rex"].pk)}
    assert found(client, lookup_url(clinic.pk, farm.pk, q="rex")) == rex_id
    assert found(client, lookup_url(clinic.pk, farm.pk, q="AN-000901")) == rex_id
    assert found(client, lookup_url(clinic.pk, farm.pk, q="985")) == rex_id
    assert found(client, lookup_url(clinic.pk, farm.pk, q="985%20112")) == rex_id
    assert found(client, lookup_url(clinic.pk, farm.pk, q=CHIP_SPACED.replace(" ", "%20"))) == (
        rex_id
    )
    assert found(client, lookup_url(clinic.pk, farm.pk, q="nobody")) == set()
    labelled = client.get(lookup_url(clinic.pk, q="rex")).json()["results"]
    assert labelled == [{"value": str(stock["rex"].pk), "text": labelled[0]["text"]}]
    assert "AN-000901" in labelled[0]["text"] and "Beagle" in labelled[0]["text"]


def test_the_lookup_finds_an_identifier_however_its_spaces_are_written(
    client, cs, clinic, farm, stock
):
    client.force_login(cs)
    assert found(client, lookup_url(clinic.pk, farm.pk, q=CHIP)) == {str(stock["rex"].pk)}


def test_the_lookup_lists_an_animal_once_when_several_identifiers_match(client, cs, clinic, stock):
    add_identifier(actor=cs, animal_id=stock["rex"].pk, scheme="tattoo", value="985 TT")
    client.force_login(cs)
    results = client.get(lookup_url(clinic.pk, q="985")).json()["results"]
    assert len(results) == 1


def test_the_lookup_is_for_staff_only(client, make_user, clinic, stock):
    url = lookup_url(clinic.pk)
    assert client.get(url).status_code == 302
    client.force_login(make_user("portal", client=clinic))
    assert client.get(url).status_code == 403
    client.force_login(make_user("norole", is_staff=True, is_superuser=True))
    assert client.get(url).status_code == 403
