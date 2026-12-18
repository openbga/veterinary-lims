"""Synthetic administrative forms on an accession and their use on real test orders."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from threading import Barrier
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError, connection, connections, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.derived import add_derived_specimen
from accessions.models import Accession, AccessionCounter, OfficialDeclaration, OfficialOrder
from accessions.official import record_official_form
from accessions.official_forms import choice
from accessions.order_models import OrderedTest
from accessions.services import cancel_accession, correct_accession
from accessions.specimens import correct_specimen
from animals.models import Animal
from catalog.lab_tests import add_component, create_test, update_test
from catalog.models import Test, TestRevision
from catalog.panels import create_panel
from catalog.tests.method_helpers import add_evidence, approve, approve_for_orders
from catalog.tests.method_helpers import record as record_method
from core.models import AccessRecord, AuditEvent

from .order_fixtures import cancel, place
from .test_order_panels import order_from
from .test_order_views import drawn, order_data, order_url
from .test_views import correct_data, receive_data, receive_url, row

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db

POLICY = {
    "number": "DEMO-7",
    "edition": "Example A",
    "max_days": 2,
    "required_fields": ["description", "markings"],
}
DETAILS = {"serial": "DEMO-0009", "description": "Synthetic gray coat", "no_markings": True}


@pytest.fixture
def official(sup, clinpath, serum):
    test = create_test(
        actor=sup,
        code="PAPER",
        name="Example paperwork",
        section=clinpath,
        specimen_types=[serum],
        official_form=POLICY,
    )
    add_component(actor=sup, test_id=test.pk, code="RESULT", name="Example entry", kind="text")
    approve_for_orders(sup, test)
    return test


def change(test, actor, policy):
    return update_test(
        actor=actor,
        test_id=test.pk,
        expected_revision=test.revision,
        official_form=policy,
        reason="New office instructions",
    )


def intent(test, day, **overrides):
    return {
        "test_id": test.pk,
        "revision": test.current_revision.number,
        "drawn_on": day,
        **DETAILS,
        **overrides,
    }


def later(actor, accession, test, **values):
    return record_official_form(
        actor=actor,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        subject_id=accession.subjects.get().pk,
        reason="New request on file",
        **intent(test, accession.collected_on, **values),
    )


def test_ordinary_revision_is_unchanged_and_components_inherit_policy(
    make_test, clinpath, serum, sup, tech
):
    test = make_test("FIRST", "Office example", clinpath, [], [serum])
    old = test.current_revision
    assert "official_form" not in old.content["test"]
    with pytest.raises(PermissionDenied):
        change(test, tech, POLICY)
    updated = change(test, sup, POLICY)
    assert updated.official_form == POLICY
    add_component(actor=sup, test_id=test.pk, code="ENTRY", name="Another entry", kind="text")
    updated.refresh_from_db()
    assert updated.current_revision.official_form == POLICY
    assert change(updated, sup, None).official_form is None
    assert TestRevision.objects.get(pk=old.pk).content == old.content
    assert updated.current_revision.content["test"]["official_form"] == POLICY
    assert AuditEvent.objects.filter(
        action="test.updated", after__official_form=POLICY, actor=sup
    ).exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("revision_id", [0, 50_000])
@pytest.mark.parametrize("change", ["rename", "add_component", "remove"])
def test_imported_revision_keeps_its_policy_until_removed(official, sup, revision_id, change):
    first = official.current_revision
    original = first.content
    with transaction.atomic():
        imported = TestRevision.objects.create(
            pk=revision_id,
            test=official,
            number=first.number + 1,
            content=original,
            created_by=sup,
            reason="Import catalog history",
        )
        official.current_revision = imported
        official.save(update_fields=["current_revision"])
    official.refresh_from_db()
    assert official.current_revision_id == revision_id
    policy_before = official.official_form

    reason = "Update catalog details"
    removing = change == "remove"
    expected_policy = None if removing else POLICY
    if change == "add_component":
        add_component(
            actor=sup, test_id=official.pk, name="Note", code="NOTE", kind="text", reason=reason
        )
        event = AuditEvent.objects.get(action="component.created", reason=reason)
    else:
        details = {"official_form": None} if removing else {"name": "Renamed form register"}
        update_test(
            actor=sup,
            test_id=official.pk,
            expected_revision=official.revision,
            reason=reason,
            **details,
        )
        event = AuditEvent.objects.get(action="test.updated", reason=reason)
        assert event.before["official_form"] == POLICY
        assert event.after["official_form"] == expected_policy

    official.refresh_from_db()
    imported.refresh_from_db()
    current = official.current_revision
    assert policy_before == POLICY
    assert official.official_form == current.official_form == expected_policy
    assert imported.content == original
    assert current.number == imported.number + 1 == event.after["test_revision"]
    if removing:
        assert current.content["official_form_removed_from"] == imported.pk
    else:
        assert "official_form_removed_from" not in current.content


@pytest.mark.parametrize(
    "invalid",
    [
        {"number": "  "},
        {"edition": "\u200b"},
        {"max_days": -1},
        {"max_days": 0.5},
        {"max_days": True},
        {"max_days": None},
        {"required_fields": "owner"},
        {"required_fields": ["other"]},
        {"required_fields": ["owner", "owner"]},
        {"extra": "surprise"},
    ],
)
def test_incomplete_policy_is_never_saved(official, sup, invalid):
    with pytest.raises(ValidationError):
        change(official, sup, {**POLICY, **invalid})
    assert official.revisions.count() == 3  # test, component, method approval


def test_catalog_form_and_history_show_only_the_revision_selected(client, sup, official, serum):
    client.force_login(sup)
    url = reverse("catalog:test-edit", args=[official.pk])
    data = dict(
        name=official.name,
        section=official.section_id,
        specimen_types=[serum.pk],
        is_active="on",
        expected_revision=official.revision,
        reason="Change the form",
        official="on",
        form_number="NEW-3",
        edition="Edition B",
        max_days="",
        required_fields=["owner"],
    )
    response = client.post(url, data)
    assert "max_days" in response.context["form"].errors
    assert client.post(url, {**data, "max_days": "0"}).status_code == 302
    assert client.get(url).context["form"].initial["max_days"] == 0
    old = client.get(reverse("catalog:test-revision", args=[official.pk, 2])).content.decode()
    assert "DEMO-7" in old and "NEW-3" not in old
    page = client.get(reverse("catalog:test-detail", args=[official.pk])).content.decode()
    assert "NEW-3" in page and "DEMO-7" in page and "Change the form" in page


def test_refusal_rolls_back_the_whole_submission_including_new_animals(
    receive, official, rex, clinic, dog, today
):
    count = AuditEvent.objects.count()
    for invalid in (
        {"description": "\u00a0"},
        {"no_markings": False},
        {"no_markings": "false"},
        {"markings": "Star"},
        {"drawn_on": today + timedelta(days=1)},
        {"drawn_on": today - timedelta(days=3)},
        {"drawn_on": datetime.now(UTC)},
        {"serial": " "},
        {"revision": 1},
        {"new_animal": True},
    ):
        with pytest.raises(ValidationError):
            receive(
                animals=[rex],
                new_animals=[
                    {"client_id": clinic.pk, "species": dog, "name": "Example", "sex": "female"}
                ],
                official_forms=[
                    intent(official, today, animal_id=rex.pk),
                    {**intent(official, today, new_animal=0), **invalid},
                ],
            )
        assert not Accession.objects.exists() and not AccessionCounter.objects.exists()
        assert Animal.objects.count() == 1 and not OfficialDeclaration.objects.exists()
        assert AuditEvent.objects.count() == count


def test_declared_accession_fields_are_explicit_and_private(
    receive, official, sup, rex, today, vet
):
    test = change(
        official,
        sup,
        {
            **POLICY,
            "required_fields": ["accreditation", "home_premises", "owner", "client_reference"],
        },
    )
    row_data = intent(test, today, animal_id=rex.pk, home_premises="Private home location")
    fields = dict(animals=[rex], veterinarian=vet, veterinarian_licence="General number")
    with pytest.raises(ValidationError) as exc:
        receive(**fields, official_forms=[row_data])
    assert set(exc.value.message_dict) == {"owner", "client_reference", "accreditation"}
    accession = receive(
        **fields,
        owner_name="Example person",
        client_reference="FILE-9",
        official_forms=[{**row_data, "accreditation": "Private identifier"}],
    )
    entry = OfficialDeclaration.objects.get()
    assert entry.subject.accession == accession and entry.accreditation == "Private identifier"
    assert entry.accession_facts["owner"] == "Example person"
    logged = str(list(AuditEvent.objects.values("before", "after")))
    for private in (
        "Private identifier",
        "Private home location",
        "Example person",
        "General number",
        "DEMO-0009",
    ):
        assert private not in logged


def test_window_uses_local_dates_including_zero(settings, receive, official, sup, rex):
    settings.TIME_ZONE = "America/New_York"
    moment = datetime(2026, 1, 4, 2, tzinfo=UTC)
    day = date(2026, 1, 3)

    def submit(test, draw):
        with timezone.override("Asia/Tokyo"):
            return receive(
                animals=[rex],
                received_at=moment,
                collected_on=draw,
                official_forms=[intent(test, draw, animal_id=rex.pk)],
            )

    assert submit(official, day - timedelta(days=2))
    same = change(official, sup, {**POLICY, "max_days": 0})
    assert submit(same, day)
    with pytest.raises(ValidationError, match="limit"):
        submit(same, day - timedelta(days=1))


def test_each_animal_and_current_test_revision_need_their_own_form(
    receive, official, cs, sup, rex, rex2, today, add
):
    accession = receive(
        animals=[rex2, rex], official_forms=[intent(official, today, animal_id=rex.pk)]
    )
    first, second = accession.subjects.all()
    one, two = [
        add(accession_id=accession.pk, subject=s.pk, decision="accepted") for s in (first, second)
    ]
    form = OfficialDeclaration.objects.get()
    assert form.subject == second
    with pytest.raises(ValidationError, match="needs an official form"):
        place(cs, one, official, official_shown={official.pk: form.pk})
    revised = change(official, sup, {**POLICY, "number": "NEW-2"})
    with pytest.raises(ValidationError, match="needs an official form"):
        place(cs, two, revised, official_shown={revised.pk: form.pk})
    assert not OrderedTest.objects.exists()


def test_replacing_a_method_keeps_the_policy_and_requires_current_paperwork(
    specimen, accession, cs, sup, official, make_user
):
    original = official.current_revision
    form = later(cs, accession, official)
    successor = record_method(sup, official)
    add_evidence(sup, successor)
    approved = approve(make_user("reviewer", "pathologist"), successor, replaces=original.method)
    official.refresh_from_db()
    current = official.current_revision
    assert current.method == approved and current.official_form == original.official_form == POLICY
    assert current.number == original.number + 1
    with pytest.raises(ValidationError, match="needs an official form"):
        place(cs, specimen, official, official_shown={official.pk: form.pk})
    assert not OrderedTest.objects.exists()
    accession.refresh_from_db()
    corrected = record_official_form(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        subject_id=form.subject_id,
        previous_id=form.pk,
        reason="Confirmed paperwork for the new revision",
        **intent(official, accession.collected_on, serial="DEMO-0011"),
    )
    (order,) = place(cs, specimen, official, official_shown={official.pk: corrected.pk})
    assert order.test_revision == current and order.official_order.declaration == corrected
    assert form.test_revision == original


def test_panels_are_atomic_when_paperwork_is_absent_changed_or_stale(
    specimen, accession, cs, tech, sup, official, make_test, clinpath, serum
):
    other = make_test("BASIC", "Other entry", clinpath, [], [serum])
    panel = create_panel(actor=sup, code="PAIR", name="Two examples", tests=[other, official])
    with pytest.raises(ValidationError, match="needs an official form"):
        order_from(tech, specimen, panel)
    assert not OrderedTest.objects.exists()
    with pytest.raises(PermissionDenied):
        later(tech, accession, official)
    form = later(cs, accession, official)
    with pytest.raises(ValidationError, match="accession changed"):
        later(cs, accession, official, serial="Duplicate")
    accession.refresh_from_db()
    with pytest.raises(ValidationError, match="Correct form"):
        later(cs, accession, official, serial="Duplicate")
    with pytest.raises(ValidationError, match="official form or test changed"):
        order_from(tech, specimen, panel)
    replacement = record_official_form(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        subject_id=form.subject_id,
        previous_id=form.pk,
        reason="Transcription corrected",
        **intent(official, accession.collected_on, serial="DEMO-0010"),
    )
    with pytest.raises(ValidationError, match="changed"):
        order_from(tech, specimen, panel, official_shown={official.pk: form.pk})
    orders = order_from(tech, specimen, panel, official_shown={official.pk: replacement.pk})
    assert len(orders) == 2
    link = OfficialOrder.objects.get()
    assert link.declaration == replacement and link.order.test == official
    assert link.order.panel_revision_id == panel.current_revision_id


def test_cancelling_an_official_panel_member_keeps_the_ordered_declaration_in_history(
    specimen, accession, cs, sup, official, make_test, clinpath, serum
):
    other = make_test("BASIC", "Other entry", clinpath, [], [serum])
    panel = create_panel(actor=sup, code="PAIR", name="Two examples", tests=[other, official])
    form = later(cs, accession, official)
    orders = {
        order.test_id: order
        for order in order_from(cs, specimen, panel, official_shown={official.pk: form.pk})
    }
    accession.refresh_from_db()
    later(cs, accession, official, previous_id=form.pk, serial="DEMO-0010")

    ordered = AuditEvent.objects.filter(action="orderedtest.ordered")
    cancelled = AuditEvent.objects.filter(action="orderedtest.cancelled")
    target = orders[official.pk]
    reason = "Request withdrawn"
    withdrawn = cancel(cs, target, reason=reason)
    placed = ordered.get(object_id=str(target.pk)).after
    event = cancelled.get(object_id=str(target.pk))
    assert placed["official_declaration"] == form.pk
    assert event.before == placed
    assert event.after == {
        **placed,
        "status": "cancelled",
        "cancel_reason": reason,
        "cancelled_at": withdrawn.cancelled_at.isoformat(),
    }
    assert (event.after["panel"], event.after["panel_revision"]) == ("PAIR", 1)
    history = str((placed, event.before, event.after))
    for private in ("DEMO-7", "Example A", "DEMO-0009", "DEMO-0010", DETAILS["description"]):
        assert private not in history

    ordinary = orders[other.pk]
    ordinary.refresh_from_db()
    assert ordinary.status == "ordered"
    assert not cancelled.filter(object_id=str(ordinary.pk)).exists()
    with CaptureQueriesContext(connection) as queries:
        cancel(cs, ordinary)
    assert not any("accessions_official" in query["sql"] for query in queries)
    ordinary_event = cancelled.get(object_id=str(ordinary.pk))
    assert ordinary_event.before == ordered.get(object_id=str(ordinary.pk)).after
    assert "official_declaration" not in ordinary_event.before
    assert "official_declaration" not in ordinary_event.after


def test_ordered_form_and_corrections_are_append_only(cs, specimen, accession, official):
    form = later(cs, accession, official)
    (order,) = place(cs, specimen, official, official_shown={official.pk: form.pk})
    link = OfficialOrder.objects.get(order=order)
    for record in (form, link):
        records = type(record).objects.filter(pk=record.pk)
        for operation in (
            lambda records=records, record=record: records.update(
                **{record._meta.pk.attname: record.pk}
            ),
            lambda records=records: records._raw_delete(records.db),
        ):
            with (
                pytest.raises(DatabaseError, match="cannot be updated or deleted"),
                transaction.atomic(),
            ):
                operation()
    accession.refresh_from_db()
    corrected = record_official_form(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        subject_id=form.subject_id,
        previous_id=form.pk,
        reason="Serial corrected",
        **intent(official, form.drawn_on, serial="DEMO-0011"),
    )
    assert corrected.number == 2 and corrected.previous == form
    assert OfficialOrder.objects.get(order=order).declaration == form
    cancel(cs, order)
    with pytest.raises(ValidationError):
        place(cs, specimen, official, official_shown={official.pk: form.pk})
    (next_order,) = place(cs, specimen, official, official_shown={official.pk: corrected.pk})
    assert next_order.official_order.declaration == corrected


def test_commit_requires_official_link_even_for_another_writer(cs, specimen, official):
    with pytest.raises(IntegrityError, match="needs its form"), transaction.atomic():
        OrderedTest.objects.create(
            accession=specimen.accession,
            specimen=specimen,
            test=official,
            test_revision=official.current_revision,
            ordered_by=cs,
        )
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS official_order_required IMMEDIATE")


def test_form_and_order_audit_failure_rolls_back(cs, accession, specimen, official):
    with (
        patch("accessions.official.record_event", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        later(cs, accession, official)
    assert not OfficialDeclaration.objects.exists()
    form = later(cs, accession, official)
    with (
        patch("accessions.orders.record_event", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        place(cs, specimen, official, official_shown={official.pk: form.pk})
    assert not OrderedTest.objects.exists() and not OfficialOrder.objects.exists()


def test_collection_date_corrections_cannot_change_the_form_on_a_derived_order(
    cs, specimen, accession, official, serum
):
    form = later(cs, accession, official)
    derived = add_derived_specimen(
        actor=cs,
        parent_id=specimen.pk,
        expected_revision=specimen.revision,
        specimen_type=serum,
        type_shown=serum.name,
        kind="aliquot",
        made_on=accession.collected_on,
    )
    place(cs, derived, official, official_shown={official.pk: form.pk})
    accession.refresh_from_db()
    earlier = accession.collected_on - timedelta(days=1)
    with pytest.raises(ValidationError, match="draw date must match"):
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Different day",
            collected_on=earlier,
        )
    with pytest.raises(ValidationError, match="draw date must match"):
        correct_specimen(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            collected_on=earlier,
            collected_shown=accession.collected_on,
            reason="Different day",
        )
    specimen.refresh_from_db()
    assert specimen.collection_date == form.drawn_on


def test_later_form_is_refused_on_cancelled_accession(accession, cs, official):
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Duplicate",
    )
    with pytest.raises(ValidationError, match="cancelled"):
        later(cs, accession, official)


def test_accession_action_is_receiver_only_and_post_checks_scope(
    client, cs, tech, clinic, make_user, accession, official, specimen
):
    url = reverse("accessions:official-form", args=[accession.pk])
    data = {
        "expected_revision": accession.revision,
        "subject": specimen.subject_id,
        "test": choice(official),
        "drawn_on": accession.collected_on,
        "reason": "Late request",
        **DETAILS,
    }
    for actor in (tech, make_user("portal", client=clinic)):
        client.force_login(actor)
        assert client.get(url).status_code == client.post(url, data).status_code == 403
    client.force_login(cs)
    assert client.post(url, {**data, "subject": 99999}).status_code == 200
    assert client.post(url, {**data, "reason": "  "}).status_code == 200
    assert not OfficialDeclaration.objects.exists()
    assert client.post(url, data).status_code == 302
    assert AccessRecord.objects.filter(kind="record", object_id=str(accession.pk)).exists()
    detail = reverse("accessions:detail", args=[accession.pk])
    page = client.get(detail)
    assert DETAILS["description"] in page.content.decode()
    assert page.context["can_record_form"] and f'href="{url}"' in page.content.decode()
    client.force_login(tech)
    page = client.get(detail)
    html = page.content.decode()
    # The shared page guide names receiver actions for every reader. The actual
    # panel and its links, as well as the private columns, are receiver-only.
    panel = html.split('id="official-forms-heading"', 1)[1].split("</table>", 1)[0]
    assert "Record official form" not in panel and "Correct form" not in panel
    assert f'href="{url}' not in html and not page.context["can_record_form"]
    assert DETAILS["description"] not in html and data["reason"] not in html
    (declaration,) = page.context["declarations"]
    assert {"reason", "description", "home_premises", "accreditation", "accession_facts"} <= (
        declaration.get_deferred_fields()
    )
    values = order_data(drawn(client, specimen), tests=[official])
    assert client.post(order_url(specimen), values).status_code == 302
    assert OfficialOrder.objects.get().declaration.subject == specimen.subject


def test_receipt_rows_preserve_input_and_map_new_animals_after_removal(
    client, cs, clinic, dog, rex, official
):
    client.force_login(cs)
    url = receive_url(clinic)
    data = receive_data(cs, clinic, timezone.now(), animals=[rex.pk])
    data.update(
        {
            "animal-TOTAL_FORMS": "2",
            **row(0, sex="unknown"),
            **row(1, name="Example", sex="female", species=dog.pk),
            "official-TOTAL_FORMS": "1",
            "official-INITIAL_FORMS": "0",
            "official-0-test": choice(official),
            "official-0-subject": "new-1",
            "official-0-serial": "Example form",
            "official-0-drawn_on": data["collected_on"],
        }
    )
    removed = client.post(url, {**data, "remove_animal": "0"})
    assert removed.context["official"][0]["subject"].value() == "new-0"
    invalid = client.post(url, data)
    assert "Example form" in invalid.content.decode() and not Accession.objects.exists()
    assert "description" in invalid.context["official"][0].errors
    response = client.post(
        url, {**data, "official-0-description": "Gray", "official-0-no_markings": "on"}
    )
    assert response.status_code == 302
    assert OfficialDeclaration.objects.get().subject.animal.name == "Example"


@pytest.mark.django_db(transaction=True)
def test_concurrent_forms_do_not_overwrite_each_other(cs, accession, official):
    barrier = Barrier(2)

    def write(serial):
        try:
            barrier.wait(timeout=20)
            return later(cs, accession, official, serial=serial).pk
        except ValidationError as exc:
            assert "accession changed" in str(exc)
            return None
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(write, ["First copy", "Second copy"]))
    assert outcomes.count(None) == 1
    assert OfficialDeclaration.objects.count() == 1
    assert AuditEvent.objects.filter(action="officialform.recorded").count() == 1


def test_required_owner_and_draw_corrections_give_an_actionable_error_and_leave_no_history(
    client, cs, receive, rex, sup, official, today
):
    test = change(official, sup, {**POLICY, "required_fields": ["owner"]})
    accession = receive(
        animals=[rex],
        owner_name="A. Example",
        official_forms=[intent(test, today, animal_id=rex.pk)],
    )
    client.force_login(cs)
    url = reverse("accessions:correct", args=[accession.pk])
    before = Accession.objects.values().get()
    history = list(AuditEvent.objects.values_list("pk", flat=True))
    response = client.post(url, correct_data(accession, owner_name=""))
    assert response.status_code == 200
    assert "Official paperwork requires" in response.content.decode()
    assert Accession.objects.values().get() == before
    assert list(AuditEvent.objects.values_list("pk", flat=True)) == history
    # A future draw relative to the corrected receipt must also roll the entire change back.
    form = OfficialDeclaration.objects.get()
    yesterday = today - timedelta(days=1)
    changes = dict(collected_on=yesterday, received_at=accession.received_at - timedelta(days=1))
    response = client.post(url, correct_data(accession, **changes))
    assert response.status_code == 200
    assert "draw date cannot follow receipt" in response.content.decode()
    assert Accession.objects.values().get() == before
    assert list(AuditEvent.objects.values_list("pk", flat=True)) == history
    assert form.accession_facts["owner"] == "A. Example"


def test_required_named_party_must_still_match_before_placement(
    receive, cs, rex, today, sup, official, serum
):
    from accessions.specimens import add_specimen

    test = change(official, sup, {**POLICY, "required_fields": ["owner"]})
    accession = receive(
        animals=[rex],
        owner_name="A. Example",
        official_forms=[intent(test, today, animal_id=rex.pk)],
    )
    form = OfficialDeclaration.objects.get()
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Correction",
        owner_name="B. Example",
    )
    specimen = add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=form.subject_id,
        specimen_type=serum.pk,
        type_shown=serum.name,
        decision="accepted",
        coolant_state="cold",
    )
    with pytest.raises(ValidationError, match="Accession details changed"):
        place(cs, specimen, test, official_shown={test.pk: form.pk})
    accession.refresh_from_db()
    new = record_official_form(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        subject_id=form.subject_id,
        previous_id=form.pk,
        reason="Confirm corrected name",
        **intent(test, today),
    )
    place(cs, specimen, test, official_shown={test.pk: new.pk})
    accession.refresh_from_db()
    with pytest.raises(ValidationError, match="cancel the order"):
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Correction",
            owner_name="C. Example",
        )
    accession.refresh_from_db()
    assert accession.owner_name == "B. Example"


def test_opt_in_example_refuses_unsealed_databases():
    from accessions.official_demo import seed_official_example
    from core.models import Lab

    Lab.objects.update_or_create(pk=1, defaults={"name": "Synthetic lab"})
    with pytest.raises(PermissionDenied, match="sealed demonstration"):
        seed_official_example(window_days=2)
    assert not Test.objects.exists() and not OfficialDeclaration.objects.exists()


def test_old_component_writer_cannot_drop_policy_or_leave_a_false_revision(official, sup):
    from copy import deepcopy

    from catalog.revisions import freeze

    old = official.current_revision
    unmarked = deepcopy(old.content)
    del unmarked["test"]["official_form"]
    for marker in ({}, {"official_form_removed_from": old.pk + 1}):
        with pytest.raises(IntegrityError, match="explicit, reasoned change"), transaction.atomic():
            TestRevision.objects.create(
                test=official,
                number=old.number + 1,
                reason="Old writer editing a component",
                content={**unmarked, **marker},
                created_by=sup,
            )
    official.refresh_from_db()
    assert official.current_revision == old
    ordinary = change(official, sup, None)
    assert ordinary.current_revision.content["official_form_removed_from"] == old.pk
    assert freeze(ordinary, actor=sup, reason="No change") is None
    add_component(actor=sup, test_id=ordinary.pk, code="SECOND", name="Another entry", kind="text")
    ordinary.refresh_from_db()
    assert ordinary.current_revision.number == old.number + 2
    assert "official_form_removed_from" not in ordinary.current_revision.content
    assert "official_form" not in ordinary.current_revision.content["test"]


def test_an_older_ordinary_revision_does_not_authorize_an_undocumented_order(
    cs, sup, make_test, clinpath, serum, specimen
):
    test = make_test("FRESH", "Office request", clinpath, [], [serum])
    old = test.current_revision
    change(test, sup, POLICY)
    with pytest.raises(IntegrityError, match="current revision"), transaction.atomic():
        OrderedTest.objects.create(
            accession=specimen.accession,
            specimen=specimen,
            test=test,
            test_revision=old,
            ordered_by=cs,
        )


@pytest.mark.parametrize("transition", ["retire", "ordinary", "replace", "cancel", "active"])
def test_an_obsolete_unused_form_does_not_block_a_correction(
    receive, cs, sup, rex, official, today, add, transition
):
    then = timezone.now() - timedelta(days=4)
    day = today - timedelta(days=4)
    record = receive(
        animals=[rex],
        received_at=then,
        collected_on=day,
        official_forms=[intent(official, day, animal_id=rex.pk)],
    )
    declaration = OfficialDeclaration.objects.get()
    if transition in {"cancel", "active"}:
        specimen = add(accession_id=record.pk, subject=declaration.subject_id, decision="accepted")
        (order,) = place(cs, specimen, official, official_shown={official.pk: declaration.pk})
        if transition == "cancel":
            cancel(cs, order)
    if transition == "retire":
        update_test(
            actor=sup,
            test_id=official.pk,
            expected_revision=official.revision,
            is_active=False,
            reason="Retire example",
        )
    elif transition == "replace":
        change(official, sup, {**POLICY, "max_days": 7})
    elif transition != "cancel":
        change(official, sup, None)
    record.refresh_from_db()
    kwargs = dict(
        actor=cs,
        accession_id=record.pk,
        expected_revision=record.revision,
        received_at=timezone.now(),
        reason="Correct the receipt",
    )
    if transition == "active":
        with pytest.raises(ValidationError, match="limit"):
            correct_accession(**kwargs)
        record.refresh_from_db()
        assert record.received_at == then
    else:
        assert correct_accession(**kwargs).received_at == kwargs["received_at"]
    assert OfficialDeclaration.objects.get() == declaration


def test_removing_one_row_keeps_other_animals_and_independent_form_values():
    from django.http import QueryDict

    from accessions.official_forms import MAX_FORMS, change_rows

    data = QueryDict(mutable=True)
    data.update(
        {
            "official-TOTAL_FORMS": "3",
            "official-INITIAL_FORMS": "0",
            "animal-TOTAL_FORMS": "2",
            "animal-0-name": "Ash",
            "animal-1-name": "Moss",
            "official-0-subject": "new-0",
            "official-0-serial": "A",
            "official-1-subject": "animal-5",
            "official-1-serial": "B",
            "official-1-no_markings": "on",
            "official-2-subject": "new-1",
            "official-2-serial": "C",
            "official-2-markings": "Star",
            "remove_official": "1",
        }
    )
    rows = change_rows(data)
    assert rows["official-0-serial"] == "A" and rows["official-1-serial"] == "C"
    assert rows["official-1-markings"] == "Star" and not rows.get("official-1-no_markings")
    assert rows["animal-1-name"] == "Moss" and rows["official-TOTAL_FORMS"] == "2"
    assert not any(key.startswith("official-2-") for key in rows)
    rows.pop("remove_official")
    rows["remove_animal"] = "0"
    remapped = change_rows(rows)
    assert remapped["official-0-subject"] == ""
    assert remapped["official-1-subject"] == "new-0"
    assert remapped["official-0-serial"] == "A" and remapped["official-1-serial"] == "C"
    assert change_rows(QueryDict("remove_official=0"))["official-TOTAL_FORMS"] == "0"
    rows["official-TOTAL_FORMS"] = str(MAX_FORMS)
    rows["add_official"] = "1"
    assert change_rows(rows)["official-TOTAL_FORMS"] == str(MAX_FORMS)


def test_submitting_owner_must_give_the_name_printed_on_the_form(
    client, cs, sup, official, clinic, rex
):
    test = change(official, sup, {**POLICY, "required_fields": ["owner"]})
    client.force_login(cs)
    url = receive_url(clinic)
    data = receive_data(cs, clinic, timezone.now(), animals=[rex.pk])
    data.update(
        {
            "official-TOTAL_FORMS": "1",
            "official-INITIAL_FORMS": "0",
            "official-0-subject": f"animal-{rex.pk}",
            "official-0-test": choice(test),
            "official-0-drawn_on": data["collected_on"],
            "official-0-serial": "DEMO-0200",
        }
    )
    response = client.post(url, data)
    assert "owner_name" in response.context["form"].errors
    assert "submitter owns the animal" in response.content.decode()
    assert not Accession.objects.exists()
    assert client.post(url, {**data, "owner_name": clinic.name}).status_code == 302
    record = OfficialDeclaration.objects.get()
    assert record.accession_facts["owner"] == clinic.name
    assert record.subject.accession.owner_id is None


def test_a_stale_signed_panel_cannot_use_the_superseded_copy(
    client, cs, tech, sup, accession, specimen, official, make_test, clinpath, serum
):
    other = make_test("BASIC", "Other entry", clinpath, [], [serum])
    panel = create_panel(actor=sup, code="PAIR", name="Two examples", tests=[other, official])
    old = later(cs, accession, official)
    client.force_login(tech)
    url = reverse("accessions:order-panel", args=[specimen.pk])

    def page(serial):
        response = client.get(url)
        assert serial in response.content.decode()
        assert DETAILS["description"] not in response.content.decode()
        form = response.context["form"]
        return dict(
            panel=panel.pk,
            expected_revision=form["expected_revision"].value(),
            shown=form.claim_token,
            priority="routine",
            requested_by="submitter",
        )

    stale = page(old.serial)
    accession.refresh_from_db()
    corrected = record_official_form(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        subject_id=old.subject_id,
        previous_id=old.pk,
        reason="Correct filing",
        **intent(official, old.drawn_on, serial="DEMO-0021"),
    )
    response = client.post(url, stale)
    assert "official form or test changed" in response.content.decode()
    assert not OrderedTest.objects.exists()
    assert client.post(url, page(corrected.serial)).status_code == 302
    assert OrderedTest.objects.count() == 2
    assert OfficialOrder.objects.get().declaration == corrected


def test_predecessor_corrections_are_refused_but_current_normalization_succeeds(
    cs, accession, add, official
):
    earlier = accession.collected_on - timedelta(days=1)
    specimen = add(
        decision="accepted", collected_on=earlier, collected_shown=accession.collected_on
    )
    form = record_official_form(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        subject_id=specimen.subject_id,
        reason="Late office request",
        **intent(official, earlier),
    )
    (order,) = place(cs, specimen, official, official_shown={official.pk: form.pk})
    accession.refresh_from_db()
    for record in (accession, specimen):
        with (
            pytest.raises(IntegrityError, match="check the official paperwork"),
            transaction.atomic(),
        ):
            type(record).objects.filter(pk=record.pk).update(
                collected_on=earlier - timedelta(days=1), revision=record.revision + 1
            )
    corrected = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        collected_on=earlier,
        reason="Use the recorded day",
    )
    specimen.refresh_from_db()
    assert specimen.collected_on is None
    assert specimen.collection_date == corrected.collected_on == form.drawn_on
    assert order.official_order.declaration == form


def test_transient_conflict_preserves_paperwork_at_receipt_and_on_a_later_request(
    client, cs, official, clinic, rex, receive, monkeypatch
):
    from django.db import OperationalError

    from accessions.orders import CONFLICT

    class ConcurrentWrite(Exception):
        sqlstate = "40001"

    def interrupted(**kwargs):
        raise OperationalError("Concurrent change") from ConcurrentWrite()

    client.force_login(cs)
    url = receive_url(clinic)
    data = receive_data(cs, clinic, timezone.now(), animals=[rex.pk])
    data.update(
        {
            "official-TOTAL_FORMS": "1",
            "official-INITIAL_FORMS": "0",
            "official-0-subject": f"animal-{rex.pk}",
            "official-0-test": choice(official),
            "official-0-drawn_on": data["collected_on"],
            **{f"official-0-{k}": v for k, v in DETAILS.items()},
        }
    )
    monkeypatch.setattr("accessions.views.receive_accession", interrupted)
    response = client.post(url, data)
    assert CONFLICT in response.context["form"].non_field_errors()
    assert response.context["official"][0]["serial"].value() == DETAILS["serial"]
    assert not Accession.objects.exists()
    record = receive(animals=[rex])
    url = reverse("accessions:official-form", args=[record.pk])
    monkeypatch.setattr("accessions.official_views.record_official_form", interrupted)
    response = client.post(
        url,
        {
            "expected_revision": record.revision,
            "subject": record.subjects.get().pk,
            "test": choice(official),
            "drawn_on": record.collected_on,
            "reason": "Example",
            **DETAILS,
        },
    )
    assert CONFLICT in response.context["form"].non_field_errors()
    assert response.context["form"]["serial"].value() == DETAILS["serial"]
    assert not OfficialDeclaration.objects.exists()
