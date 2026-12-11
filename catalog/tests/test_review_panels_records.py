"""Independent review of panels (2026-12-11): the panel records against their service, their pages
and the database. Typed arguments (rule 10): a record given where a test or species is wanted must
be of that model. No-change saves (rule 12). A reactivated panel whose name another active panel
took. Malformed addresses and posts are never a server error."""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from animals.models import Species
from catalog.lab_tests import create_test
from catalog.models import Panel, PanelRevision
from catalog.panels import create_panel, update_panel
from catalog.services import NO_CHANGE
from core.models import AuditEvent

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db


@pytest.fixture
def make_lab_test(keeper, serology, serum):
    def make(code, name, **values):
        return create_test(
            actor=keeper, code=code, name=name, section=serology, specimen_types=[serum], **values
        )

    return make


@pytest.fixture
def glucose(make_lab_test):
    return make_lab_test("GLU", "Glucose")


@pytest.fixture
def urea(make_lab_test):
    return make_lab_test("UREA", "Urea")


@pytest.fixture
def wellness(keeper, glucose, urea, dog):
    return create_panel(
        actor=keeper,
        code="WELLNESS",
        name="Canine wellness screen",
        tests=[glucose, urea],
        species=[dog],
    )


def change(actor, panel, reason="Reviewed", **data):
    return update_panel(
        actor=actor,
        panel_id=panel.pk,
        expected_revision=Panel.objects.get(pk=panel.pk).revision,
        reason=reason,
        **data,
    )


def counts():
    return Panel.objects.count(), PanelRevision.objects.count(), AuditEvent.objects.count()


# --- Rule 10: a record of another model is not taken for its id ---------------------------------


def test_a_species_given_as_a_test_is_refused_not_taken_for_a_test_of_the_same_id(
    keeper, glucose, urea, cat
):
    # A species record whose id happens to be a test's id.
    impostor = Species.objects.filter(pk=urea.pk).first() or Species.objects.create(
        pk=urea.pk, code="IMPOSTOR", common_name="Impostor"
    )
    before = counts()
    with pytest.raises(ValidationError):
        create_panel(actor=keeper, code="MIXUP", name="Mix-up panel", tests=[glucose, impostor])
    assert counts() == before


def test_an_update_given_a_species_as_a_test_is_refused(keeper, wellness, glucose, urea):
    impostor = Species.objects.filter(pk=urea.pk).first() or Species.objects.create(
        pk=urea.pk, code="IMPOSTOR", common_name="Impostor"
    )
    before = counts()
    with pytest.raises(ValidationError):
        change(keeper, wellness, tests=[impostor])
    assert counts() == before


@pytest.mark.parametrize("species", [False, 0, {}, ""])
def test_species_that_are_not_a_collection_are_refused_not_read_as_every_species(
    keeper, glucose, species
):
    before = counts()
    with pytest.raises(ValidationError):
        create_panel(
            actor=keeper, code="FALSY", name="Falsy panel", tests=[glucose], species=species
        )
    assert counts() == before


@pytest.mark.parametrize("species", [False, 0, {}, ""])
def test_an_update_with_falsy_species_is_refused_not_read_as_every_species(
    keeper, wellness, species
):
    before = counts()
    with pytest.raises(ValidationError):
        change(keeper, wellness, species=species)
    assert counts() == before
    assert list(Panel.objects.get(pk=wellness.pk).species.values_list("code", flat=True)) == ["DOG"]


# --- Rule 12: no-change saves --------------------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [
        {"name": "  Canine wellness screen  "},
        {"is_active": True},
        {"code": "wellness"},
        {"tests": "reversed"},
        {"tests": "repeated"},
        {"species": "repeated"},
    ],
)
def test_a_save_that_changes_nothing_is_refused(keeper, wellness, glucose, urea, dog, data):
    if data.get("tests") == "reversed":
        data = {"tests": [urea.pk, glucose.pk]}
    elif data.get("tests") == "repeated":
        data = {"tests": [glucose, urea, glucose.pk]}
    elif data.get("species") == "repeated":
        data = {"species": [dog, dog.pk]}
    before = counts()
    with pytest.raises(ValidationError) as exc:
        change(keeper, wellness, **data)
    assert NO_CHANGE in exc.value.messages
    assert counts() == before


# --- Names and statuses ---------------------------------------------------------------------------


def test_reactivating_a_panel_whose_name_another_active_panel_took_is_a_message(
    keeper, wellness, glucose
):
    change(keeper, wellness, is_active=False)
    create_panel(actor=keeper, code="WELL2", name="canine WELLNESS screen", tests=[glucose])
    before = counts()
    with pytest.raises(ValidationError):
        change(keeper, wellness, is_active=True)
    assert counts() == before


def test_reactivating_on_the_page_whose_name_another_took_is_a_form_error(
    client, keeper, wellness, glucose, urea
):
    change(keeper, wellness, is_active=False)
    create_panel(actor=keeper, code="WELL2", name="Canine wellness screen", tests=[glucose])
    assert client.login(username=keeper.username, password=PASSWORD)
    panel = Panel.objects.get(pk=wellness.pk)
    response = client.post(
        reverse("catalog:panel-edit", kwargs={"pk": panel.pk}),
        {
            "name": panel.name,
            "tests": [glucose.pk, urea.pk],
            "species": list(panel.species.values_list("pk", flat=True)),
            "is_active": "on",
            "expected_revision": panel.revision,
            "reason": "Back in use",
        },
    )
    assert response.status_code == 200
    assert response.context["form"].errors
    assert Panel.objects.get(pk=wellness.pk).is_active is False


# --- Pages: malformed addresses and posts ---------------------------------------------------


@pytest.fixture
def signed_in(client, keeper):
    assert client.login(username=keeper.username, password=PASSWORD)
    return client


@pytest.mark.parametrize(
    "path",
    [
        "/catalog/panels/99999999999999999999/",
        "/catalog/panels/99999999999999999999/edit/",
        "/catalog/panels/1/revisions/99999999999999999999/",
        "/catalog/panels/99999999999999999999/revisions/1/",
    ],
)
def test_an_out_of_range_address_is_not_found(signed_in, wellness, path):
    assert signed_in.get(path).status_code == 404


@pytest.mark.parametrize(
    "query",
    [
        "?species=abc",
        "?species=99999999999999999999",
        "?active=maybe",
        "?sort=nonsense",
        "?page=99999999999999999999",
        "?q=%00",
    ],
)
def test_the_list_takes_any_query_without_a_server_error(signed_in, wellness, query):
    assert signed_in.get(reverse("catalog:panel-list") + query).status_code in (200, 302)


@pytest.mark.parametrize(
    "tests",
    [["abc"], ["99999999999999999999"], ["-1"], [""], []],
)
def test_a_malformed_test_choice_is_a_form_error(signed_in, wellness, tests):
    before = counts()
    response = signed_in.post(
        reverse("catalog:panel-create"), {"name": "Posted", "code": "POSTED", "tests": tests}
    )
    assert response.status_code == 200
    assert counts() == before


@pytest.mark.parametrize("revision", ["abc", "99999999999999999999", "-1", ""])
def test_a_malformed_revision_on_edit_is_a_form_error(signed_in, wellness, glucose, revision):
    before = counts()
    response = signed_in.post(
        reverse("catalog:panel-edit", kwargs={"pk": wellness.pk}),
        {
            "name": "Changed",
            "tests": [glucose.pk],
            "is_active": "on",
            "expected_revision": revision,
            "reason": "Typed",
        },
    )
    assert response.status_code == 200
    assert counts() == before


def test_a_page_save_that_changes_nothing_is_a_form_error(signed_in, wellness, glucose, urea, dog):
    before = counts()
    response = signed_in.post(
        reverse("catalog:panel-edit", kwargs={"pk": wellness.pk}),
        {
            "name": wellness.name,
            "tests": [glucose.pk, urea.pk],
            "species": [dog.pk],
            "is_active": "on",
            "expected_revision": Panel.objects.get(pk=wellness.pk).revision,
            "reason": "Nothing really",
        },
    )
    assert response.status_code == 200
    assert NO_CHANGE in str(response.context["form"].errors)
    assert counts() == before
