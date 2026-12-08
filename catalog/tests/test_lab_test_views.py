"""The Tests and Choice lists pages: who reads them, who changes them, and what each page shows,
including a test's revisions as they were frozen."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from catalog.choice_lists import LIST_RETIRED, add_choice_value, create_choice_list
from catalog.lab_tests import TEST_CHANGED, TEST_RETIRED, add_component, create_test, update_test
from catalog.models import ChoiceList, ChoiceValue, Component, ResultKind, Section, Test
from core.models import AuditEvent

from .conftest import KEEPERS, NOT_KEEPERS, READERS

pytestmark = pytest.mark.django_db
NEEDS_TYPE = "Choose at least one specimen type the test accepts."


@pytest.fixture
def other_test(keeper, serology, whole_blood):
    """A second test, with one text component, to show a component is not found under another."""
    test = create_test(
        actor=keeper,
        code="OTHER",
        name="Other test",
        section=serology,
        specimen_types=[whole_blood],
    )
    add_component(actor=keeper, test_id=test.pk, code="OTHER-C", name="Other note", kind="text")
    return test


@pytest.fixture
def records(antibody_test, pos_neg):
    return {
        "test": antibody_test,
        "numeric": antibody_test.components.get(code="TITRE-IDX"),
        "choice": antibody_test.components.get(code="RESULT"),
        "list": pos_neg,
        "value": pos_neg.values.get(code="POS"),
    }


def urls(records):
    test, component = records["test"], records["numeric"]
    choice_list, value = records["list"], records["value"]
    number = test.current_revision.number
    return {
        "test-list": reverse("catalog:test-list"),
        "test-create": reverse("catalog:test-create"),
        "test-detail": reverse("catalog:test-detail", args=[test.pk]),
        "test-edit": reverse("catalog:test-edit", args=[test.pk]),
        "component-create": reverse("catalog:component-create", args=[test.pk]),
        "component-edit": reverse("catalog:component-edit", args=[test.pk, component.pk]),
        "test-revision": reverse("catalog:test-revision", args=[test.pk, number]),
        "choice-list-list": reverse("catalog:choice-list-list"),
        "choice-list-create": reverse("catalog:choice-list-create"),
        "choice-list-detail": reverse("catalog:choice-list-detail", args=[choice_list.pk]),
        "choice-list-edit": reverse("catalog:choice-list-edit", args=[choice_list.pk]),
        "choice-value-create": reverse("catalog:choice-value-create", args=[choice_list.pk]),
        "choice-value-edit": reverse("catalog:choice-value-edit", args=[choice_list.pk, value.pk]),
    }


READ_PAGES = (
    "test-list",
    "test-detail",
    "test-revision",
    "choice-list-list",
    "choice-list-detail",
)
CHANGE_PAGES = (
    "test-create",
    "test-edit",
    "component-create",
    "component-edit",
    "choice-list-create",
    "choice-list-edit",
    "choice-value-create",
    "choice-value-edit",
)
# The control that opens each change page, and the page that offers it.
CONTROLS = {
    "test-create": "test-list",
    "test-edit": "test-detail",
    "component-create": "test-detail",
    "component-edit": "test-detail",
    "choice-list-create": "choice-list-list",
    "choice-list-edit": "choice-list-detail",
    "choice-value-create": "choice-list-detail",
    "choice-value-edit": "choice-list-detail",
}


def posted_test(test, serology, serum, **changes):
    """What the test edit form posts for `test` unchanged, with `changes`."""
    data = {
        "expected_revision": test.revision,
        "reason": "Correction",
        "name": test.name,
        "section": serology.pk,
        "turnaround": test.turnaround,
        "specimen_types": [serum.pk],
        "is_active": "on",
    }
    return data | changes


def component_data(component, **changes):
    data = {
        "expected_revision": component.revision,
        "reason": "Correction",
        "name": component.name,
        "order": component.order,
        "unit": component.unit_id or "",
        "decimals": "" if component.decimals is None else component.decimals,
        "is_active": "on",
    }
    return data | changes


def body(response):
    return response.content.decode()


@pytest.mark.parametrize("role", READERS)
def test_every_staff_role_reads_the_pages_and_only_keepers_see_the_controls(
    client, make_user, records, role
):
    client.force_login(make_user(f"reader-{role}", role))
    page = urls(records)
    shown = {}
    expected = {
        "test-list": "Example antibody test",
        "test-detail": "Antibody index",
        "test-revision": "Interpretation",
        "choice-list-list": "Negative or positive",
        "choice-list-detail": "Positive",
    }
    for name in READ_PAGES:
        response = client.get(page[name])
        assert response.status_code == 200, name
        assert expected[name] in body(response), name
        shown[name] = body(response)
    keeps = role in KEEPERS
    for change, source in CONTROLS.items():
        assert (f'href="{page[change]}"' in shown[source]) is keeps, change
    # The revision page links to nothing that changes it; its test's name reads for all.
    assert "Example antibody test" in shown["test-revision"]


def test_the_test_page_shows_its_facts_components_and_revisions(client, keeper, records):
    client.force_login(keeper)
    page = body(client.get(urls(records)["test-detail"]))
    for text in ("AB-PANEL", "Serology", "Dog", "Serum", "2 business days", "mmol/L"):
        assert text in page, text
    for text in ("Antibody index", "Interpretation", "Comment", "Negative or positive"):
        assert text in page, text
    for number in (1, 2, 3, 4):
        assert reverse("catalog:test-revision", args=[records["test"].pk, number]) in page


@pytest.mark.parametrize("who", ("portal", "no role", "visitor"))
def test_portal_accounts_accounts_without_a_role_and_visitors_are_refused(
    client, make_user, records, clinic, who
):
    page = urls(records)
    if who != "visitor":
        client.force_login(
            make_user("portal", client=clinic)
            if who == "portal"
            else make_user("owner", is_superuser=True)
        )
    for name, url in page.items():
        response = client.get(url)
        if who == "visitor":
            assert response.status_code == 302, name
            assert reverse("account_login") in response["Location"], name
            assert client.post(url, {}).status_code == 302, name
        else:
            assert response.status_code == 403, name
            if name in CHANGE_PAGES:
                assert client.post(url, {"name": "Refused"}).status_code == 403, name
    assert Test.objects.count() == 1 and ChoiceList.objects.count() == 1
    assert not AuditEvent.objects.filter(action__endswith=".updated").exists()


@pytest.mark.parametrize("role", NOT_KEEPERS)
def test_roles_that_only_read_cannot_open_or_submit_a_change(
    client, make_user, records, serology, serum, role
):
    client.force_login(make_user(f"reader-{role}", role))
    page = urls(records)
    before = AuditEvent.objects.count()
    revisions = records["test"].revisions.count()
    for name in CHANGE_PAGES:
        assert client.get(page[name]).status_code == 403, name
        data = posted_test(records["test"], serology, serum, name="Refused", code="REF", label="X")
        assert client.post(page[name], data).status_code == 403, name
    records["test"].refresh_from_db()
    assert records["test"].name == "Example antibody test"
    assert records["test"].revisions.count() == revisions
    assert Test.objects.count() == 1 and ChoiceList.objects.count() == 1
    assert AuditEvent.objects.count() == before


def test_unknown_ids_and_records_of_another_parent_are_not_found(
    client, keeper, records, other_test, pos_neg
):
    client.force_login(keeper)
    test, missing = records["test"], 999999
    other_component = other_test.components.get()
    other_list = create_choice_list(actor=keeper, code="OTHER-LIST", name="Other list")
    foreign = {
        "component-edit": reverse("catalog:component-edit", args=[test.pk, other_component.pk]),
        "choice-value-edit": reverse(
            "catalog:choice-value-edit", args=[other_list.pk, records["value"].pk]
        ),
    }
    unknown = {
        "test-detail": [missing],
        "test-edit": [missing],
        "component-create": [missing],
        "component-edit": [test.pk, missing],
        "test-revision": [test.pk, missing],
        "choice-list-detail": [missing],
        "choice-list-edit": [missing],
        "choice-value-create": [missing],
        "choice-value-edit": [pos_neg.pk, missing],
    }
    for name, args in unknown.items():
        url = reverse(f"catalog:{name}", args=args)
        assert client.get(url).status_code == 404, name
        if name in CHANGE_PAGES:
            assert client.post(url, {}).status_code == 404, name
    assert client.get(reverse("catalog:test-revision", args=[missing, 1])).status_code == 404
    assert client.get(reverse("catalog:test-revision", args=[test.pk, 0])).status_code == 404
    for name, url in foreign.items():
        assert client.get(url).status_code == 404, name
        assert client.post(url, {}).status_code == 404, name
    # The component of another test is not reachable under the first test's address.
    other_component.refresh_from_db()
    assert other_component.revision == 1


def test_a_keeper_creates_a_test_with_its_code_in_capitals_and_the_chosen_species(
    client, keeper, serology, serum, whole_blood, dog
):
    client.force_login(keeper)
    response = client.post(
        reverse("catalog:test-create"),
        {
            "name": " Rapid antibody screen ",
            "code": " rapid-ab ",
            "section": serology.pk,
            "turnaround": "Same day",
            "specimen_types": [serum.pk, whole_blood.pk],
            "species": [dog.pk],
            "submitter_note": "Fasting not needed",
        },
    )
    assert response.status_code == 302, body(response)[:500]
    test = Test.objects.get(code="RAPID-AB")
    assert response["Location"] == reverse("catalog:test-detail", args=[test.pk])
    assert test.name == "Rapid antibody screen" and test.section == serology
    assert set(test.species.all()) == {dog}
    assert set(test.specimen_types.all()) == {serum, whole_blood}
    assert test.current_revision.number == 1
    event = AuditEvent.objects.get(action="test.created")
    assert event.actor == keeper
    page = body(client.get(response["Location"]))
    assert "Rapid antibody screen" in page and "Test added" in page
    # No species chosen: the test is offered for every species.
    client.post(
        reverse("catalog:test-create"),
        {
            "name": "Any species",
            "code": "any",
            "section": serology.pk,
            "specimen_types": [serum.pk],
        },
    )
    assert not Test.objects.get(code="ANY").species.exists()


def test_a_test_without_specimen_types_is_refused_and_keeps_the_input(
    client, keeper, serology, serum, antibody_test
):
    client.force_login(keeper)
    response = client.post(
        reverse("catalog:test-create"),
        {"name": "Typed by hand", "code": "HAND", "section": serology.pk, "turnaround": "Soon"},
    )
    assert response.status_code == 200
    assert NEEDS_TYPE in body(response)
    assert response.context["form"].errors["specimen_types"] == [NEEDS_TYPE]
    assert 'value="Typed by hand"' in body(response) and 'value="HAND"' in body(response)
    # A taken code is refused with the input kept too.
    taken = client.post(
        reverse("catalog:test-create"),
        {"name": "Again", "code": "ab-panel", "section": serology.pk, "specimen_types": [serum.pk]},
    )
    assert taken.status_code == 200 and 'value="Again"' in body(taken)
    assert Test.objects.count() == 1


def test_an_edit_with_a_reason_freezes_a_revision_and_the_history_shows_it(
    client, keeper, records, serology, serum
):
    test = records["test"]
    client.force_login(keeper)
    url = reverse("catalog:test-edit", args=[test.pk])
    page = client.get(url)
    assert "code" not in page.context["form"].fields and "AB-PANEL" in body(page)
    revisions = test.revisions.count()
    data = posted_test(test, serology, serum, name="Renamed antibody test", reason="Clearer name")
    response = client.post(url, data | {"species": [records["test"].species.get().pk]})
    assert response.status_code == 302, body(response)[:500]
    test.refresh_from_db()
    assert test.name == "Renamed antibody test" and test.revision == 2
    assert test.revisions.count() == revisions + 1
    assert test.current_revision.number == revisions + 1
    assert test.current_revision.reason == "Clearer name"
    detail = body(client.get(response["Location"]))
    assert "Test changed" in detail and "Clearer name" in detail
    assert "Example antibody test" in detail and "Renamed antibody test" in detail
    assert f"Revision {revisions + 1}" in detail


def test_retiring_a_test_writes_no_revision_and_the_page_says_it_is_retired(
    client, keeper, records, serology, serum
):
    test = records["test"]
    client.force_login(keeper)
    revisions = test.revisions.count()
    data = posted_test(test, serology, serum, reason="No longer offered")
    data.pop("is_active")
    data["species"] = [test.species.get().pk]
    response = client.post(reverse("catalog:test-edit", args=[test.pk]), data)
    assert response.status_code == 302, body(response)[:500]
    test.refresh_from_db()
    assert not test.is_active and test.revisions.count() == revisions
    page = body(client.get(response["Location"]))
    assert "This test is retired." in page and "No longer offered" in page
    assert reverse("catalog:component-create", args=[test.pk]) not in page


def test_an_edit_drawn_before_another_change_is_refused_and_keeps_the_input(
    client, keeper, records, serology, serum
):
    test = records["test"]
    client.force_login(keeper)
    url = reverse("catalog:test-edit", args=[test.pk])
    stale = posted_test(test, serology, serum, name="Typed meanwhile")
    stale["species"] = [test.species.get().pk]
    Test.objects.filter(pk=test.pk).update(revision=2)
    response = client.post(url, stale)
    assert TEST_CHANGED in body(response) and 'value="Typed meanwhile"' in body(response)
    # A stale form refused by its own checks (the reason left out) says so too.
    stale["reason"] = ""
    assert TEST_CHANGED in body(client.post(url, stale))
    test.refresh_from_db()
    assert test.name == "Example antibody test"
    assert not AuditEvent.objects.filter(action="test.updated").exists()


@pytest.mark.parametrize(
    ("kind", "extra", "field", "message"),
    (
        ("numeric", {}, "decimals", "Give the decimal places a numeric result is reported with."),
        ("choice", {"unit": "UNIT", "list": "LIST"}, "unit", "Only a numeric result has a unit."),
        ("choice", {}, "choice_list", "Choose the list a choice result is chosen from."),
        ("text", {"decimals": 1}, "decimals", "Only a numeric result has decimal places."),
    ),
)
def test_the_component_form_refuses_details_that_do_not_fit_the_kind(
    client, keeper, records, mmol, kind, extra, field, message
):
    client.force_login(keeper)
    test = records["test"]
    data = {"name": "Typed component", "code": "TYPED", "kind": kind, "order": 9} | extra
    if data.pop("unit", None):
        data["unit"] = mmol.pk
    if data.pop("list", None):
        data["choice_list"] = records["list"].pk
    if kind == "numeric":
        data["unit"] = mmol.pk
    before = test.components.count()
    response = client.post(reverse("catalog:component-create", args=[test.pk]), data)
    assert response.status_code == 200
    assert message in response.context["form"].errors[field]
    assert 'value="Typed component"' in body(response)
    assert test.components.count() == before


def test_a_valid_numeric_component_appears_and_the_next_revision_is_in_force(
    client, keeper, records, mmol
):
    client.force_login(keeper)
    test = records["test"]
    number = test.current_revision.number
    response = client.post(
        reverse("catalog:component-create", args=[test.pk]),
        {
            "name": "Optical density",
            "code": "od",
            "kind": "numeric",
            "order": 10,
            "unit": mmol.pk,
            "decimals": 3,
        },
    )
    assert response.status_code == 302, body(response)[:500]
    assert response["Location"] == reverse("catalog:test-detail", args=[test.pk])
    test.refresh_from_db()
    assert test.current_revision.number == number + 1
    component = test.components.get(code="OD")
    assert (component.kind, component.decimals, component.unit) == ("numeric", 3, mmol)
    page = body(client.get(response["Location"]))
    assert "Optical density" in page and "Component added: Optical density" in page
    lines = test.current_revision.content["components"]
    assert [line["code"] for line in lines][-1] == "OD"
    assert len(lines) == 4


def test_the_component_form_defaults_the_print_order_to_the_next_free_one(client, keeper, records):
    client.force_login(keeper)
    form = client.get(reverse("catalog:component-create", args=[records["test"].pk])).context[
        "form"
    ]
    assert form.initial["order"] == 4


def test_the_component_edit_form_fixes_the_kind_and_the_list(client, keeper, records):
    client.force_login(keeper)
    test, component = records["test"], records["choice"]
    url = reverse("catalog:component-edit", args=[test.pk, component.pk])
    form = client.get(url).context["form"]
    assert form.fields["kind"].disabled and form.fields["choice_list"].disabled
    assert "code" not in form.fields
    number = test.current_revision.number
    other = create_choice_list(actor=keeper, code="OTHER-LIST", name="Other list")
    data = component_data(component, name="Reading", kind="numeric", choice_list=other.pk)
    response = client.post(url, data)
    assert response.status_code == 302, body(response)[:500]
    component.refresh_from_db()
    assert component.name == "Reading"
    assert component.kind == ResultKind.CHOICE and component.choice_list == records["list"]
    test.refresh_from_db()
    assert test.current_revision.number == number + 1
    page = body(client.get(response["Location"]))
    assert "Component changed: Reading" in page and "Correction" in page


def test_a_component_edit_drawn_before_another_change_is_refused(client, keeper, records):
    client.force_login(keeper)
    test, component = records["test"], records["choice"]
    url = reverse("catalog:component-edit", args=[test.pk, component.pk])
    stale = component_data(component, name="Typed meanwhile")
    Component.objects.filter(pk=component.pk).update(revision=2)
    page = body(client.post(url, stale))
    assert "This component changed. Reload and review the current record." in page
    assert 'value="Typed meanwhile"' in page
    component.refresh_from_db()
    assert component.name == "Interpretation"


def test_a_retired_component_leaves_the_next_revision_and_stays_on_the_page(
    client, keeper, records
):
    client.force_login(keeper)
    test, component = records["test"], records["numeric"]
    number = test.current_revision.number
    data = component_data(component, reason="Replaced by the index")
    data.pop("is_active")
    response = client.post(reverse("catalog:component-edit", args=[test.pk, component.pk]), data)
    assert response.status_code == 302, body(response)[:500]
    test.refresh_from_db()
    assert test.current_revision.number == number + 1
    codes = [line["code"] for line in test.current_revision.content["components"]]
    assert "TITRE-IDX" not in codes and codes == ["RESULT", "NOTE"]
    earlier = test.revisions.get(number=number).content["components"]
    assert "TITRE-IDX" in [line["code"] for line in earlier]
    page = body(client.get(response["Location"]))
    assert "Antibody index" in page and "Replaced by the index" in page


def test_a_component_cannot_be_added_to_a_retired_test(client, keeper, records):
    test = records["test"]
    update_test(
        actor=keeper,
        test_id=test.pk,
        expected_revision=test.revision,
        reason="Retired",
        is_active=False,
    )
    client.force_login(keeper)
    url = reverse("catalog:component-create", args=[test.pk])
    assert "is retired. Its components can be corrected" in body(client.get(url))
    response = client.post(url, {"name": "Late", "code": "LATE", "kind": "text", "order": 8})
    assert response.status_code == 200 and TEST_RETIRED in body(response)
    assert 'value="Late"' in body(response)
    assert not test.components.filter(code="LATE").exists()
    assert url not in body(client.get(reverse("catalog:test-detail", args=[test.pk])))


def test_a_revision_shows_what_was_frozen_and_says_when_it_is_not_in_force(client, keeper, records):
    client.force_login(keeper)
    test, component = records["test"], records["numeric"]
    earlier = test.current_revision.number
    response = client.post(
        reverse("catalog:component-edit", args=[test.pk, component.pk]),
        component_data(component, name="Antibody titre", reason="Plainer name"),
    )
    assert response.status_code == 302, body(response)[:500]
    test.refresh_from_db()
    old = body(client.get(reverse("catalog:test-revision", args=[test.pk, earlier])))
    assert "Antibody index" in old and "Antibody titre" not in old
    assert "A later revision of this test is in force. Orders made while this one" in old
    assert "Serology" in old and "Dog" in old and "Serum" in old and "2 business days" in old
    current_number = test.current_revision.number
    assert current_number == earlier + 1
    now = body(client.get(reverse("catalog:test-revision", args=[test.pk, current_number])))
    assert "Antibody titre" in now and "Antibody index" not in now
    assert "Orders made while this one was in force" not in now
    assert "Plainer name" in now


def test_a_test_changed_later_keeps_its_earlier_details_in_the_old_revision(
    client, keeper, records, serology, serum
):
    client.force_login(keeper)
    test = records["test"]
    first = test.current_revision.number
    data = posted_test(test, serology, serum, name="Renamed", turnaround="5 days")
    data["species"] = [test.species.get().pk]
    assert client.post(reverse("catalog:test-edit", args=[test.pk]), data).status_code == 302
    old = body(client.get(reverse("catalog:test-revision", args=[test.pk, first])))
    assert "Example antibody test" in old and "2 business days" in old
    assert "5 days" not in old


@pytest.fixture
def catalog_of_tests(keeper, antibody_test, whole_blood, cat, make_user):
    """The antibody test (serology, dog only, serum), a generic test with no species on whole
    blood in its own section, and a retired cat test."""
    other = Section.objects.create(code="HAEM", name="Haematology")
    generic = create_test(
        actor=keeper,
        code="GENERIC",
        name="Generic panel",
        section=other,
        specimen_types=[whole_blood],
    )
    add_component(actor=keeper, test_id=generic.pk, code="G-ONE", name="Cell count", kind="text")
    feline = create_test(
        actor=keeper,
        code="FELINE",
        name="Feline panel",
        section=other,
        species=[cat],
        specimen_types=[whole_blood],
    )
    update_test(
        actor=keeper,
        test_id=feline.pk,
        expected_revision=feline.revision,
        reason="Retired",
        is_active=False,
    )
    return {"antibody": antibody_test, "generic": generic, "feline": feline, "section": other}


def listed(client, **params):
    response = client.get(reverse("catalog:test-list"), params)
    assert response.status_code == 200
    return {test.code for test in response.context["page_obj"]}


def test_the_test_list_filters_by_section_species_specimen_type_status_and_search(
    client, keeper, catalog_of_tests, serology, serum, whole_blood, dog, cat
):
    client.force_login(keeper)
    assert listed(client) == {"AB-PANEL", "GENERIC", "FELINE"}
    assert listed(client, section=serology.pk) == {"AB-PANEL"}
    assert listed(client, section=catalog_of_tests["section"].pk) == {"GENERIC", "FELINE"}
    # A test that names no species is offered for any; a dog-only test is not offered for cats.
    assert listed(client, species=dog.pk) == {"AB-PANEL", "GENERIC"}
    assert listed(client, species=cat.pk) == {"GENERIC", "FELINE"}
    assert listed(client, specimen_type=serum.pk) == {"AB-PANEL"}
    assert listed(client, specimen_type=whole_blood.pk) == {"GENERIC", "FELINE"}
    assert listed(client, active="no") == {"FELINE"}
    assert listed(client, active="yes") == {"AB-PANEL", "GENERIC"}
    assert listed(client, active="yes", species=cat.pk) == {"GENERIC"}
    assert listed(client, q="cell count") == {"GENERIC"}
    assert listed(client, q="titre-idx") == {"AB-PANEL"}
    assert listed(client, q="nothing like this") == set()
    # An invalid filter shows no rows, never all.
    assert listed(client, section=999999) == set()


def test_a_search_matching_several_components_lists_the_test_once(client, keeper, antibody_test):
    client.force_login(keeper)
    response = client.get(reverse("catalog:test-list"), {"q": "i"})
    rows = [test.code for test in response.context["page_obj"]]
    assert rows == ["AB-PANEL"]
    detail = reverse("catalog:test-detail", args=[antibody_test.pk])
    assert body(response).count(f'href="{detail}') == 1


def test_the_test_list_counts_active_components(client, keeper, antibody_test):
    client.force_login(keeper)
    row = next(iter(client.get(reverse("catalog:test-list")).context["page_obj"]))
    assert row.active_components == 3


def test_a_keeper_creates_a_choice_list_adds_a_value_and_corrects_its_label(client, keeper):
    client.force_login(keeper)
    response = client.post(
        reverse("catalog:choice-list-create"), {"name": " Amount seen ", "code": " amount "}
    )
    assert response.status_code == 302, body(response)[:500]
    choice_list = ChoiceList.objects.get(code="AMOUNT")
    assert choice_list.name == "Amount seen"
    assert response["Location"] == reverse("catalog:choice-list-detail", args=[choice_list.pk])
    add = reverse("catalog:choice-value-create", args=[choice_list.pk])
    assert client.get(add).context["form"].initial["order"] == 1
    posted = client.post(add, {"label": "Few", "code": "few", "order": 1, "abnormal": "on"})
    assert posted.status_code == 302, body(posted)[:500]
    value = choice_list.values.get(code="FEW")
    assert value.abnormal and value.label == "Few"
    edit = reverse("catalog:choice-value-edit", args=[choice_list.pk, value.pk])
    form = client.get(edit).context["form"]
    assert form.fields["code"].disabled
    response = client.post(
        edit,
        {
            "expected_revision": value.revision,
            "reason": "Match the report wording",
            "label": "Few seen",
            "code": "CHANGED",
            "order": 1,
            "abnormal": "on",
            "is_active": "on",
        },
    )
    assert response.status_code == 302, body(response)[:500]
    value.refresh_from_db()
    assert (value.label, value.code, value.revision) == ("Few seen", "FEW", 2)
    page = body(client.get(posted["Location"]))
    assert "Value changed: Few seen" in page and "Match the report wording" in page
    assert "Few" in page and "Value added: Few" in page


def test_choice_list_forms_refuse_bad_input_and_stale_edits_and_keep_the_input(
    client, keeper, pos_neg
):
    client.force_login(keeper)
    taken = client.post(
        reverse("catalog:choice-list-create"), {"name": "Another list", "code": "pos-neg"}
    )
    assert taken.status_code == 200 and 'value="Another list"' in body(taken)
    assert ChoiceList.objects.count() == 1
    url = reverse("catalog:choice-list-edit", args=[pos_neg.pk])
    ChoiceList.objects.filter(pk=pos_neg.pk).update(revision=2)
    stale = client.post(
        url,
        {
            "expected_revision": 1,
            "reason": "Rename",
            "name": "Typed meanwhile",
            "is_active": "on",
        },
    )
    assert "This choice list changed. Reload and review the current record." in body(stale)
    assert 'value="Typed meanwhile"' in body(stale)
    value = pos_neg.values.get(code="NEG")
    ChoiceValue.objects.filter(pk=value.pk).update(revision=2)
    edit = reverse("catalog:choice-value-edit", args=[pos_neg.pk, value.pk])
    stale = client.post(
        edit,
        {"expected_revision": 1, "reason": "x", "label": "Typed meanwhile", "order": 1},
    )
    assert "This value changed. Reload and review the current record." in body(stale)
    assert 'value="Typed meanwhile"' in body(stale)
    assert not AuditEvent.objects.filter(action__in=("choicelist.updated", "choicevalue.updated"))


def test_a_value_cannot_be_added_to_a_retired_list(client, keeper, pos_neg):
    client.force_login(keeper)
    response = client.post(
        reverse("catalog:choice-list-edit", args=[pos_neg.pk]),
        {
            "expected_revision": pos_neg.revision,
            "reason": "No longer used",
            "name": pos_neg.name,
        },
    )
    assert response.status_code == 302, body(response)[:500]
    pos_neg.refresh_from_db()
    assert not pos_neg.is_active
    detail = body(client.get(response["Location"]))
    assert "This choice list is retired." in detail and "No longer used" in detail
    add = reverse("catalog:choice-value-create", args=[pos_neg.pk])
    assert add not in detail
    assert "is retired. Its values can be corrected" in body(client.get(add))
    refused = client.post(add, {"label": "Trace", "code": "TRACE", "order": 3})
    assert refused.status_code == 200 and LIST_RETIRED in body(refused)
    assert 'value="Trace"' in body(refused)
    assert not pos_neg.values.filter(code="TRACE").exists()


def test_the_choice_list_pages_filter_and_name_the_components_that_read_from_the_list(
    client, keeper, records
):
    client.force_login(keeper)
    retired = create_choice_list(actor=keeper, code="OLD", name="Old list")
    add_choice_value(actor=keeper, choice_list_id=retired.pk, code="ONE", label="Seen once")
    ChoiceList.objects.filter(pk=retired.pk).update(is_active=False)
    url = reverse("catalog:choice-list-list")

    def names(**params):
        page = client.get(url, params).context["page_obj"]
        return {choice_list.code for choice_list in page}

    assert names() == {"POS-NEG", "OLD"}
    assert names(active="no") == {"OLD"}
    assert names(active="yes") == {"POS-NEG"}
    assert names(q="seen once") == {"OLD"}
    assert names(q="e") == {"POS-NEG", "OLD"}
    detail = body(client.get(reverse("catalog:choice-list-detail", args=[records["list"].pk])))
    assert "Example antibody test" in detail and "Interpretation" in detail


@pytest.fixture
def many_rows(db, keeper, serology, serum, dog):
    def make(start, stop):
        for n in range(start, stop):
            test = Test.objects.create(code=f"T{n}", name=f"Test {n}", section=serology)
            test.specimen_types.add(serum)
            test.species.add(dog)
            Component.objects.create(
                test=test, code=f"C{n}", name=f"Component {n}", kind=ResultKind.TEXT, order=1
            )
            choice_list = ChoiceList.objects.create(code=f"L{n}", name=f"List {n}")
            ChoiceValue.objects.create(choice_list=choice_list, code="V", label="Value", order=1)

    return make


@pytest.mark.parametrize("name", ("test-list", "choice-list-list"))
def test_list_pages_keep_a_query_budget(client, keeper, many_rows, name):
    """The number of queries does not grow with the rows shown."""
    many_rows(0, 3)
    client.force_login(keeper)
    url = reverse(f"catalog:{name}")
    client.get(url, {"per_page": 50})  # the page size is saved once
    with CaptureQueriesContext(connection) as few:
        assert client.get(url, {"per_page": 50}).status_code == 200
    many_rows(3, 60)
    with CaptureQueriesContext(connection) as many:
        response = client.get(url, {"per_page": 50})
    assert len(response.context["page_obj"]) == 50
    assert len(many) == len(few)
