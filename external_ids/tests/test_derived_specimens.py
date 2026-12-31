"""Identifiers of other systems on derived specimens: adding, correcting and ending one on a
derived and a nested derived specimen, the panel on its page, Find by identifier (the link to the
derived specimen's page and the demonstration label), uniqueness per kind against its parent, and
a cancelled accession.

Ruled: a demonstration specimen's identifier is shown with its demonstration label wherever it is
shown as text to a person; the audit payload keeps the plain code."""

import re

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils.html import strip_tags

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.services import cancel_accession
from accessions.specimen_models import DerivedKind
from accessions.specimens import add_specimen
from core.models import AuditEvent
from external_ids.models import ExternalIdentifier
from external_ids.services import (
    CANCELLED,
    HELD_BY,
    add_identifier,
    correct_identifier,
    end_identifier,
)

from .conftest import NOT_RECEIVERS, RECEIVERS

pytestmark = pytest.mark.django_db


@pytest.fixture
def derive(cs, serum):
    def make(parent, kind=DerivedKind.ALIQUOT):
        parent.refresh_from_db()
        return add_derived_specimen(
            actor=cs,
            parent_id=parent.pk,
            expected_revision=parent.revision,
            kind=kind,
            made_on=laboratory_today(),
            specimen_type=serum,
            type_shown=serum.name,
        )

    return make


@pytest.fixture
def child(specimen, derive):
    return derive(specimen)


@pytest.fixture
def grandchild(child, derive):
    return derive(child, DerivedKind.SLIDE)


@pytest.fixture
def demo_family(accession, serum, cs, derive):
    """A demonstration specimen with a derived child: both are marked."""
    root = add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=accession.subjects.get().pk,
        specimen_type=serum.pk,
        type_shown=serum.name,
        coolant_state="cold",
        decision="accepted",
        is_demonstration=True,
    )
    return root, derive(root)


def page_of(response):
    return response.content.decode()


def shown(client, url):
    return re.search(r'name="shown" value="([^"]+)"', page_of(client.get(url))).group(1)


def specimen_page(record):
    return reverse("accessions:specimen-detail", args=[record.pk])


# --- Services -----------------------------------------------------------------------------------


@pytest.mark.parametrize("role", RECEIVERS)
@pytest.mark.parametrize("depth", ["derived", "nested"])
def test_the_roles_that_change_specimens_add_correct_and_end_on_a_derived_specimen(
    make_user, child, grandchild, visits, role, depth
):
    actor = make_user(f"changer-{role}", role)
    record = child if depth == "derived" else grandchild
    added = add_identifier(
        actor=actor,
        kind="specimen",
        record_id=record.pk,
        system=visits.pk,
        value="  V-1 ",
        system_shown=str(visits),
    )
    assert added.value == "V-1" and added.specimen == record and added.created_by == actor
    corrected = correct_identifier(
        actor=actor,
        identifier_id=added.pk,
        expected_revision=added.shown_revision,
        value="V-2",
        reason="Digit mistyped",
    )
    assert corrected.value == "V-2" and corrected.revision == 2
    ended = end_identifier(
        actor=actor,
        identifier_id=added.pk,
        expected_revision=corrected.shown_revision,
        reason="Wrong specimen",
    )
    assert ended.is_ended and ended.ended_by == actor
    events = AuditEvent.objects.filter(
        object_type="external_ids.externalidentifier", object_id=str(added.pk)
    ).order_by("occurred_at", "pk")
    assert [e.action for e in events] == [
        "external_identifier.added",
        "external_identifier.corrected",
        "external_identifier.ended",
    ]
    # An audit payload names the record by its plain identifier.
    assert events[0].after["record"] == record.pk
    assert events[0].after["record_label"] == f"Specimen {record.code}"
    assert events[1].before["value"] == "V-1" and events[1].after["value"] == "V-2"


@pytest.mark.parametrize("role", NOT_RECEIVERS)
def test_roles_that_do_not_change_specimens_cannot_add_to_a_derived_specimen(
    make_user, child, visits, role
):
    with pytest.raises(PermissionDenied):
        add_identifier(
            actor=make_user(f"reader-{role}", role),
            kind="specimen",
            record_id=child.pk,
            system=visits.pk,
            value="V-1",
            system_shown=str(visits),
        )
    assert not ExternalIdentifier.objects.exists()


def test_a_value_the_received_specimen_holds_is_refused_to_its_derived_children(
    specimen, child, grandchild, visits, referral, add
):
    on_parent = add(specimen, visits, "SHARED-1")
    # Uniqueness is per kind of record: a derived specimen is a specimen like its parent.
    for record in (child, grandchild):
        with pytest.raises(ValidationError) as caught:
            add(record, visits, " shared-1 ")
        assert HELD_BY % {"record": f"Specimen {specimen.code}", "label": visits} in str(
            caught.value
        )
    # Another system's value, or another value, is no conflict.
    add(child, referral, "SHARED-1")
    add(child, visits, "OTHER-1")
    # An ended identifier gives its value up, even to a derived specimen of the same specimen.
    end_identifier(
        actor=on_parent.created_by,
        identifier_id=on_parent.pk,
        expected_revision=on_parent.shown_revision,
        reason="Wrong specimen",
    )
    assert add(grandchild, visits, "SHARED-1").specimen == grandchild
    # ... and then the child cannot also hold it.
    with pytest.raises(ValidationError):
        add(child, visits, "SHARED-1")


def test_a_cancelled_accession_refuses_a_new_identifier_on_a_derived_specimen_but_not_ending(
    client, cs, accession, specimen, child, visits, add
):
    held = add(child, visits, "V-held")
    client.force_login(cs)
    url = reverse("external_ids:add", args=["specimen", child.pk])
    token = shown(client, url)
    accession.refresh_from_db()
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="Twice"
    )
    with pytest.raises(ValidationError) as caught:
        add(child, visits, "V-late")
    assert CANCELLED in str(caught.value)
    with pytest.raises(ValidationError):
        correct_identifier(
            actor=cs,
            identifier_id=held.pk,
            expected_revision=held.shown_revision,
            value="V-changed",
            reason="Late",
        )
    # The page sends a person back to the derived specimen's own page, and a form drawn before
    # the cancellation is refused with the typing kept.
    response = client.get(url)
    assert response.status_code == 302 and response["Location"] == specimen_page(child)
    response = client.post(url, {"system": visits.pk, "value": "V-late", "shown": token})
    assert response.status_code == 200 and "is cancelled" in page_of(response)
    assert list(ExternalIdentifier.objects.values_list("value", flat=True)) == ["V-held"]
    # An identifier already on it can still be ended.
    ended = end_identifier(
        actor=cs,
        identifier_id=held.pk,
        expected_revision=held.shown_revision,
        reason="No longer used",
    )
    assert ended.is_ended


# --- The pages ----------------------------------------------------------------------------------


def test_the_pages_add_correct_and_end_an_identifier_on_a_derived_specimen(
    client, cs, grandchild, visits
):
    client.force_login(cs)
    back = specimen_page(grandchild)
    url = reverse("external_ids:add", args=["specimen", grandchild.pk])
    response = client.post(
        url, {"system": visits.pk, "value": " V-77 ", "shown": shown(client, url)}
    )
    assert response.status_code == 302 and response["Location"] == back
    added = ExternalIdentifier.objects.get()
    assert added.specimen == grandchild and added.value == "V-77"

    page = page_of(client.get(back))
    assert 'id="external-identifiers-heading">External identifiers<' in page
    assert "V-77" in page and reverse("external_ids:detail", args=[added.pk]) in page
    assert f'href="{url}"' in page

    response = client.post(
        reverse("external_ids:correct", args=[added.pk]),
        {"value": "V-78", "reason": "Digits", "expected_revision": added.shown_revision},
    )
    assert response.status_code == 302 and response["Location"] == back
    added.refresh_from_db()
    assert added.value == "V-78"

    response = client.post(
        reverse("external_ids:end", args=[added.pk]),
        {"reason": "Wrong slide", "expected_revision": added.shown_revision},
    )
    assert response.status_code == 302 and response["Location"] == back
    added.refresh_from_db()
    assert added.is_ended
    page = page_of(client.get(back))
    assert "V-78" in page and "Ended" in page
    assert reverse("external_ids:correct", args=[added.pk]) not in page


def test_the_panel_on_a_derived_specimens_page_lists_its_own_identifiers_for_each_role(
    client, make_user, specimen, child, visits, referral, add
):
    add(specimen, visits, "ON-PARENT")
    mine = add(child, referral, "ON-CHILD")
    add_url = reverse("external_ids:add", args=["specimen", child.pk])
    correct_url = reverse("external_ids:correct", args=[mine.pk])
    for role, may in (("client_services", True), ("technologist", False), ("billing", False)):
        client.force_login(make_user(f"viewer-{role}", role))
        page = page_of(client.get(specimen_page(child)))
        assert 'id="external-identifiers-heading">External identifiers<' in page
        assert "ON-CHILD" in page and "ON-PARENT" not in page, role
        assert (f'href="{add_url}"' in page) is may, role
        assert (correct_url in page) is may, role
    # The parent's page shows the parent's own identifier, not its child's.
    page = page_of(client.get(specimen_page(specimen)))
    assert "ON-PARENT" in page and "ON-CHILD" not in page


# --- Find by identifier -------------------------------------------------------------------------


def test_find_by_identifier_finds_a_derived_specimen_and_links_to_its_page(
    client, make_user, specimen, child, grandchild, visits, add
):
    add(grandchild, visits, "GRAND-55")
    client.force_login(make_user("finder", "pathologist"))
    page = page_of(client.get(reverse("external_ids:find"), {"q": "GRAND-55"}))
    assert "GRAND-55" in page and "Specimen" in page
    assert f'href="{specimen_page(grandchild)}"' in page
    assert grandchild.code in page
    # Filtering by the kind finds it as a specimen, and no other specimen.
    page = page_of(client.get(reverse("external_ids:find"), {"q": "grand-55", "kind": "specimen"}))
    assert f'href="{specimen_page(grandchild)}"' in page
    assert f'href="{specimen_page(child)}"' not in page


def test_find_shows_the_demonstration_label_on_a_derived_demonstration_specimen(
    client, make_user, demo_family, specimen, child, visits, add
):
    root, demo_child = demo_family
    assert demo_child.is_demonstration
    add(demo_child, visits, "DEMO-9")
    add(child, visits, "REAL-9")
    client.force_login(make_user("finder", "pathologist"))
    page = page_of(client.get(reverse("external_ids:find"), {"q": "demo-9"}))
    assert f'href="{specimen_page(demo_child)}"' in page
    assert demo_child.display_code in page
    assert "(demonstration)" in page
    # A specimen that is not a demonstration is shown plain.
    page = page_of(client.get(reverse("external_ids:find"), {"q": "real-9"}))
    assert f"{child.code}</a>" in page and "(demonstration)" not in page


def test_an_identifiers_own_page_names_a_demonstration_derived_specimen_with_its_label(
    client, cs, demo_family, visits, add
):
    _, demo_child = demo_family
    held = add(demo_child, visits, "DEMO-1")
    client.force_login(cs)
    page = page_of(client.get(reverse("external_ids:detail", args=[held.pk])))
    assert f'href="{specimen_page(demo_child)}"' in page
    shown = strip_tags(page).count(demo_child.display_code)
    assert shown >= 2, "the record link and the page's own heading"
    # The same rule applies to the form that corrects it.
    page = strip_tags(page_of(client.get(reverse("external_ids:correct", args=[held.pk]))))
    assert demo_child.display_code in page


def test_adding_to_a_demonstration_derived_specimen_names_it_with_its_label(
    client, cs, demo_family, visits
):
    _, demo_child = demo_family
    client.force_login(cs)
    url = reverse("external_ids:add", args=["specimen", demo_child.pk])
    page = page_of(client.get(url))
    assert demo_child.display_code in page
    response = client.post(
        url, {"system": visits.pk, "value": "DEMO-2", "shown": shown(client, url)}, follow=True
    )
    assert demo_child.display_code in page_of(response)
    # The audit payload is not shown text: it keeps the plain identifier.
    event = AuditEvent.objects.get(action="external_identifier.added")
    assert event.after["record_label"] == f"Specimen {demo_child.code}"
