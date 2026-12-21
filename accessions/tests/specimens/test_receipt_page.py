"""The bench's Receipt decisions page: every received specimen of an accession on one page, decided
there with the decide service, and specimens added there with the add service. Who reaches it,
the order Save and next specimen follows, what Save and add another keeps, and refusals that keep
the typing."""

import re

import pytest
from django.urls import reverse

from accessions.services import cancel_accession
from accessions.specimen_models import Decision, Specimen
from accessions.specimens import (
    CANCELLED,
    SPECIMEN_CHANGED,
    correct_specimen,
    decide_specimen,
)
from accessions.tests.conftest import READERS
from core.models import AuditEvent

from .conftest import CORRECTORS, RECORDERS

# A form's primary submit (includes/form_actions.html); the layout's dialogs have their own.
PRIMARY = re.compile(r'class="btn btn-primary[^"]*" type="submit"')


def receipt(accession):
    return reverse("accessions:specimen-receipt", args=[accession.pk])


def card_token(page, pk):
    """The signed claim of one card (its form follows the card's anchor)."""
    card = page.split(f'id="specimen-{pk}"', 1)[1]
    return re.search(r'name="shown" value="([^"]+)"', card).group(1)


def add_token(page):
    card = page.split('id="add-specimen"', 1)[1]
    return re.search(r'name="shown" value="([^"]+)"', card).group(1)


@pytest.fixture
def pending(add):
    """Three specimens not decided yet, in the accession's order."""
    return [add(decision=Decision.PENDING) for _ in range(3)]


@pytest.mark.django_db
@pytest.mark.parametrize("role", READERS)
def test_only_recorders_reach_the_page(client, make_user, accession, role):
    client.force_login(make_user(f"u-{role}", role))
    expected = 200 if role in RECORDERS else 403
    assert client.get(receipt(accession)).status_code == expected
    if expected == 403:
        assert client.post(receipt(accession), {"action": "add"}).status_code == 403


@pytest.mark.django_db
def test_portal_accounts_and_signed_out_visitors_get_nothing(client, make_user, accession, clinic):
    client.force_login(make_user("portal", client=clinic))
    assert client.get(receipt(accession)).status_code in (403, 404)
    client.logout()
    response = client.get(receipt(accession))
    assert response.status_code == 302 and "login" in response["Location"]


@pytest.mark.django_db
def test_the_page_shows_a_card_each_and_how_many_are_decided(client, tech, accession, add, pending):
    decided = add(decision=Decision.ACCEPTED)
    client.force_login(tech)
    page = client.get(receipt(accession)).content.decode()
    for specimen in [*pending, decided]:
        assert f'id="specimen-{specimen.pk}"' in page
    assert "1 of 4" in page
    # Only the undecided cards carry a form; the decision is offered as buttons, without Not
    # decided yet; the add card offers it.
    assert page.count('name="action" value="decide"') == 3
    assert "vr-choice-buttons" in page
    add_card = page.split('id="add-specimen"', 1)[1]
    assert "Not decided yet" in add_card and "Save and add another" in add_card
    # Each form is the shared form shell ({% form_page %}) with the hook app.js follows to show
    # the deviation or rejection fields, posting back to its own card.
    forms = re.findall(r"<form [^>]*>", page.split('id="main"', 1)[1])
    shells = [f for f in forms if "data-vr-decision-form" in f]
    assert len(shells) == 4 and all('class="vr-form"' in f for f in shells)
    url = receipt(accession)
    assert {re.search(r'action="([^"]+)"', f).group(1) for f in shells} == {
        *(f"{url}#specimen-{specimen.pk}" for specimen in pending),
        f"{url}#add-specimen",
    }
    # A technologist does not correct: no Correct on the decided card.
    assert reverse("accessions:specimen-correct", args=[decided.pk]) not in page


@pytest.mark.django_db
def test_correctors_see_correct_on_decided_cards(client, make_user, accession, add):
    decided = add(decision=Decision.ACCEPTED)
    for role in CORRECTORS:
        client.force_login(make_user(f"c-{role}", role))
        page = client.get(receipt(accession)).content.decode()
        assert reverse("accessions:specimen-correct", args=[decided.pk]) in page


@pytest.mark.django_db
def test_save_and_next_decides_and_opens_the_next_undecided_card(
    client, tech, accession, pending, leaked
):
    first, second, third = pending
    client.force_login(tech)
    page = client.get(receipt(accession)).content.decode()
    response = client.post(
        receipt(accession),
        {
            "action": "decide",
            "specimen": second.pk,
            "decision": "rejected",
            "rejection_reason": leaked.pk,
            "rejection_note": "Tube cracked, serum lost",
            "deviation": "left out for a rejection",
            "expected_revision": "1",
            "shown": card_token(page, second.pk),
        },
    )
    assert response.status_code == 302
    assert response["Location"].endswith(f"#specimen-{third.pk}")
    second.refresh_from_db()
    assert second.decision == Decision.REJECTED and second.deviation == ""
    assert AuditEvent.objects.filter(
        action="specimen.decided", object_id=str(second.pk), actor=tech
    ).exists()

    # The last undecided card wraps round to the first one still waiting.
    page = client.get(receipt(accession)).content.decode()
    response = client.post(
        receipt(accession),
        {
            "action": "decide",
            "specimen": third.pk,
            "decision": "accepted",
            "expected_revision": "1",
            "shown": card_token(page, third.pk),
        },
    )
    assert response["Location"].endswith(f"#specimen-{first.pk}")
    page = client.get(receipt(accession)).content.decode()
    response = client.post(
        receipt(accession),
        {
            "action": "decide",
            "specimen": first.pk,
            "decision": "accepted",
            "expected_revision": "1",
            "shown": card_token(page, first.pk),
        },
    )
    assert response["Location"].endswith("#add-specimen")
    page = client.get(receipt(accession)).content.decode()
    assert "3 of 3" in page and 'name="action" value="decide"' not in page


@pytest.mark.django_db
def test_a_refused_decision_keeps_the_typing_on_its_card(client, tech, accession, pending):
    first = pending[0]
    client.force_login(tech)
    page = client.get(receipt(accession)).content.decode()
    response = client.post(
        receipt(accession),
        {
            "action": "decide",
            "specimen": first.pk,
            "decision": "deviation",
            "deviation": "Haemolysed on arrival",
            "expected_revision": "1",
            "shown": card_token(page, first.pk),
        },
    )
    assert response.status_code == 200
    page = response.content.decode()
    card = page.split(f'id="specimen-{first.pk}"', 1)[1].split(f'id="specimen-{pending[1].pk}"')[0]
    assert "Haemolysed on arrival" in card and "vr-field-errors" in card
    first.refresh_from_db()
    assert first.is_pending


@pytest.mark.django_db
def test_a_card_changed_by_someone_else_says_so(client, tech, cs, accession, pending):
    first = pending[0]
    client.force_login(tech)
    page = client.get(receipt(accession)).content.decode()
    correct_specimen(
        actor=cs,
        specimen_id=first.pk,
        expected_revision=1,
        reason="Two containers in the bag",
        containers=2,
    )
    response = client.post(
        receipt(accession),
        {
            "action": "decide",
            "specimen": first.pk,
            "decision": "accepted",
            "expected_revision": "1",
            "shown": card_token(page, first.pk),
        },
    )
    assert response.status_code == 200
    assert SPECIMEN_CHANGED.split(".")[0] in response.content.decode()
    first.refresh_from_db()
    assert first.is_pending


@pytest.mark.django_db
def test_a_card_decided_by_someone_else_keeps_the_typing(
    client, tech, cs, accession, pending, leaked
):
    first = pending[0]
    client.force_login(tech)
    page = client.get(receipt(accession)).content.decode()
    decide_specimen(actor=cs, specimen_id=first.pk, expected_revision=1, decision=Decision.ACCEPTED)
    response = client.post(
        receipt(accession),
        {
            "action": "decide",
            "specimen": first.pk,
            "decision": "rejected",
            "rejection_reason": leaked.pk,
            "rejection_note": "Tube cracked in the box",
            "expected_revision": "1",
            "shown": card_token(page, first.pk),
        },
    )
    assert response.status_code == 200
    card = response.content.decode().split(f'id="specimen-{first.pk}"', 1)[1]
    card = card.split(f'id="specimen-{pending[1].pk}"')[0]
    assert "Tube cracked in the box" in card and SPECIMEN_CHANGED.split(".")[0] in card
    first.refresh_from_db()
    assert first.decision == Decision.ACCEPTED


@pytest.mark.django_db
def test_an_unknown_specimen_is_refused(client, tech, accession, add, receive, rex):
    decided = add(decision=Decision.ACCEPTED)
    client.force_login(tech)
    other = receive(animals=[rex])
    for value in ("999999", "abc", "", str(decided.pk)):
        response = client.post(
            receipt(other), {"action": "decide", "specimen": value, "decision": "accepted"}
        )
        assert response.status_code == 302
    decided.refresh_from_db()
    assert decided.decision == Decision.ACCEPTED


@pytest.mark.django_db
def test_the_page_has_one_primary_button(client, tech, accession, pending, receive, rex):
    client.force_login(tech)
    page = client.get(receipt(accession)).content.decode()
    assert len(PRIMARY.findall(page)) == 1
    first_card = page.split(f'id="specimen-{pending[0].pk}"', 1)[1].split("</form>")[0]
    assert PRIMARY.search(first_card)
    # With no card waiting, Record specimen is the primary.
    page = client.get(receipt(receive(animals=[rex]))).content.decode()
    add_card = page.split('id="add-specimen"', 1)[1]
    assert len(PRIMARY.findall(page)) == 1 and PRIMARY.search(add_card)


@pytest.mark.django_db
def test_save_and_add_another_keeps_the_animal_and_coolant(client, tech, accession, subject, serum):
    client.force_login(tech)
    page = client.get(receipt(accession)).content.decode()
    response = client.post(
        receipt(accession),
        {
            "action": "add",
            "subject": subject.pk,
            "specimen_type": serum.pk,
            "containers": "2",
            "collected_on": accession.collected_on.isoformat(),
            "coolant_state": "warm",
            "container_problems": ["leaked"],
            "decision": "pending",
            "shown": add_token(page),
            "then": "another",
        },
    )
    assert response.status_code == 302
    location = response["Location"]
    assert location.endswith("#add-specimen") and "coolant=warm" in location
    added = Specimen.objects.get(accession=accession)
    assert added.containers == 2 and added.container_problems == ["leaked"] and added.is_pending
    page = client.get(location).content.decode()
    add_card = page.split('id="add-specimen"', 1)[1]
    assert re.search(r'value="warm"[^>]*checked', add_card)
    # A kept value that is not one of the choices is ignored.
    page = client.get(receipt(accession) + "?animal=abc&coolant=lukewarm").content.decode()
    assert 'value="lukewarm"' not in page


@pytest.mark.django_db
def test_record_specimen_opens_its_card(client, tech, accession, subject, serum):
    client.force_login(tech)
    page = client.get(receipt(accession)).content.decode()
    response = client.post(
        receipt(accession),
        {
            "action": "add",
            "subject": subject.pk,
            "specimen_type": serum.pk,
            "containers": "1",
            "collected_on": accession.collected_on.isoformat(),
            "coolant_state": "cold",
            "decision": "accepted",
            "shown": add_token(page),
        },
    )
    added = Specimen.objects.get(accession=accession)
    assert response["Location"].endswith(f"#specimen-{added.pk}")


@pytest.mark.django_db
def test_a_refused_add_keeps_the_typing(client, tech, accession, subject):
    client.force_login(tech)
    page = client.get(receipt(accession)).content.decode()
    response = client.post(
        receipt(accession),
        {
            "action": "add",
            "subject": subject.pk,
            "containers": "3",
            "collected_on": accession.collected_on.isoformat(),
            "coolant_state": "dry_ice",
            "decision": "accepted",
            "shown": add_token(page),
        },
    )
    assert response.status_code == 200
    add_card = response.content.decode().split('id="add-specimen"', 1)[1]
    assert 'value="3"' in add_card and re.search(r'value="dry_ice"[^>]*checked', add_card)
    assert not Specimen.objects.filter(accession=accession).exists()


@pytest.mark.django_db
def test_a_cancelled_accession_returns_to_its_page(client, tech, cs, accession):
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Sent to the wrong laboratory",
    )
    client.force_login(tech)
    response = client.get(receipt(accession), follow=True)
    assert CANCELLED.split(".")[0] in response.content.decode()


@pytest.mark.django_db
def test_the_accession_page_links_recorders_to_the_page(client, make_user, accession):
    url = reverse("accessions:detail", args=[accession.pk])
    client.force_login(make_user("tech1", "technologist"))
    assert f'href="{receipt(accession)}"' in client.get(url).content.decode()
    client.force_login(make_user("path1", "pathologist"))
    assert f'href="{receipt(accession)}"' not in client.get(url).content.decode()
