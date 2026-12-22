"""PostgreSQL catalog guards and migration paths used by existing laboratories."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from accessions import seed as accession_seed
from accounts.setup import setup_lab
from catalog import seed
from catalog.lab_tests import update_test
from catalog.models import (
    ChoiceList,
    ChoiceValue,
    Component,
    Section,
    SpecimenType,
    Test,
    TestRevision,
    Unit,
)
from core import demo, seeding
from core.management.commands.seed_demo import DEMO_LAB_NAME
from core.models import AuditEvent, Lab
from external_ids import seed as external_ids_seed
from results import seed as results_seed
from terminology import seed as terminology_seed


@pytest.fixture(autouse=True)
def seed_before_panels(monkeypatch):
    """Rule 26: these releases' demonstrations had no panels (the panels item); seed without them,
    so the order seed orders the panel's tests one by one as before."""
    monkeypatch.setattr("catalog.demo_panels.seed_demo_panels", lambda ctx: None)
    monkeypatch.setattr("accessions.order_seed.seed_panel_order", lambda *args, **kwargs: None)


pytestmark = pytest.mark.django_db

BEFORE_CATALOG = [("catalog", "0002_database_rules")]
BEFORE_GUARDS = [("catalog", "0003_test_catalog")]
REFERENCE_MODELS = (Section, SpecimenType, Unit)
TEST_CATALOG_MODELS = (
    Test,
    Test.species.through,
    Test.specimen_types.through,
    Component,
    ChoiceList,
    ChoiceValue,
    TestRevision,
)


def execute(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        if cursor.description:
            return cursor.fetchone()
        return cursor.rowcount


def reject_sql(sql, params, message):
    with pytest.raises(IntegrityError, match=message), transaction.atomic():
        execute(sql, params)


def stored_rows(models):
    return {model._meta.db_table: list(model.objects.order_by("pk").values()) for model in models}


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


def test_orm_save_and_delete_apply_row_guards(antibody_test, pos_neg, serology):
    # Use an unreferenced test and list to reach PostgreSQL through Django's delete collector.
    test = Test.objects.create(code="OTHER", name="Other test", section=serology)
    choice_list = ChoiceList.objects.create(code="OTHER", name="Other choice list")
    component = antibody_test.components.get(code="NOTE")
    value = pos_neg.values.get(code="NEG")

    for record in (test, choice_list, component, value):
        original_code = record.code
        record.code = "RENAMED"
        with (
            pytest.raises(IntegrityError, match="code never changes once saved"),
            transaction.atomic(),
        ):
            record.save(update_fields=["code"])
        with pytest.raises(IntegrityError, match="retired, never deleted"), transaction.atomic():
            type(record).objects.filter(pk=record.pk).delete()
        record.refresh_from_db()
        assert record.code == original_code

    earlier = antibody_test.revisions.get(number=1)
    with (
        pytest.raises(IntegrityError, match="never changes and is never deleted"),
        transaction.atomic(),
    ):
        earlier.save(update_fields=["reason"])
    with (
        pytest.raises(IntegrityError, match="never changes and is never deleted"),
        transaction.atomic(),
    ):
        earlier.delete()


def test_bulk_component_and_choice_updates_keep_their_original_list(antibody_test, pos_neg):
    other_list = ChoiceList.objects.create(code="OTHER", name="Other choice list")
    component = antibody_test.components.get(code="RESULT")
    numeric = antibody_test.components.get(code="TITRE-IDX")
    value = pos_neg.values.get(code="NEG")

    component.choice_list = other_list
    numeric.name = "Updated index"
    with pytest.raises(IntegrityError, match="choice list never changes"), transaction.atomic():
        Component.objects.bulk_update([numeric, component], ["name", "choice_list"])
    assert antibody_test.components.get(pk=numeric.pk).name != numeric.name
    component.refresh_from_db()
    assert component.choice_list_id == pos_neg.pk
    assert Component.objects.bulk_update([numeric, component], ["name", "choice_list"]) == 2
    assert antibody_test.components.get(pk=numeric.pk).name == numeric.name

    value.choice_list = other_list
    with pytest.raises(IntegrityError, match="stays in the list"), transaction.atomic():
        ChoiceValue.objects.bulk_update([value], ["choice_list"])
    value.refresh_from_db()
    assert value.choice_list_id == pos_neg.pk


def test_direct_insert_checks_revision_ownership_and_updates_compare_revision_numbers(
    antibody_test, keeper, serology
):
    insert = """
        INSERT INTO catalog_test (code, name, section_id, turnaround, submitter_note,
                                 is_active, revision, current_revision_id)
        VALUES ('DIRECT', 'Direct write', %s, '', '', true, 1, %s)
        RETURNING id
    """
    for revision_id in (antibody_test.current_revision_id, -1):
        reject_sql(insert, (serology.pk, revision_id), "one of its own revisions")
    assert not Test.objects.filter(code="DIRECT").exists()

    (test_id,) = execute(insert, (serology.pk, None))
    assert Test.objects.get(pk=test_id).current_revision_id is None

    update = "UPDATE catalog_test SET current_revision_id = %s WHERE id = %s"
    first = TestRevision.objects.create(test_id=test_id, number=1, content={}, created_by=keeper)
    assert execute(update, (first.pk, test_id)) == 1
    # Insert the larger revision number first so its primary key sorts before the older revision.
    latest = TestRevision.objects.create(test_id=test_id, number=3, content={}, created_by=keeper)
    earlier = TestRevision.objects.create(test_id=test_id, number=2, content={}, created_by=keeper)
    assert latest.pk < earlier.pk
    assert execute(update, (latest.pk, test_id)) == 1
    assert execute(update, (latest.pk, test_id)) == 1
    reject_sql(update, (earlier.pk, test_id), "never goes back")
    reject_sql(update, (None, test_id), "keeps a current revision")
    assert Test.objects.get(pk=test_id).current_revision_id == latest.pk


def test_revision_on_conflict_cannot_rewrite_the_saved_row(antibody_test):
    saved = antibody_test.revisions.get(number=1)
    insert = """
        INSERT INTO catalog_testrevision (test_id, number, content, reason,
                                         created_at, created_by_id)
        SELECT test_id, number, content, 'Replacement reason', created_at, created_by_id
        FROM catalog_testrevision WHERE id = %s
        ON CONFLICT (test_id, number)
    """
    reject_sql(
        insert + " DO UPDATE SET reason = EXCLUDED.reason",
        (saved.pk,),
        "never changes and is never deleted",
    )
    assert execute(insert + " DO NOTHING", (saved.pk,)) == 0
    assert TestRevision.objects.get(pk=saved.pk).reason == saved.reason


def test_merge_applies_revision_pointer_and_deletion_guards(antibody_test, pos_neg):
    earlier = antibody_test.revisions.get(number=1)
    reject_sql(
        """
        MERGE INTO catalog_test AS saved USING (VALUES (%s, %s)) AS input (id, revision_id)
        ON saved.id = input.id
        WHEN MATCHED THEN UPDATE SET current_revision_id = input.revision_id
        """,
        (antibody_test.pk, earlier.pk),
        "never goes back",
    )
    value = pos_neg.values.get(code="NEG")
    reject_sql(
        """
        MERGE INTO catalog_choicevalue AS saved USING (VALUES (%s)) AS input (id)
        ON saved.id = input.id
        WHEN MATCHED THEN DELETE
        """,
        (value.pk,),
        "retired, never deleted",
    )
    assert (
        Test.objects.get(pk=antibody_test.pk).current_revision_id
        == antibody_test.current_revision_id
    )
    assert pos_neg.values.filter(pk=value.pk).exists()


@pytest.mark.django_db(transaction=True)
def test_direct_revision_insert_cannot_commit_with_an_older_current_revision(antibody_test, keeper):
    current = antibody_test.current_revision
    turnaround = "One working day"
    content = {**current.content, "test": {**current.content["test"], "turnaround": turnaround}}
    try:
        with transaction.atomic():
            Test.objects.filter(pk=antibody_test.pk).update(turnaround=turnaround)
            TestRevision.objects.create(
                test=antibody_test,
                number=current.number + 1,
                content=content,
                reason="Direct revision import",
                created_by=keeper,
            )
    except IntegrityError:
        # PostgreSQL may reject the incomplete write or keep the pointer in sync.
        pass

    antibody_test.refresh_from_db()
    latest = antibody_test.revisions.order_by("-number").first()
    assert antibody_test.current_revision_id == latest.pk


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("custom_list", [False, True], ids=["empty-catalog", "custom-choice-list"])
def test_upgrade_from_reference_data_keeps_existing_demo_and_adds_catalog_on_seed(
    demo_env, monkeypatch, custom_list
):
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate(BEFORE_CATALOG)
        assert Test._meta.db_table not in connection.introspection.table_names()
        # The preceding release seeded catalog setup only, before the test catalog tables existed.
        with monkeypatch.context() as previous_release:
            previous_release.setattr(seed, "seed_records", lambda context: None)
            # Rule 26: that release had no code maps either; their seed reads the test catalog.
            previous_release.setattr(terminology_seed, "seed_records", lambda context: None)
            # Both seeds read accession records with the premises column, absent at catalog 0002.
            previous_release.setattr(accession_seed, "seed_records", lambda ctx: None)
            previous_release.setattr(external_ids_seed, "seed_records", lambda ctx: None)
            # Nor the staff authorization register, whose table follows the test catalog.
            later = {"turnaround", "authorizations"}
            previous_release.setattr(
                seeding, "SEED_APPS", tuple(app for app in seeding.SEED_APPS if app not in later)
            )
            # Rule 26: nor results, whose seed enters values on the orders.
            previous_release.setattr(results_seed, "seed_records", lambda context: None)
            call_command("seed_demo", verbosity=0)
        references = stored_rows(REFERENCE_MODELS)
        audit = stored_rows((AuditEvent,))
        assert all(references.values())
        assert demo.is_sealed(Lab.objects.get())

        MigrationExecutor(connection).migrate(latest)
        assert stored_rows(REFERENCE_MODELS) == references
        assert stored_rows((AuditEvent,)) == audit
        assert not any(stored_rows(TEST_CATALOG_MODELS).values())
        reject_sql(
            "UPDATE catalog_section SET code = 'RENAMED' WHERE code = %s",
            ("SEROLOGY",),
            "code never changes once saved",
        )
        if custom_list:
            local = ChoiceList.objects.create(code="LOCAL", name="Local choice list")
        call_command("seed_demo", verbosity=0)
        if custom_list:
            # Ruled (TC-13): the seed's caution stands. It adds the demonstration catalog only
            # where there are no tests and no choice lists, as the release note now says; a
            # catalog the laboratory has begun is left as it is.
            assert not Test.objects.exists()
            assert list(ChoiceList.objects.values_list("pk", flat=True)) == [local.pk]
        else:
            assert Test.objects.exists(), "seed_demo did not add tests to a sealed demo"
            assert all(stored_rows(TEST_CATALOG_MODELS).values())
        assert stored_rows(REFERENCE_MODELS) == references
        assert demo.is_sealed(Lab.objects.get())
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
def test_reversing_and_reapplying_guards_preserves_seeded_rows_and_reset_still_works(
    demo_env, monkeypatch
):
    # Seeded without the demonstration's reference intervals and results, whose own guards
    # (catalog 0006, results 0002) would otherwise refuse first: this test is about 0004's guard.
    import catalog.demo_intervals

    monkeypatch.setattr("catalog.demo_methods.seed_methods", lambda ctx: None)
    with monkeypatch.context() as patch:
        patch.setattr(catalog.demo_intervals, "seed_reference_intervals", lambda ctx: None)
        # Only the catalog release's seed, so an order or turnaround guard cannot refuse first.
        patch.setattr(seeding, "SEED_APPS", ("clients", "animals", "catalog", "terminology"))
        patch.setattr(results_seed, "seed_records", lambda ctx: None)
        call_command("seed_demo", verbosity=0)
    seeded = stored_rows(TEST_CATALOG_MODELS)
    assert all(seeded.values())
    audit = stored_rows((AuditEvent,))
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    # At the guard the titre migration has already been reversed. Compare every column
    # that existed at that point, then the full current rows again after reapplying.
    prior = executor.loader.project_state(BEFORE_GUARDS).apps
    historical = tuple(prior.get_model(model._meta.label) for model in TEST_CATALOG_MODELS)
    before = stored_rows(historical)
    assert not Component.objects.filter(titre__isnull=False).exists()
    rewrite = "UPDATE catalog_testrevision SET reason = 'Transient edit' WHERE id = %s"
    chem = Test.objects.get(code="CHEM")
    history = list(chem.revisions.values_list("number", "reason", "content__test__turnaround"))
    try:
        # Ruled (Known 2): with the demonstration's catalog in place, unapplying 0004 is refused
        # before any trigger is dropped, so the guards stay and nothing is lost.
        with pytest.raises(DatabaseError, match="0004_test_catalog_rules cannot be unapplied"):
            executor.migrate(BEFORE_GUARDS)
        assert stored_rows(historical) == before
        assert stored_rows((AuditEvent,)) == audit
        reject_sql(rewrite, (chem.current_revision_id,), "never changes and is never deleted")
        reject_sql(
            "UPDATE catalog_section SET code = 'RENAMED' WHERE code = %s",
            ("SEROLOGY",),
            "code never changes once saved",
        )
    finally:
        MigrationExecutor(connection).migrate(latest)

    assert stored_rows(TEST_CATALOG_MODELS) == seeded
    assert stored_rows((AuditEvent,)) == audit
    reject_sql(rewrite, (chem.current_revision_id,), "never changes and is never deleted")
    supervisor = chem.current_revision.created_by
    changed = update_test(
        actor=supervisor,
        test_id=chem.pk,
        expected_revision=chem.revision,
        turnaround="Visitor turnaround",
        reason="Demonstration exercise",
    )
    call_command("seed_demo", verbosity=0)
    assert Test.objects.get(code="CHEM").current_revision_id == changed.current_revision_id
    assert changed.revisions.count() == chem.current_revision.number + 1

    call_command("reset_demo", interactive=False, verbosity=0)
    restored = Test.objects.get(code="CHEM")
    assert restored.current_revision.number == chem.current_revision.number
    assert restored.current_revision.content["test"]["id"] == restored.pk
    assert (
        list(restored.revisions.values_list("number", "reason", "content__test__turnaround"))
        == history
    )
    assert not AuditEvent.objects.filter(reason="Demonstration exercise").exists()
    assert demo.is_sealed(Lab.objects.get())


@pytest.mark.parametrize("use_test", [True, False], ids=["test-present", "choice-list-present"])
def test_existing_catalog_disqualifies_an_unconfigured_database_from_reset(demo_env, use_test):
    if use_test:
        section = Section.objects.create(code="LOCAL", name="Local section")
        local = Test.objects.create(code="LOCAL", name="Local test", section=section)
    else:
        local = ChoiceList.objects.create(code="LOCAL", name="Local choice list")
    initial = stored_rows(TEST_CATALOG_MODELS)

    with pytest.raises(
        CommandError, match="no demonstration laboratory but is not empty"
    ) as failure:
        call_command("reset_demo", interactive=False, verbosity=0)
    assert local._meta.db_table in str(failure.value)
    assert stored_rows(TEST_CATALOG_MODELS) == initial
    assert not Lab.objects.exists()

    warnings = StringIO()
    call_command("seed_demo", stderr=warnings, verbosity=0)
    assert "without its seal" in warnings.getvalue()
    assert local._meta.db_table in warnings.getvalue()
    assert stored_rows(TEST_CATALOG_MODELS) == initial
    with pytest.raises(CommandError, match="no valid demonstration seal"):
        call_command("reset_demo", interactive=False, verbosity=0)
    assert stored_rows(TEST_CATALOG_MODELS) == initial


def test_setup_creates_no_catalog_and_a_matching_demo_name_does_not_allow_reset(demo_env):
    setup_lab(
        lab_name=DEMO_LAB_NAME,
        username="owner",
        email="owner@example.invalid",
        password="a-long-unique-passphrase-93",
    )
    assert not any(stored_rows(TEST_CATALOG_MODELS).values())
    assert not demo.is_sealed(Lab.objects.get())
    with pytest.raises(CommandError, match="no valid demonstration seal"):
        call_command("reset_demo", interactive=False, verbosity=0)
    assert not any(stored_rows(TEST_CATALOG_MODELS).values())


@pytest.mark.django_db(transaction=True)
def test_sealed_demo_catalog_migration_round_trip_and_reseed(demo_env, monkeypatch):
    """Exercise the requested rehearsal in pytest's disposable database."""
    from django.db.migrations.exceptions import IrreversibleError

    from catalog.tests.test_lab_tests import original_demo_tests

    # The later result, referral, export, result file and charge history guards would refuse
    # first. Keep the predecessor seed for this reversal and exercise the full catalog on reset.
    with monkeypatch.context() as patch, modify_settings(INSTALLED_APPS={"remove": "billing"}):
        patch.setattr(results_seed, "seed_records", lambda ctx: None)
        patch.setattr("referrals.seed.seed_records", lambda ctx: None)
        patch.setattr("exports.seed.seed_records", lambda ctx: None)
        patch.setattr("imports.seed.seed_records", lambda ctx: None)
        call_command("seed_demo", verbosity=0)
    before = stored_rows(REFERENCE_MODELS)
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        try:
            MigrationExecutor(connection).migrate(BEFORE_CATALOG)
        except (IrreversibleError, DatabaseError) as refused:
            # Ruled (Known 2): a populated downgrade is refused, before anything is dropped.
            assert "cannot be unapplied" in str(refused) or isinstance(refused, IrreversibleError)
            assert Test.objects.count() == 9
        else:
            assert demo.is_sealed(Lab.objects.get())
            assert stored_rows(REFERENCE_MODELS) == before
    finally:
        MigrationExecutor(connection).migrate(latest)
    call_command("reset_demo", interactive=False, verbosity=0)
    assert (
        original_demo_tests().count(),
        ChoiceList.objects.count(),
    ) == (9, 9)  # the supplied finding and susceptibility examples add five lists
    finding = Test.objects.get(code="DEMO-FIND").components.get()
    assert finding.kind == "culture"
    assert {finding.amount_list.code, finding.identification_list.code} == {"DEMO-AMT", "DEMO-ID"}
    assert Test.objects.get(code="DEMO-TITRE").components.get().kind == "titre"
    assert (
        Test.objects.get(code="DEMO-CALC").components.get(code="SHARE").calculation["operation"]
        == "ratio"
    )
    assert demo.is_sealed(Lab.objects.get())
    seeded = stored_rows(TEST_CATALOG_MODELS)
    events = stored_rows((AuditEvent,))
    call_command("seed_demo", verbosity=0)
    assert stored_rows(TEST_CATALOG_MODELS) == seeded
    assert stored_rows((AuditEvent,)) == events
