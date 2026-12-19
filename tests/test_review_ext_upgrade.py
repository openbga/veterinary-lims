"""Independent PostgreSQL checks for the external identifiers deployment and demo."""

import re
from hashlib import sha256
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings
from django.urls import reverse
from django.utils.html import strip_tags

from accessions.models import Accession, AccessionCounter, AccessionSettings, Status, Subject
from accessions.specimen_models import RejectionReason, Specimen
from accounts.models import User
from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter
from clients.models import Client
from core import demo, security_settings, seeding
from core.management.commands.seed_demo import DEMO_LAB_NAME
from core.models import AuditEvent, Lab
from external_ids.models import ExternalIdentifier, ExternalSystem, RecordKind
from external_ids.services import add_identifier, create_system, update_system


@pytest.fixture(autouse=True)
def seed_before_panels(monkeypatch):
    """Rule 26: these releases' demonstrations had no panels (the panels item); seed without them,
    so the order seed orders the panel's tests one by one as before."""
    monkeypatch.setattr("catalog.demo_panels.seed_demo_panels", lambda ctx: None)
    monkeypatch.setattr("accessions.order_seed.seed_panel_order", lambda *args, **kwargs: None)


APP = "external_ids"
MIGRATION = (APP, "0001_external_identifiers")
EXTERNAL_MODELS = (ExternalSystem, ExternalIdentifier)
EXTERNAL_TABLES = {model._meta.db_table for model in EXTERNAL_MODELS}
EARLIER_MODELS = (
    Lab,
    User,
    Client,
    Animal,
    AnimalIdentifier,
    AnimalNumberCounter,
    Accession,
    Subject,
    AccessionSettings,
    AccessionCounter,
    Specimen,
    RejectionReason,
    AuditEvent,
)


def command(name, *args, **options):
    call_command(name, *args, verbosity=0, stdout=StringIO(), **options)


def migrate(*args):
    command("migrate", *args, interactive=False)


def schema():
    executor = MigrationExecutor(connection)
    return set(executor.loader.applied_migrations), set(connection.introspection.table_names())


def stored_rows(*models):
    return {model._meta.label: list(model.objects.order_by("pk").values()) for model in models}


@pytest.fixture
def restore_migrations(transactional_db):
    yield
    executor = MigrationExecutor(connection)
    targets = executor.loader.graph.leaf_nodes()
    if executor.migration_plan(targets):
        migrate()


@pytest.fixture
def demo_environment(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-private-fixture-7713")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


@pytest.fixture
def seeded(demo_environment):
    command("seed_demo")


@pytest.mark.django_db(transaction=True)
def test_populated_specimens_release_upgrades_then_resets(
    restore_migrations, demo_environment, monkeypatch
):
    full_applied, full_tables = schema()
    migrate(APP, "zero")
    previous_schema = (full_applied - {MIGRATION}, full_tables - EXTERNAL_TABLES)
    assert schema() == previous_schema

    with monkeypatch.context() as earlier:
        earlier.setattr(seeding, "SEED_APPS", tuple(app for app in seeding.SEED_APPS if app != APP))
        command("seed_demo")
    before = stored_rows(*EARLIER_MODELS)
    assert all(before.values())
    assert demo.is_sealed(Lab.objects.get())

    with pytest.raises(CommandError, match="migrations the database lacks"):
        command("reset_demo", interactive=False)
    assert schema() == previous_schema
    assert stored_rows(*EARLIER_MODELS) == before

    migrate()
    assert schema() == (full_applied, full_tables)
    assert stored_rows(*EARLIER_MODELS) == before
    command("seed_demo")
    assert stored_rows(*EARLIER_MODELS) == before
    assert not ExternalSystem.objects.exists() and not ExternalIdentifier.objects.exists()

    client_services = User.objects.get(username="demo_client_services")
    supervisor = User.objects.get(username="demo_supervisor")
    system = create_system(
        actor=supervisor, code="EX-UPGRADE", name="Example Upgrade Lab", scheme="Sample number"
    )
    specimen = Specimen.objects.exclude(accession__status=Status.CANCELLED).order_by("pk").first()
    assert specimen is not None
    for kind, carrier in (
        (RecordKind.ACCESSION, specimen.accession),
        (RecordKind.ANIMAL, specimen.subject.animal),
        (RecordKind.SPECIMEN, specimen),
    ):
        row = add_identifier(
            actor=client_services,
            kind=kind,
            record_id=carrier.pk,
            system=system.pk,
            value="EX-101",
            system_shown=str(system),
        )
        assert row.record == carrier
        assert AuditEvent.objects.filter(
            object_type="external_ids.externalidentifier",
            object_id=str(row.pk),
            action="external_identifier.added",
        ).exists()

    command("reset_demo", interactive=False)
    assert demo.is_sealed(Lab.objects.get())
    assert not ExternalSystem.objects.filter(code="EX-UPGRADE").exists()
    assert ExternalSystem.objects.count() == 5
    assert ExternalIdentifier.objects.count() == 7
    assert set(ExternalIdentifier.objects.values_list("kind", flat=True)) == set(RecordKind.values)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("record_kept", [True, False], ids=["system-only", "audit-only"])
def test_reverse_refuses_an_independent_record_or_audit_event(
    restore_migrations, staff, record_kept
):
    if record_kept:
        ExternalSystem.objects.create(code="EX-KEPT", name="Example Kept", scheme="Test number")
        assert not AuditEvent.objects.exists()
    else:
        supervisor = staff("example-review-supervisor", "supervisor")
        AuditEvent.objects.create(
            actor=supervisor,
            action="external_identifier.ended",
            object_type="external_ids.externalidentifier",
            object_id="81",
            reason="Example audit history",
        )
        assert not ExternalSystem.objects.exists() and not ExternalIdentifier.objects.exists()

    before_schema = schema()
    before_rows = stored_rows(*EXTERNAL_MODELS, AuditEvent)
    assert MIGRATION in before_schema[0] and EXTERNAL_TABLES <= before_schema[1]
    with pytest.raises(DatabaseError, match=r"manage\.py migrate"):
        migrate(APP, "zero")
    assert schema() == before_schema
    assert stored_rows(*EXTERNAL_MODELS, AuditEvent) == before_rows


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("app", "target", "external_kept", "message", "external_removed"),
    [
        # The accession group subjects stand on the animal groups (animals 0006), which stand on
        # 0005, so unapplying animals meets the guard of the accessions migrations first.
        ("animals", "0002", True, "Accession records or their history exist", False),
        ("accessions", "0002", True, "Systems or identifiers of other systems", False),
        ("accessions", "0002", False, "Accession records or their history exist", True),
    ],
    ids=[
        "accessions-guard-before-animals",
        "external-guard-before-accessions",
        "accessions-guard-after-empty-external",
    ],
)
@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
def test_unapply_preserves_guard_order(
    restore_migrations,
    demo_environment,
    monkeypatch,
    app,
    target,
    external_kept,
    message,
    external_removed,
):
    # Run the external identifiers guard on its own release schema and seed.
    migrate("submissions", "zero")
    migrate("custody", "zero")  # Ruled (34): custody also depends on accessions.
    migrate("runs", "zero")  # The runs item also depends on accessions.
    migrate("results", "zero")
    migrate("turnaround", "zero")
    migrate("labels", "zero")
    monkeypatch.setattr(
        seeding,
        "SEED_APPS",
        tuple(
            a
            for a in seeding.SEED_APPS
            if a not in ("labels", "turnaround", "results", "submissions", "exports")
        ),
    )
    with modify_settings(INSTALLED_APPS={"remove": "billing"}):
        if external_kept:
            command("seed_demo")
        else:
            with monkeypatch.context() as earlier:
                earlier.setattr(
                    seeding, "SEED_APPS", tuple(a for a in seeding.SEED_APPS if a != APP)
                )
                command("seed_demo")
    before_applied, before_tables = schema()
    before_rows = stored_rows(*EARLIER_MODELS)
    assert all(before_rows.values())
    before_external = stored_rows(*EXTERNAL_MODELS)
    assert all(bool(rows) == external_kept for rows in before_external.values())
    with pytest.raises(DatabaseError, match=message):
        migrate(app, target)
    if external_removed:
        assert schema() == (before_applied - {MIGRATION}, before_tables - EXTERNAL_TABLES)
    else:
        assert schema() == (before_applied, before_tables)
        assert stored_rows(*EXTERNAL_MODELS) == before_external
    assert stored_rows(*EARLIER_MODELS) == before_rows
    migrate(APP)
    assert schema() == (before_applied, before_tables)
    assert stored_rows(*EARLIER_MODELS) == before_rows


@pytest.mark.django_db
def test_second_seed_preserves_external_configuration_and_history(seeded):
    supervisor = User.objects.get(username="demo_supervisor")
    system = ExternalSystem.objects.get(code="CAH-VISIT")
    update_system(
        actor=supervisor,
        system_id=system.pk,
        expected_revision=system.revision,
        name="Example Hospital Visit Registry",
        reason="Example visitor change",
    )
    before = stored_rows(*EXTERNAL_MODELS, AuditEvent)
    assert ExternalSystem.objects.count() == 5 and ExternalIdentifier.objects.count() == 7
    command("seed_demo")
    assert stored_rows(*EXTERNAL_MODELS, AuditEvent) == before


@pytest.mark.django_db
def test_reset_identifies_a_database_with_only_external_configuration(demo_environment):
    ExternalSystem.objects.create(code="EX-PRIVATE", name="Example Local Lab", scheme="Batch")
    before = stored_rows(*EXTERNAL_MODELS, Lab, User, AuditEvent)
    with pytest.raises(CommandError, match=r"not empty.*external_ids_externalsystem"):
        command("reset_demo", interactive=False)
    assert stored_rows(*EXTERNAL_MODELS, Lab, User, AuditEvent) == before


@pytest.mark.django_db
def test_setup_lab_loads_no_external_systems_and_never_seals_the_database(
    demo_environment, monkeypatch
):
    monkeypatch.setenv("SETUP_ADMIN_PASSWORD", "a-long-unique-passphrase-93")
    command(
        "setup_lab",
        lab_name=DEMO_LAB_NAME,
        admin_username="example-owner",
        admin_email="owner@example.invalid",
    )
    assert User.objects.filter(username="example-owner").exists()
    assert not ExternalSystem.objects.exists() and not ExternalIdentifier.objects.exists()
    assert not demo.is_sealed(Lab.objects.get())
    before = stored_rows(*EXTERNAL_MODELS, Lab, User, AuditEvent)
    with pytest.raises(CommandError, match="no valid demonstration seal"):
        command("reset_demo", interactive=False)
    assert stored_rows(*EXTERNAL_MODELS, Lab, User, AuditEvent) == before


def test_release_settings_are_pinned_with_only_the_app_added(settings):
    contents = Path(settings.BASE_DIR, "config", "settings.py").read_bytes()
    assert (
        security_settings.module_digest("config.settings")
        == (sha256(contents).hexdigest())
        == security_settings.RELEASE_SETTINGS_SHA256
    )
    # Removing the interface language (its middleware, languages, catalogues and formats)
    # restores the settings of the result file import release.
    language = (
        b"    # Activates the signed-in person's chosen language for the request, English "
        b"otherwise, and\n    # puts English back when the answer is ready (core.language).\n"
        b'    "core.language.LanguageMiddleware",\n'
    )
    assert contents.count(language) == 1
    contents = contents.replace(language, b"")
    start = contents.index(b"# The languages a person can choose for the interface")
    end = contents.index(b'FORMAT_MODULE_PATH = ["config.formats"]\n') + len(
        b'FORMAT_MODULE_PATH = ["config.formats"]\n'
    )
    contents = contents[:start] + contents[end:]
    assert sha256(contents).hexdigest() == (
        "17770b289a816bbf107929b2ca402b5a1757b7f4944a190b0209dfa5c8f56cd5"
    )
    # Removing the result file import app restores the settings of the authorizations release.
    imports = b'    "imports",\n'
    assert contents.count(imports) == 1
    contents = contents.replace(imports, b"")
    assert sha256(contents).hexdigest() == (
        "ebb605a27a3f8f307bf0806b5d35fc33c6bc927b2a467cae302ddc4b46cbc2fa"
    )
    # Removing authorizations restores the exact settings it was merged onto (b9fca4a5
    # added only the installed app).
    authorizations = b'    "authorizations",\n'
    assert contents.count(authorizations) == 1
    contents = contents.replace(authorizations, b"")
    assert sha256(contents).hexdigest() == (
        "0ee629dd2701cdf13bc8fdc3dccb921ddc023ab4a3a796c716f1b824986cb702"
    )
    # Removing the obsolete method setting's detection restores the preceding release.
    legacy = (
        b"# Obsolete. Read only to tell administrators to remove it. "
        b"Every new order requires approval.\n"
        b'ORDER_TESTS_WITHOUT_METHOD = os.environ.get("ORDER_TESTS_WITHOUT_METHOD", '
        b'"false").lower() == "true"\n'
    )
    assert contents.count(legacy) == 1
    contents = contents.replace(legacy, b"")
    assert sha256(contents).hexdigest() == (
        "3d80b063b7e5d3260ecb9d8342f95eadc12cc07b473d240ff93f581da8eafce6"
    )
    # Removing the holds app restores the exact settings before it.
    holds = b'    "holds",\n'
    assert contents.count(holds) == 1
    contents = contents.replace(holds, b"")
    # Removing only the export outbox registration then restores the settings before it.
    exports = b'    "exports",\n'
    assert contents.count(exports) == 1
    contents = contents.replace(exports, b"")
    # Removing only the runs app then restores the exact settings of the billing release.
    runs = b'    "runs",\n'
    assert contents.count(runs) == 1
    contents = contents.replace(runs, b"")
    assert sha256(contents).hexdigest() == (
        "ff56b6aa59b1abdeb9d06488c9b25d381d277fa5cd39bbc3091e81dd73eb0ce8"
    )
    # Removing only the billing app restores the exact settings of the referral release.
    billing = b'    "billing",\n'
    assert contents.count(billing) == 1
    contents = contents.replace(billing, b"")
    assert sha256(contents).hexdigest() == (
        "1a6e31a121da4eac9a2a2492d73ea605134e431fdf42ef5d769fea46b01b34b8"
    )
    # The referrals item adds one installed app; removing it restores the settings pinned below.
    registration = b'    "referrals",\n'
    assert contents.count(registration) == 1
    contents = contents.replace(registration, b"")
    # Assistant access adds its application, its protocol-boundary middleware and the demo's
    # allowed clients; removing exactly those restores develop's settings, pinned after the loop.
    for added in (
        b'    "assistants",\n',
        b"    # While assistant access is off its protocol and OAuth addresses do not exist; the\n"
        b"    # protocol's addresses never read a browser's cookies (assistants.middleware).\n"
        b'    "assistants.middleware.ProtocolBoundaryMiddleware",\n',
        b"# A sealed public demonstration accepts no assistant until its operator names one"
        b" by client ID\n# (assistants.base.demo_allows).\n"
        b"ASSISTANT_DEMO_CLIENTS = tuple(\n"
        b"    value.strip()\n"
        b'    for value in os.environ.get("ASSISTANT_DEMO_CLIENTS", "").split(",")\n'
        b"    if value.strip()\n"
        b")\n",
    ):
        assert contents.count(added) == 1
        contents = contents.replace(added, b"")
    assert sha256(contents).hexdigest() == (
        "39941208f76ad4bc29aaa1b4b6873bc31024bc7d9916bca3ba95dd5a1b7cec21"
    )
    # The monthly indicators add one installed app and change no security fact.
    indicators = b'    "indicators",\n'
    assert contents.count(indicators) == 1
    contents = contents.replace(indicators, b"")
    # Retention and legal custody each add one installed app to 37d9f457, next to the submissions
    # registration and the notification records application. Every prior byte remains pinned below.
    assert sha256(contents).hexdigest() == (
        "5625ca109ca70e90f848588972da3bf2813ea131029c68579962ba37b1dd74b0"
    )
    # Ruled (34): removing custody, with the other added apps below, restores the exact release
    # settings at 37d9f457.
    custody = b'    "custody",\n'
    assert contents.count(custody) == 1
    contents = contents.replace(custody, b"")
    retention = b'    "retention",\n'
    assert contents.count(retention) == 1
    contents = contents.replace(retention, b"")
    # Removing the one submissions registration and the one application the notification
    # records item adds (with no other settings change) restores the exact parent (37d9f457).
    submissions = b'    "submissions",\n'
    assert contents.count(submissions) == 1
    contents = contents.replace(submissions, b"")
    conditions = b'    "conditions",\n'
    assert contents.count(conditions) == 1
    contents = contents.replace(conditions, b"")
    assert sha256(contents).hexdigest() == (
        "ee7d93581dab7851b668cf431b3a2e42f402e4b15e4ec2fcded751c5d5e8aef0"
    )
    # Ruled (reports, cbd637d): removing reports restores the exact settings of the independent
    # review lane (only an installed app added; no security fact changes).
    reports = b'    "reports",\n'
    assert contents.count(reports) == 1
    contents = contents.replace(reports, b"")
    assert sha256(contents).hexdigest() == (
        "a0f81606a24a98952fb0a9ee8ee5f7dfa436d598291cbfe4e72d5ae6e4f4ae4c"
    )
    # Ruled (381d4ef): removing results restores the exact settings of main with turnaround.
    results = b'    "results",\n'
    assert contents.count(results) == 1
    contents = contents.replace(results, b"")
    assert sha256(contents).hexdigest() == (
        "8a4208f7735e706df89afe19ab4ba86d39b45f8ce77aa0f90fb768d4cb3cb3a7"
    )
    # Ruled (b2fe7c9): removing turnaround restores the exact labels-lane settings.
    turnaround = b'    "turnaround",\n'
    assert contents.count(turnaround) == 1
    contents = contents.replace(turnaround, b"")
    assert sha256(contents).hexdigest() == (
        "186fa20a65a82f73ce118b672ac8f17c131e62d252639f4c4bbaba03b6f64cbd"
    )
    # Ruled (6acc60d): removing labels restores the exact premises-lane settings.
    labels = b'    "labels",\n'
    assert contents.count(labels) == 1
    before_labels = contents.replace(labels, b"")
    assert sha256(before_labels).hexdigest() == (
        "921270e925ef2ddac3a0fc3905dab99e09b0910298c594faf589fabc41c5839b"
    )
    registration = b'    "external_ids",\n'
    assert contents.count(registration) == 1
    earlier_release = before_labels.replace(registration, b"")
    assert sha256(earlier_release).hexdigest() == (
        "38f9e305d66b897c5749677870721469a01ef31d1606b453c503bd3b27ab5273"
    )  # Ruled (46f4550): config/settings.py on main before adding external_ids.
    assert security_settings.changed_settings(*security_settings.FILES) == []


@pytest.mark.django_db
def test_seeded_identifier_stays_marked_as_demo_in_lookup_after_a_system_rename(
    seeded, client, settings
):
    settings.SECURE_SSL_REDIRECT = False
    supervisor = User.objects.get(username="demo_supervisor")
    identifier = ExternalIdentifier.objects.select_related("system").get(value="V-20944")
    system = identifier.system
    update_system(
        actor=supervisor,
        system_id=system.pk,
        expected_revision=system.revision,
        name="Northwood Practice",
        reason="Test a system rename",
    )
    client.force_login(supervisor)
    detail_url = reverse("external_ids:detail", args=[identifier.pk])

    response = client.get(reverse("external_ids:find"), {"q": identifier.value})
    assert response.status_code == 200
    rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", response.content.decode(), flags=re.DOTALL)
    row = next(row for row in rows if f'href="{detail_url}"' in row)
    rendered = " ".join(strip_tags(row).split())
    assert identifier.value in rendered and "Northwood Practice" in rendered
    assert re.search(r"\b(demo(?:nstration)?|example|synthetic)\b", rendered, re.IGNORECASE), (
        rendered
    )
