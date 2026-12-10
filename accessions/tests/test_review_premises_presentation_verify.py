"""Remaining premises display cases after the first review round."""

from django.urls import reverse

from accessions.services import correct_accession
from clients.premises import demonstration_number
from clients.services import create_site, update_client, update_site

PIN = demonstration_number("ZZ0001")
LID = "ZZ1001"
REPLACEMENT = demonstration_number("ZZ0009")


def demo_site(actor, organization):
    return create_site(
        actor=actor,
        client_id=organization.pk,
        kind="premises",
        name="Synthetic barn",
        premises_number=PIN,
        location_identifier=LID,
        premises_demo=True,
    )


def test_a_replaced_seed_number_stays_labelled_in_site_history(client, cs, clinic):
    site = demo_site(cs, clinic)
    update_site(
        actor=cs,
        site_id=site.pk,
        expected_revision=site.revision,
        reason="Replaced both site numbers",
        premises_number=REPLACEMENT,
        location_identifier="ZZ1009",
    )
    client.force_login(cs)
    response = client.get(reverse("clients:site-edit", args=[clinic.pk, site.pk]))
    assert response.status_code == 200
    history = response.content.decode().split('id="site-history-heading"', 1)[1]
    history = history.split("</section>", 1)[0]
    assert PIN in history and LID in history and REPLACEMENT in history and "ZZ1009" in history
    assert "demonstration" in history.lower()
    for value in (PIN, LID):
        assert f"{value} (demonstration value)" in history
    for value in (REPLACEMENT, "ZZ1009"):
        assert f"{value} (demonstration value)" not in history


def test_refused_site_edit_does_not_call_a_typed_replacement_seed_data(client, cs, clinic):
    site = demo_site(cs, clinic)
    client.force_login(cs)
    response = client.post(
        reverse("clients:site-edit", args=[clinic.pk, site.pk]),
        {
            "expected_revision": site.revision,
            "kind": site.kind,
            "name": site.name,
            "is_active": "on",
            "premises_number": REPLACEMENT,
            "location_identifier": LID,
            "reason": "",
        },
    )
    assert response.status_code == 200
    form = response.context["form"]
    assert "reason" in form.errors and form["premises_number"].value() == REPLACEMENT
    site.refresh_from_db()
    assert site.premises_number == PIN and site.premises_number_demo
    content = response.content.decode()
    assert "The location identifier of this site is invented" in content
    assert (
        "The premises identification number and location identifier of this site are invented"
        not in content
    )


def test_history_distinguishes_sites_when_organization_names_also_match(
    client, cs, clinic, farm, receive, rex
):
    other_org = update_client(
        actor=cs,
        client_id=farm.pk,
        expected_revision=farm.revision,
        reason="Name as given by this organization",
        name=clinic.name,
    )
    assert clinic.name == other_org.name and clinic.account_number != other_org.account_number
    first, second = [
        create_site(actor=cs, client_id=client_id, kind="premises", name="Synthetic east gate")
        for client_id in (clinic.pk, other_org.pk)
    ]
    record = receive(
        animals=[rex.pk],
        owner=other_org.pk,
        collection_premises=first.pk,
        premises_shown=[first.name, "", ""],
    )
    correct_accession(
        actor=cs,
        accession_id=record.pk,
        expected_revision=record.revision,
        reason="Use the gate from the owner account",
        collection_premises=second.pk,
        premises_shown=[second.name, "", ""],
    )
    client.force_login(cs)
    response = client.get(reverse("accessions:detail", args=[record.pk]))
    assert response.status_code == 200
    [(label, before, after)] = response.context["history"][-1]["changes"]
    assert label == "Collection premises"
    assert before != after, f"Different sites on different accounts both appear as {before!r}"
