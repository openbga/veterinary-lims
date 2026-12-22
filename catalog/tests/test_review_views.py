"""Request-level checks for the test catalog using synthetic laboratory records."""

from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.management import call_command
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from animals.services import update_species
from catalog.choice_lists import (
    add_choice_value,
    create_choice_list,
    update_choice_list,
    update_choice_value,
)
from catalog.lab_tests import add_component, create_test, update_component
from catalog.models import ChoiceList, ChoiceValue, Component, Test, TestRevision
from catalog.services import update_section, update_specimen_type, update_unit
from core.models import Announcement, AuditEvent

from .conftest import KEEPERS, READERS

pytestmark = pytest.mark.django_db


def catalog_url(name, *args):
    return reverse(f"catalog:{name}", args=args)


@dataclass(frozen=True)
class Edit:
    url: str
    record: Test | Component | ChoiceList | ChoiceValue
    field: str
    data: dict
    action: str


@pytest.fixture
def edits(antibody_test, pos_neg):
    component = antibody_test.components.get(code="RESULT")
    value = pos_neg.values.get(code="NEG")
    return {
        "test": Edit(
            catalog_url("test-edit", antibody_test.pk),
            antibody_test,
            "name",
            {
                "section": antibody_test.section_id,
                "specimen_types": list(antibody_test.specimen_types.values_list("pk", flat=True)),
                "species": list(antibody_test.species.values_list("pk", flat=True)),
                "turnaround": antibody_test.turnaround,
            },
            "test.updated",
        ),
        "component": Edit(
            catalog_url("component-edit", antibody_test.pk, component.pk),
            component,
            "name",
            {"order": component.order},
            "component.updated",
        ),
        "list": Edit(
            catalog_url("choice-list-edit", pos_neg.pk),
            pos_neg,
            "name",
            {},
            "choicelist.updated",
        ),
        "value": Edit(
            catalog_url("choice-value-edit", pos_neg.pk, value.pk),
            value,
            "label",
            {"order": value.order},
            "choicevalue.updated",
        ),
    }


def edit_data(edit, text="Corrected example wording"):
    return edit.data | {
        edit.field: text,
        "reason": "Use the current report wording",
        "is_active": "on",
        "expected_revision": edit.record.revision,
    }


def catalog_state():
    return tuple(
        list(model.objects.order_by("pk").values())
        for model in (
            Test,
            Test.species.through,
            Test.specimen_types.through,
            Component,
            ChoiceList,
            ChoiceValue,
            TestRevision,
            AuditEvent,
        )
    )


def assert_login_redirect(response, destination):
    assert response.status_code == 302
    location = urlsplit(response["Location"])
    assert location.path == reverse("account_login")
    assert parse_qs(location.query)["next"] == [destination]


@pytest.mark.parametrize(
    "role", (*READERS, "visitor", "portal", "roleless", "superuser", "inactive")
)
def test_catalog_request_permissions_with_valid_posts(client, make_user, clinic, edits, role):
    if role != "visitor":
        flags = {
            "portal": {"client": clinic},
            "superuser": {"is_superuser": True, "is_staff": True},
            "inactive": {"is_active": False},
        }
        groups = [role] if role in READERS else ["supervisor"] if role == "inactive" else []
        client.force_login(make_user(f"catalog-{role}", *groups, **flags.get(role, {})))

    test, choice_list = edits["test"].record, edits["list"].record
    read_routes = (
        catalog_url("test-list"),
        catalog_url("test-detail", test.pk),
        catalog_url("test-revision", test.pk, test.current_revision.number),
        catalog_url("choice-list-list"),
        catalog_url("choice-list-detail", choice_list.pk),
    )
    creates = (
        (
            catalog_url("test-create"),
            {
                "code": "QA-NEW",
                "name": "New example test",
                "section": test.section_id,
                "specimen_types": edits["test"].data["specimen_types"],
            },
            "test.created",
        ),
        (
            catalog_url("component-create", test.pk),
            {"code": "QA-NEW", "name": "New example component", "kind": "text", "order": 10},
            "component.created",
        ),
        (
            catalog_url("choice-list-create"),
            {"code": "QA-NEW", "name": "New example list"},
            "choicelist.created",
        ),
        (
            catalog_url("choice-value-create", choice_list.pk),
            {"code": "QA-NEW", "label": "New example value", "order": 10},
            "choicevalue.created",
        ),
    )

    before = catalog_state()
    for url in read_routes:
        responses = (
            (client.get(url), (200,)),
            (client.post(url, {"name": "Unsaved example text"}), (200, 405)),
        )
        for response, statuses in responses:
            if role in {"visitor", "inactive"}:
                assert_login_redirect(response, url)
            elif role in READERS:
                assert response.status_code in statuses, url
            else:
                assert response.status_code == 403, url
    assert catalog_state() == before

    for url, data, action in (*creates, *((e.url, edit_data(e), e.action) for e in edits.values())):
        page = client.get(url)
        submitted = client.post(url, data)
        if role in {"visitor", "inactive"}:
            assert_login_redirect(page, url)
            assert_login_redirect(submitted, url)
        elif role in KEEPERS:
            assert page.status_code == 200, url
            assert submitted.status_code == 302, (url, submitted.context["form"].errors)
            assert (
                AuditEvent.objects.filter(action=action, actor__username=f"catalog-{role}").count()
                == 1
            )
        else:
            assert page.status_code == 403, url
            assert submitted.status_code == 403, url
    if role not in KEEPERS:
        assert catalog_state() == before


@pytest.mark.parametrize("role", READERS)
def test_parent_paths_scope_children_and_revision_numbers(
    client, make_user, keeper, edits, whole_blood, role
):
    test = edits["test"].record
    other_test = create_test(
        actor=keeper,
        code="QA-OTHER",
        name="Other test",
        section=test.section,
        specimen_types=[whole_blood],
    )
    other_list = create_choice_list(actor=keeper, code="QA-OTHER", name="Other list")
    client.force_login(make_user(f"scope-{role}", role))
    combined = (
        (catalog_url("component-edit", other_test.pk, edits["component"].record.pk), "component"),
        (catalog_url("choice-value-edit", other_list.pk, edits["value"].record.pk), "value"),
    )
    before = catalog_state()
    for url, key in combined:
        status = 404 if role in KEEPERS else 403
        assert client.get(url).status_code == status
        assert client.post(url, edit_data(edits[key])).status_code == status
    only_on_first_test = test.current_revision.number
    assert client.get(catalog_url("test-revision", test.pk, only_on_first_test)).status_code == 200
    other_revision = catalog_url("test-revision", other_test.pk, only_on_first_test)
    assert client.get(other_revision).status_code == 404
    assert client.post(other_revision, {"number": only_on_first_test}).status_code in (404, 405)
    assert catalog_state() == before


@pytest.mark.parametrize("key", ("test", "component", "list", "value"))
def test_two_open_edit_forms_preserve_the_saved_change_and_refuse_stale_input(
    client, make_user, keeper, edits, key
):
    edit = edits[key]
    editor = make_user("second-editor", "admin")
    other_browser = Client()
    client.force_login(keeper)
    other_browser.force_login(editor)
    stale_response = client.get(edit.url)
    stale_revision = stale_response.context["form"]["expected_revision"].value()
    fresh_revision = other_browser.get(edit.url).context["form"]["expected_revision"].value()
    assert stale_revision == fresh_revision == edit.record.revision

    first_save = edit_data(edit, "First editor wording") | {"expected_revision": fresh_revision}
    assert other_browser.post(edit.url, first_save).status_code == 302
    saved = AuditEvent.objects.get(action=edit.action, actor=editor)
    assert saved.after[edit.field] == "First editor wording"
    assert saved.before[edit.field] == getattr(edit.record, edit.field)
    assert saved.reason == first_save["reason"]
    before_replays = catalog_state()

    second_save = edit_data(edit, "Second editor wording") | {"expected_revision": stale_revision}
    for payload in (second_save, second_save | {"reason": ""}):
        response = client.post(edit.url, payload)
        assert response.status_code == 200
        form = response.context["form"]
        assert any(
            "Reload and review the current record" in error for error in form.non_field_errors()
        )
        assert form[edit.field].value() == "Second editor wording"
        assert str(form["expected_revision"].value()) == str(stale_revision)
    for bad_revision in ("", "not a revision"):
        response = client.post(edit.url, second_save | {"expected_revision": bad_revision})
        assert response.status_code == 200
        assert "expected_revision" in response.context["form"].errors
    assert catalog_state() == before_replays


def test_edit_posts_only_change_fields_that_belong_to_the_form(client, keeper, edits, serum):
    client.force_login(keeper)
    test, choice_list = edits["test"].record, edits["list"].record
    other_test = create_test(
        actor=keeper,
        code="QA-OTHER",
        name="Other test",
        section=test.section,
        specimen_types=[serum],
    )
    other_list = create_choice_list(actor=keeper, code="QA-OTHER", name="Other list")
    frozen = test.current_revision
    extras = {
        "test": {"code": "DIFFERENT", "current_revision": other_test.current_revision_id},
        "component": {
            "code": "DIFFERENT",
            "test": other_test.pk,
            "kind": "text",
            "choice_list": other_list.pk,
        },
        "list": {"code": "DIFFERENT"},
        "value": {"code": "DIFFERENT", "choice_list": other_list.pk},
    }
    for key, edit in edits.items():
        original_code = edit.record.code
        response = client.post(edit.url, edit_data(edit) | extras[key])
        assert response.status_code == 302, (key, response.context["form"].errors)
        edit.record.refresh_from_db()
        assert edit.record.code == original_code
        assert getattr(edit.record, edit.field) == "Corrected example wording"
        assert AuditEvent.objects.filter(action=edit.action, actor=keeper).count() == 1
    component, value = edits["component"].record, edits["value"].record
    assert (component.test_id, component.kind, component.choice_list_id) == (
        test.pk,
        "choice",
        choice_list.pk,
    )
    assert value.choice_list_id == choice_list.pk
    test.refresh_from_db()
    assert test.current_revision.number == frozen.number + 2
    assert test.current_revision.test_id == test.pk
    assert TestRevision.objects.get(pk=frozen.pk).content == frozen.content


def test_removing_the_keeper_role_after_the_form_opens_prevents_a_save(client, make_user, edits):
    editor = make_user("review-downgraded-keeper", "supervisor", "technologist")
    client.force_login(editor)
    edit = edits["component"]
    assert client.get(edit.url).status_code == 200
    editor.groups.remove(editor.groups.get(name="supervisor"))
    before = catalog_state()
    assert client.get(catalog_url("test-detail", edit.record.test_id)).status_code == 200
    assert client.post(edit.url, edit_data(edit)).status_code == 403
    assert catalog_state() == before


REFERENCE_RETIREMENTS = (
    ("section", "serology", update_section, "section_id"),
    ("species", "dog", update_species, "species_id"),
    ("specimen_types", "serum", update_specimen_type, "specimen_type_id"),
    ("unit", "mmol", update_unit, "unit_id"),
    ("choice_list", "pos_neg", update_choice_list, "choice_list_id"),
)


def retire_reference(actor, record, update, id_field):
    update(
        actor=actor,
        expected_revision=record.revision,
        reason="Retire example reference data",
        is_active=False,
        **{id_field: record.pk},
    )


@pytest.mark.parametrize(("field", "fixture", "update", "id_field"), REFERENCE_RETIREMENTS)
def test_a_new_catalog_record_cannot_use_a_reference_retired_after_its_form_opens(
    client,
    make_user,
    keeper,
    antibody_test,
    serology,
    serum,
    dog,
    request,
    field,
    fixture,
    update,
    id_field,
):
    reference = request.getfixturevalue(fixture)
    client.force_login(keeper)
    if field in {"unit", "choice_list"}:
        url = catalog_url("component-create", antibody_test.pk)
        data = {"name": "New example line", "code": "QA-LINE", "order": 10, field: reference.pk}
        data |= {"kind": "numeric", "decimals": 2} if field == "unit" else {"kind": "choice"}
    else:
        url = catalog_url("test-create")
        data = {
            "name": "New example panel",
            "code": "QA-PANEL",
            "section": serology.pk,
            "specimen_types": [serum.pk],
            "species": [dog.pk],
        }
    opened = client.get(url)
    assert opened.status_code == 200
    assert opened.context["form"].fields[field].queryset.filter(pk=reference.pk).exists()
    retire_reference(make_user("reference-keeper", "admin"), reference, update, id_field)
    reference.refresh_from_db()
    assert not reference.is_active
    before = catalog_state()
    response = client.post(url, data)
    assert response.status_code == 200
    assert field in response.context["form"].errors
    assert response.context["form"]["name"].value() == data["name"]
    assert catalog_state() == before


def test_existing_records_can_keep_the_references_they_used_before_retirement(
    client,
    keeper,
    request,
    edits,
):
    for _, fixture, update, id_field in REFERENCE_RETIREMENTS:
        retire_reference(keeper, request.getfixturevalue(fixture), update, id_field)
    client.force_login(keeper)
    test = edits["test"]
    component = edits["component"]
    numeric = test.record.components.get(code="TITRE-IDX")
    numeric_url = catalog_url("component-edit", test.record.pk, numeric.pk)
    numeric_data = {
        "name": "Corrected numeric label",
        "order": numeric.order,
        "unit": numeric.unit_id,
        "decimals": numeric.decimals,
        "is_active": "on",
        "expected_revision": numeric.revision,
        "reason": "Keep the unit in use on this result",
    }
    assert client.post(test.url, edit_data(test)).status_code == 302
    assert client.post(component.url, edit_data(component)).status_code == 302
    assert client.post(numeric_url, numeric_data).status_code == 302
    test.record.refresh_from_db()
    component.record.refresh_from_db()
    numeric.refresh_from_db()
    assert test.record.section_id == test.data["section"]
    assert (
        list(test.record.specimen_types.values_list("pk", flat=True)) == test.data["specimen_types"]
    )
    assert list(test.record.species.values_list("pk", flat=True)) == test.data["species"]
    assert component.record.choice_list_id == edits["list"].record.pk
    assert numeric.unit_id == numeric_data["unit"]


@pytest.mark.parametrize("key", ("test", "list"))
def test_a_new_child_is_refused_if_its_parent_retires_after_the_form_opens(
    client, make_user, keeper, edits, key
):
    parent = edits[key]
    if key == "test":
        url = catalog_url("component-create", parent.record.pk)
        payload = {"kind": "text", "name": "New example line"}
        field = "name"
    else:
        url = catalog_url("choice-value-create", parent.record.pk)
        payload = {"label": "New example answer"}
        field = "label"
    client.force_login(keeper)
    form = client.get(url).context["form"]
    assert form.initial["order"] > 0
    payload |= {"code": "QA-RETIRED", "order": form.initial["order"]}
    other_browser = Client()
    other_browser.force_login(make_user("retiring-keeper", "admin"))
    retired = edit_data(parent, getattr(parent.record, parent.field))
    retired.pop("is_active")
    assert other_browser.post(parent.url, retired).status_code == 302
    parent.record.refresh_from_db()
    assert not parent.record.is_active
    before = catalog_state()
    response = client.post(url, payload)
    assert response.status_code == 200
    bound = response.context["form"]
    assert any("is retired" in error for error in bound.non_field_errors())
    assert bound[field].value() == payload[field]
    assert catalog_state() == before


@pytest.mark.parametrize("key", ("component", "value"))
def test_catalog_history_displays_before_after_and_reason_as_text(client, keeper, edits, key):
    edit = edits[key]
    client.force_login(keeper)
    old = "<em>Earlier & provisional</em>"
    new = "<strong>Confirmed & final</strong>"
    reason = '<span title="example">Use the approved wording</span>'
    assert client.post(edit.url, edit_data(edit, old)).status_code == 302
    edit.record.refresh_from_db()
    saved = client.post(edit.url, edit_data(edit, new) | {"reason": reason})
    assert saved.status_code == 302
    response = client.get(saved["Location"])
    history = (
        response.content.decode()
        .split('<ol class="vr-timeline"', 1)[1]
        .split(">", 1)[1]
        .split("</ol>", 1)[0]
    )
    assert f'<del class="vr-prior">{escape(old)}</del>' in history
    for value in (old, new, reason):
        assert escape(value) in history
        assert value not in history
    assert keeper.get_full_name() in history


@pytest.mark.parametrize("name", ("test-list", "choice-list-list"))
def test_filtered_list_counts_active_children_and_uses_constant_queries(
    client, keeper, make_user, serology, serum, dog, cat, name
):
    client.force_login(make_user("review-list-reader", "technologist"))

    def populate(number, species):
        code = f"QA-{number}"
        if name == "test-list":
            parent = create_test(
                actor=keeper,
                code=code,
                name=f"Panel {number}",
                section=serology,
                specimen_types=[serum],
                species=species,
            )
            for order in (1, 2, 3):
                child = add_component(
                    actor=keeper,
                    test_id=parent.pk,
                    code=f"C-{order}",
                    name=f"Named line {order}",
                    kind="text",
                    order=order,
                )
            update_component(
                actor=keeper,
                component_id=child.pk,
                expected_revision=child.revision,
                reason="This printed line is retired",
                is_active=False,
            )
        else:
            parent = create_choice_list(actor=keeper, code=code, name=f"List {number}")
            for order in (1, 2, 3):
                child = add_choice_value(
                    actor=keeper,
                    choice_list_id=parent.pk,
                    code=f"V-{order}",
                    label=f"Named answer {order}",
                    order=order,
                )
            update_choice_value(
                actor=keeper,
                choice_value_id=child.pk,
                expected_revision=child.revision,
                reason="This answer is retired",
                is_active=False,
            )

    url = catalog_url(name)
    params = {"q": "Named", "active": "yes"}
    if name == "test-list":
        params |= {
            "species": dog.pk,
            "section": serology.pk,
            "specimen_type": serum.pk,
            "sort": "-components",
        }
        count_field = "active_components"
    else:
        params["sort"] = "-values"
        count_field = "active_values"

    def measured_rows(expected):
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url, params)
        assert response.status_code == 200
        page = response.context["page_obj"]
        assert page.paginator.count == len(expected)
        assert [(row.code, getattr(row, count_field)) for row in page] == expected
        return len(queries)

    populate(1, [dog])
    client.get(url, params)
    few_queries = measured_rows([("QA-1", 2)])
    for number in range(2, 7):
        populate(number, [] if number != 6 else [cat])
    count = 5 if name == "test-list" else 6
    assert measured_rows([(f"QA-{number}", 2) for number in range(1, count + 1)]) == few_queries

    retired_match = client.get(
        url, params | {"q": "Named line 3" if name == "test-list" else "Named answer 3"}
    )
    assert retired_match.context["page_obj"].paginator.count == count
    invalid = client.get(url, params | {"active": "archived"})
    assert invalid.status_code == 200
    assert "active" in invalid.context["filter_form"].errors
    assert invalid.context["page_obj"].paginator.count == 0


@pytest.mark.usefixtures("before_turnaround_announcement")
def test_demo_sign_in_announcement_names_the_catalog_maintenance_role(client, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "example-public-demo-4729")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "example-admin-demo-8327")
    call_command("seed_demo", announce_accounts=True, verbosity=0)
    notice = Announcement.objects.get(title="Demo accounts")
    lines = dict(
        line.split("**: ", 1) for line in notice.body.splitlines() if line.startswith("**")
    )
    # Joined with the accessions and code maps items: the catalog's maintenance role is still named.
    assert lines["**demo_supervisor"].endswith(
        "units, tests, choice lists, accessions and code maps"
    )
    for account in ("demo_technologist", "demo_pathologist", "demo_billing"):
        assert lines[f"**{account}"].endswith(
            "reads client organizations, reference data and accessions"
        )
    assert "**demo_admin" not in lines
    login = client.get(reverse("account_login"))
    assert login.status_code == 200
    assert b"units, tests, choice lists, accessions and code maps" in login.content
