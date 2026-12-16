"""The cases next to the independent review's findings on the test catalog (TC-01 to TC-12 and the
two database rules decided with it): each fix is checked one step beside what the review reported.
Synthetic data only."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from animals.services import update_species
from catalog import choice_lists, lab_tests, revisions, services
from catalog.models import ChoiceList, ChoiceValue, Component, Section, Test, TestRevision, Unit
from core.models import AuditEvent

from .test_review_revisions import change_component, change_test, wait_for_row_waiter, worker

pytestmark = pytest.mark.django_db


def frozen(test):
    test.refresh_from_db()
    return test.current_revision.content


# TC-01: the labels a revision freezes come from one committed state.


@pytest.mark.django_db(transaction=True)
def test_a_species_and_a_choice_list_corrected_together_freeze_as_one_state(
    keeper, antibody_test, dog, pos_neg, monkeypatch
):
    """As the review's case, with the species and the choice list: paused after the section is
    read, a transaction renames the species and then the list (the written lock order)."""

    def correct():
        with transaction.atomic():
            update_species(
                actor=keeper,
                species_id=dog.pk,
                expected_revision=dog.revision,
                reason="Review",
                common_name="Domestic dog",
            )
            choice_lists.update_choice_list(
                actor=keeper,
                choice_list_id=pos_neg.pk,
                expected_revision=pos_neg.revision,
                reason="Review",
                name="Interpretation list",
            )

    named = revisions._named
    with ThreadPoolExecutor(max_workers=1) as pool:
        started = []

        def pause(obj, *fields):
            value = named(obj, *fields)
            if isinstance(obj, Section) and not started:
                started.append(pool.submit(worker, correct))
                wait_for_row_waiter(started[0])
            return value

        monkeypatch.setattr(revisions, "_named", pause)
        change_component(keeper, antibody_test.components.get(code="NOTE"), name="Changed")
        started[0].result(timeout=15)
    content = frozen(antibody_test)
    pair = (content["test"]["species"][0]["common_name"], content["components"][1]["choice_list"])
    assert (pair[0], pair[1]["name"]) in [
        ("Dog", "Negative or positive"),
        ("Domestic dog", "Interpretation list"),
    ]


@pytest.mark.django_db(transaction=True)
def test_a_correction_under_way_is_waited_for_and_read_as_committed(
    keeper, antibody_test, serology, mmol
):
    """A transaction that has corrected the section and the unit, and not committed, holds them:
    the freeze waits for it and reads both corrections."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            services.update_section(
                actor=keeper,
                section_id=serology.pk,
                expected_revision=serology.revision,
                reason="Review",
                name="Corrected section",
            )
            services.update_unit(
                actor=keeper,
                unit_id=mmol.pk,
                expected_revision=mmol.revision,
                reason="Review",
                symbol="mmol/l",
            )
            line = antibody_test.components.get(code="NOTE")
            pending = pool.submit(worker, lambda: change_component(keeper, line, name="Waited"))
            wait_for_row_waiter(pending)
        pending.result(timeout=15)
    content = frozen(antibody_test)
    assert content["test"]["section"]["name"] == "Corrected section"
    assert content["components"][0]["unit"]["symbol"] == "mmol/l"


# TC-02: the record as read under its lock, never the caller's object.


def test_a_stale_section_unit_or_list_object_freezes_the_committed_label(
    keeper, antibody_test, serology, serum, mmol, pos_neg
):
    stale_section, stale_unit, stale_list = (
        Section.objects.get(pk=serology.pk),
        Unit.objects.get(pk=mmol.pk),
        ChoiceList.objects.get(pk=pos_neg.pk),
    )
    Section.objects.filter(pk=serology.pk).update(name="Serology service")
    Unit.objects.filter(pk=mmol.pk).update(symbol="mmol/l")
    ChoiceList.objects.filter(pk=pos_neg.pk).update(name="Renamed list")
    created = lab_tests.create_test(
        actor=keeper, code="NEW", name="New test", section=stale_section, specimen_types=[serum]
    )
    assert created.current_revision.content["test"]["section"]["name"] == "Serology service"
    numeric = lab_tests.add_component(
        actor=keeper,
        test_id=created.pk,
        code="N",
        name="Number",
        kind="numeric",
        unit=stale_unit,
        decimals=1,
    )
    lab_tests.add_component(
        actor=keeper,
        test_id=created.pk,
        code="C",
        name="Choice",
        kind="choice",
        choice_list=stale_list,
    )
    content = frozen(created)
    assert [line["unit"] and line["unit"]["symbol"] for line in content["components"]] == [
        "mmol/l",
        None,
    ]
    assert content["components"][1]["choice_list"]["name"] == "Renamed list"
    # An edit passing the stale unit again keeps the committed symbol too.
    change_component(keeper, numeric, unit=stale_unit, decimals=2)
    assert frozen(created)["components"][0]["unit"]["symbol"] == "mmol/l"
    assert Component.objects.get(pk=numeric.pk).unit.symbol == "mmol/l"


# TC-03: compared with the current revision as read after the test's lock.


@pytest.mark.django_db(transaction=True)
def test_a_waiting_reorder_of_a_retired_line_makes_no_duplicate_revision(keeper, antibody_test):
    line = change_component(keeper, antibody_test.components.get(code="NOTE"), is_active=False)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            latest = change_test(keeper, antibody_test, name="Waited panel").current_revision
            pending = pool.submit(worker, lambda: change_component(keeper, line, order=40))
            wait_for_row_waiter(pending)
        saved = pending.result(timeout=15)
    assert saved.revision_made is None
    antibody_test.refresh_from_db()
    assert antibody_test.current_revision_id == latest.pk


# TC-04: at commit, a test points at its newest revision.


def immediate():
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_a_newer_revision_without_moving_the_pointer_is_refused_at_commit(keeper, antibody_test):
    current = antibody_test.current_revision
    with pytest.raises(IntegrityError, match="newest revision"), transaction.atomic():
        TestRevision.objects.create(
            test=antibody_test, number=current.number + 1, content={}, created_by=keeper
        )
        immediate()
    # Moving the pointer in the same transaction commits.
    with transaction.atomic():
        newer = TestRevision.objects.create(
            test=antibody_test, number=current.number + 1, content={}, created_by=keeper
        )
        Test.objects.filter(pk=antibody_test.pk).update(current_revision=newer)
        immediate()


def test_another_tests_revision_does_not_touch_this_one_and_a_test_without_any_commits(
    keeper, antibody_test, serology, serum
):
    other = lab_tests.create_test(
        actor=keeper, code="OTHER", name="Other", section=serology, specimen_types=[serum]
    )
    with transaction.atomic():
        lab_tests.add_component(actor=keeper, test_id=other.pk, code="X", name="X", kind="text")
        immediate()
    with transaction.atomic():
        Test.objects.create(code="BARE", name="No revision yet", section=serology)
        immediate()
    antibody_test.refresh_from_db()
    assert antibody_test.current_revision.number == 4


# TC-05: the status alone never writes a revision.


def test_reactivating_after_a_species_rename_writes_no_revision_but_a_detail_does(
    keeper, antibody_test, dog
):
    number = antibody_test.current_revision.number
    retired = change_test(keeper, antibody_test, is_active=False)
    update_species(
        actor=keeper,
        species_id=dog.pk,
        expected_revision=dog.revision,
        reason="Review",
        common_name="Domestic dog",
    )
    reactivated = change_test(keeper, retired, is_active=True)
    assert reactivated.revision_made is None
    assert frozen(antibody_test)["test"]["species"][0]["common_name"] == "Dog"
    assert antibody_test.current_revision.number == number
    # Status and a detail together: the detail writes one, with the corrected label.
    both = change_test(keeper, reactivated, is_active=False, turnaround="Next day")
    assert both.revision_made.number == number + 1
    assert frozen(antibody_test)["test"]["species"][0]["common_name"] == "Domestic dog"


# TC-06: a caller's iterable is read once.


@pytest.mark.parametrize("shape", [iter, tuple, lambda items: (item for item in items)])
def test_species_and_specimen_types_given_as_any_iterable_are_saved(
    keeper, antibody_test, serology, serum, whole_blood, dog, cat, shape
):
    created = lab_tests.create_test(
        actor=keeper,
        code="SHAPE",
        name="Shape",
        section=serology,
        species=shape([dog, cat]),
        specimen_types=shape([serum]),
    )
    assert set(created.species.all()) == {dog, cat}
    changed = change_test(
        keeper, antibody_test, species=shape([cat]), specimen_types=shape([whole_blood, serum])
    )
    assert list(changed.species.all()) == [cat]
    assert set(changed.specimen_types.all()) == {whole_blood, serum}
    with pytest.raises(ValidationError, match="at least one specimen type"):
        change_test(keeper, changed, specimen_types=shape([]))


# TC-07: whole numbers only, never rounded.


@pytest.mark.parametrize(
    "value, saved",
    [(Decimal("2.0"), 2), ("3", 3), (2.0, 2), (Decimal("1.5"), None), (2.5, None), ("x", None)],
)
def test_decimal_places_and_orders_are_whole_numbers(keeper, antibody_test, pos_neg, value, saved):
    number = antibody_test.current_revision.number

    def add():
        return lab_tests.add_component(
            actor=keeper,
            test_id=antibody_test.pk,
            code="NEW",
            name="New",
            kind="numeric",
            decimals=value,
            order=value,
        )

    if saved is None:
        with pytest.raises(ValidationError) as refused:
            add()
        assert set(refused.value.message_dict) & {"decimals", "order"}
        with pytest.raises(ValidationError, match="whole number"):
            choice_lists.add_choice_value(
                actor=keeper, choice_list_id=pos_neg.pk, code="NEW", label="New", order=value
            )
        line = antibody_test.components.get(code="TITRE-IDX")
        with pytest.raises(ValidationError, match="whole number"):
            change_component(keeper, line, order=value)
        assert frozen(antibody_test) == antibody_test.current_revision.content
        assert antibody_test.current_revision.number == number
        assert not Component.objects.filter(code="NEW").exists()
        assert not ChoiceValue.objects.filter(code="NEW").exists()
    else:
        component = add()
        component.refresh_from_db()
        assert (component.decimals, component.order) == (saved, saved)


def test_a_boolean_is_not_a_number_of_decimal_places(keeper, antibody_test):
    with pytest.raises(ValidationError, match="whole number"):
        lab_tests.add_component(
            actor=keeper,
            test_id=antibody_test.pk,
            code="NEW",
            name="New",
            kind="numeric",
            decimals=True,
        )


# TC-11: the message says what this save did.


def test_the_component_message_follows_what_the_save_did(client, keeper, antibody_test):
    from django.contrib.messages import get_messages
    from django.urls import reverse

    client.force_login(keeper)

    def post(url, data):
        response = client.post(url, data)
        assert response.status_code == 302
        return " ".join(str(m) for m in get_messages(response.wsgi_request))

    test_id = antibody_test.pk
    added = post(
        reverse("catalog:component-create", args=[test_id]),
        {"name": "Added", "code": "ADDED", "kind": "text", "order": 9},
    )
    assert "next revision is in force" in added
    line = Component.objects.get(test_id=test_id, code="ADDED")
    url = reverse("catalog:component-edit", args=[test_id, line.pk])
    edit = {"name": "Added", "order": 9, "reason": "Retire"}
    retired = post(url, {**edit, "expected_revision": line.revision})
    assert "next revision is in force" in retired
    line.refresh_from_db()
    corrected = post(
        url, {**edit, "name": "Added line", "reason": "Fix", "expected_revision": line.revision}
    )
    assert "No revision was made" in corrected


# TC-12: default orders taken under a lock, for values and components alike.


@pytest.mark.django_db(transaction=True)
def test_concurrent_default_component_orders_append(keeper, antibody_test):
    last = antibody_test.components.order_by("-order").first().order

    def add(code):
        return lab_tests.add_component(
            actor=keeper, test_id=antibody_test.pk, code=code, name=code, kind="text"
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            first = add("LOW")
            pending = pool.submit(worker, lambda: add("HIGH"))
            wait_for_row_waiter(pending)
        second = pending.result(timeout=15)
    assert [first.order, second.order] == [last + 1, last + 2]


def test_an_explicit_value_order_may_repeat_another(keeper, pos_neg):
    value = choice_lists.add_choice_value(
        actor=keeper, choice_list_id=pos_neg.pk, code="EQ", label="Equivocal", order=1
    )
    assert value.order == 1 == pos_neg.values.get(code="NEG").order


# Known 1: ids never change.


@pytest.mark.parametrize(
    "table", ["catalog_test", "catalog_component", "catalog_choicelist", "catalog_choicevalue"]
)
def test_an_id_never_changes(table, antibody_test):
    with pytest.raises(IntegrityError, match="id of a"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"UPDATE {table} SET id = id + 1000")


def test_an_id_never_changes_through_the_orm(antibody_test, pos_neg):
    for model, pk in (
        (Test, antibody_test.pk),
        (Component, antibody_test.components.first().pk),
        (ChoiceList, pos_neg.pk),
        (ChoiceValue, pos_neg.values.first().pk),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            model.objects.filter(pk=pk).update(id=pk + 1000)


# Known 2: unapplying 0004 or 0003 is refused while the catalog holds anything.

BEFORE_CATALOG = [("catalog", "0002_database_rules")]


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_an_empty_catalog_unapplies_cleanly_and_one_row_or_event_refuses(keeper):
    try:
        migrate(BEFORE_CATALOG)
        assert "catalog_test" not in connection.introspection.table_names()
        migrate()

        # One choice list, no test: refused by 0004, before any trigger is dropped.
        ChoiceList.objects.create(code="ONLY", name="Only list")
        with pytest.raises(DatabaseError, match="0004_test_catalog_rules cannot be unapplied"):
            migrate(BEFORE_CATALOG)
        # Later catalog items, such as the culture lists, can reverse before that refusal. The
        # deletion reads today's schema, so restore it first.
        migrate()
        with pytest.raises(IntegrityError, match="retired, never deleted"):
            ChoiceList.objects.all().delete()

        # Only the history of one: still refused.
        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE catalog_choicelist CASCADE")
        AuditEvent.objects.create(
            actor=keeper, action="test.created", object_type="catalog.test", object_id="1"
        )
        with pytest.raises(DatabaseError, match="cannot be unapplied"):
            migrate(BEFORE_CATALOG)
        assert "catalog_test" in connection.introspection.table_names()
    finally:
        migrate()


@pytest.mark.django_db(transaction=True)
def test_unapplying_0003_alone_is_refused_while_it_holds_a_row():
    try:
        migrate([("catalog", "0003_test_catalog")])
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO catalog_choicelist (code, name, is_active, revision)"
                " VALUES ('ONLY', 'Only list', true, 1)"
            )
        with pytest.raises(DatabaseError, match="0003_test_catalog cannot be unapplied"):
            migrate(BEFORE_CATALOG)
        assert "catalog_choicelist" in connection.introspection.table_names()
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM catalog_choicelist")
        migrate(BEFORE_CATALOG)
        assert "catalog_choicelist" not in connection.introspection.table_names()
    finally:
        migrate()


# TC-10: the take and the render in one transaction, on both forms that keep typing.


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "route, key",
    [("catalog:test-create", "test-new"), ("catalog:choice-list-create", "choice-list-new")],
)
def test_recovered_typing_survives_a_failed_render_and_is_given_back_once(
    client, keeper, monkeypatch, route, key
):
    from hashlib import sha256

    from django.urls import reverse
    from django.utils import timezone

    from accounts import kept
    from accounts.models import AccountSession, KeptDraft

    client.force_login(keeper)
    url = reverse(route)
    assert client.get(url).status_code == 200
    browser = client.cookies[kept.BROWSER_COOKIE].value
    ended = AccountSession.objects.create(
        user=keeper, ending=AccountSession.Ending.INACTIVITY, ended_at=timezone.now()
    )
    draft = KeptDraft.objects.create(
        user=keeper,
        session=ended,
        form=key,
        browser=sha256(browser.encode()).hexdigest(),
        values={"name": "Unfinished example"},
    )

    def fail(*args, **kwargs):
        raise RuntimeError("render failed")

    with monkeypatch.context() as patch:
        patch.setattr(kept, "_put_back", fail)
        with pytest.raises(RuntimeError):
            client.get(url)
    draft.refresh_from_db()
    assert draft.values == {"name": "Unfinished example"}
    assert "Unfinished example" in client.get(url).content.decode()
    draft.refresh_from_db()
    assert draft.values is None  # given back once
    assert "Unfinished example" not in client.get(url).content.decode()
