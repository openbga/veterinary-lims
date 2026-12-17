"""Independent checks of the supervisor dashboard's index and demonstration receipts."""

import subprocess
import tarfile
from datetime import UTC, datetime, timedelta
from io import BytesIO, StringIO
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags

from accessions.models import Accession
from accessions.specimen_models import Decision, Specimen
from accessions.tests.test_check_derived_upgrade_from_main import (
    DEMO_PASSWORD,
    EMPTY_CUSTODY,
    EMPTY_RECEIPT_TABLES,
    EMPTY_RETENTION,
    EMPTY_SUBMISSION_TABLES,
    counts_after_reviews,
    historical_reports_schema,
    run_main,
    specimen_rows,
    table_counts,
)
from accessions.tests.test_order_upgrade import applied, migrate
from accounts.models import User
from core.audit import record_event
from core.models import AuditEvent
from indicators.tests.receipt_tables import receipt_tables

BEFORE = ("accessions", "0032_order_panel_rules")
# The amended reports item (0052) and the official forms item (0057) follow 0051; 0058 merges them.
# The add-on tests item (0053) follows 0052; 0059 merges it with 0058 and carries the guard too.
# The group subjects item (0052) follows 0051; 0060 merges it with 0059 and carries the guard.
# The many animals item (0053) follows 0052; 0061 merges it with 0060 and carries the guard too.
# The pooled specimens item (0054) follows 0053; 0062 merges it with 0061 and carries the guard.
AFTER = "0062_merge_0054_pool_records_0061_merge"
# Tables of later items that the upgrade creates empty, besides those of reviews and reports.
LATER_EMPTY = {
    **EMPTY_SUBMISSION_TABLES,
    "catalog_breakpoint": 0,
    "catalog_organismgroup": 0,
    "catalog_organismgroup_members": 0,
    **EMPTY_RETENTION,
    **EMPTY_CUSTODY,
    **EMPTY_RECEIPT_TABLES,
    "accessions_officialdeclaration": 0,
    "accessions_officialorder": 0,
    "results_resultcall": 0,
    "results_callline": 0,
    "conditions_condition": 0,
    "conditions_rule": 0,
    "conditions_match": 0,
    "conditions_notification": 0,
    "results_narrativesnippet": 0,
    "results_orderfile": 0,
    "results_orderfilerevision": 0,
    "results_necropsycase": 0,
    "results_caseapproval": 0,
    "results_casedisposition": 0,
    "results_casesummary": 0,
    "results_caseassignment": 0,
    "results_preliminaryreportdeadline": 0,
}
BASE = "5b08fdb"
REFERENCE = "CAH-8790"


@pytest.fixture
def restore_tip():
    yield
    migrate()


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", DEMO_PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


@pytest.fixture
def base_tree(tmp_path):
    root = Path(__file__).resolve().parents[2]
    available = subprocess.run(["git", "cat-file", "-e", f"{BASE}^{{commit}}"], cwd=root)
    if available.returncode:
        pytest.skip(f"needs baseline commit {BASE}, absent from a shallow clone")
    archive = subprocess.check_output(["git", "archive", BASE], cwd=root)
    with tarfile.open(fileobj=BytesIO(archive)) as source:
        source.extractall(path=tmp_path, filter="data")
    return tmp_path


def _decision_index():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() "
            "AND tablename = 'accessions_specimen' AND indexname = 'specimen_decided_at'"
        )
        return cursor.fetchone()


def _accession_history():
    return list(AuditEvent.objects.filter(object_type__startswith="accessions.").values())


@pytest.mark.django_db(transaction=True)
def test_seed_from_predecessor_upgrades_unchanged_and_refuses_reverse(
    base_tree, demo_env, restore_tip
):
    historical = historical_reports_schema(BEFORE, "0008_panel_rules")
    assert applied()[-1] == BEFORE[1] and _decision_index() is None
    assert connection.settings_dict["NAME"].startswith("test_")
    run_main(base_tree, "seed_demo", "--verbosity=0")
    assert not Accession.objects.filter(client_reference=REFERENCE).exists()
    before_counts, before_specimens, history = table_counts(), specimen_rows(), _accession_history()
    assert before_specimens and history
    assert before_counts.keys().isdisjoint(EMPTY_SUBMISSION_TABLES)
    assert EMPTY_RECEIPT_TABLES.keys().isdisjoint(before_counts)
    expected = counts_after_reviews(before_counts, historical) | LATER_EMPTY

    migrate()
    assert applied()[-1] == AFTER
    (index,) = _decision_index()
    assert "(decided_at) WHERE (decided_at IS NOT NULL)" in index
    assert (table_counts(), specimen_rows(), _accession_history()) == (
        expected,
        before_specimens,
        history,
    )

    call_command("seed_demo", verbosity=0, stdout=StringIO())
    assert not Accession.objects.filter(client_reference=REFERENCE).exists()
    with pytest.raises(IntegrityError, match="manage.py migrate"):
        migrate([BEFORE])
    assert applied()[-1] == AFTER and _decision_index() == (index,)
    migrate()  # restore empty dependent tables unapplied before the refusal
    assert (table_counts(), specimen_rows(), _accession_history()) == (
        expected,
        before_specimens,
        history,
    )


@pytest.mark.django_db(transaction=True)
def test_reverse_succeeds_when_empty_but_refuses_with_accession_history_alone(cs, restore_tip):
    migrate([BEFORE])
    assert applied()[-1] == BEFORE[1] and _decision_index() is None
    migrate([("accessions", AFTER)])
    assert applied()[-1] == AFTER and _decision_index() is not None

    with transaction.atomic():
        event = record_event(
            actor=cs,
            action="accession.received",
            obj=Accession(pk=100_000),
            reason="Synthetic migration guard history.",
        )
    assert not Accession.objects.exists() and not Specimen.objects.exists()
    with pytest.raises(IntegrityError, match="manage.py migrate"):
        migrate([BEFORE])
    assert applied()[-1] == AFTER and _decision_index() is not None
    assert list(AuditEvent.objects.filter(pk=event.pk)) == [event]


def _last_month_specimens(moment, zone):
    accession = Accession.objects.get(client_reference=REFERENCE)
    local_now = moment.astimezone(zone)
    previous = (local_now.date().replace(day=1) - timedelta(days=1)).replace(day=15)
    receipt = datetime(previous.year, previous.month, previous.day, 10, tzinfo=zone)
    assert accession.received_at == receipt
    assert accession.collected_on == previous
    specimens = list(accession.specimens.select_related("rejection_reason").order_by("sequence"))
    assert [item.decision for item in specimens] == [
        Decision.ACCEPTED,
        Decision.REJECTED,
        Decision.DEVIATION,
    ]
    assert specimens[1].rejection_reason.code == "QNS"
    assert specimens[2].client_consulted
    for specimen in specimens:
        assert specimen.is_demonstration
        assert specimen.decided_at == receipt + timedelta(hours=1) < moment
        event = AuditEvent.objects.get(
            object_type="accessions.specimen", object_id=str(specimen.pk), action="specimen.added"
        )
        assert (event.actor_id, event.occurred_at) == (specimen.decided_by_id, specimen.decided_at)
        assert datetime.fromisoformat(event.after["decided_at"]) == specimen.decided_at
        assert event.after["is_demonstration"] is True
    return specimens


def _outcomes(client):
    client.force_login(User.objects.get(username="demo_supervisor"))
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    (panel,) = [
        value
        for value in response.context["figures"]
        if value["key"] == "accessions.receipt_outcomes"
    ]
    assert not panel["failed"]
    page = client.get(panel["data"]["url"])
    return page, receipt_tables(page)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "zone_name, local_day",
    [
        pytest.param(
            "Pacific/Kiritimati", datetime(2026, 12, 1, 0, 0, 30), id="first-day-utc-plus-14"
        ),
        pytest.param(
            "Pacific/Pago_Pago", datetime(2026, 11, 30, 23, 59, 30), id="last-day-utc-minus-11"
        ),
    ],
)
def test_twice_seeded_and_reset_at_laboratory_month_edges(
    client, settings, monkeypatch, demo_env, zone_name, local_day
):
    settings.TIME_ZONE = zone_name
    zone = ZoneInfo(zone_name)
    moment = local_day.replace(tzinfo=zone).astimezone(UTC)
    monkeypatch.setattr(timezone, "now", lambda: moment)

    with timezone.override(UTC):
        call_command("seed_demo", verbosity=0, stdout=StringIO())
        _last_month_specimens(moment, zone)
        before = specimen_rows(), _accession_history()
        call_command("seed_demo", verbosity=0, stdout=StringIO())
        assert (specimen_rows(), _accession_history()) == before
        call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())
        specimens = _last_month_specimens(moment, zone)
        assert timezone.now() == moment

    assert not Accession.objects.filter(received_at__gt=moment).exists()
    assert not Specimen.objects.filter(decided_at__gt=moment).exists()
    assert not AuditEvent.objects.filter(occurred_at__gt=moment).exists()
    _, data = _outcomes(client)
    current, previous = data["current"], data["previous"]
    assert current["decided"] > 0 and current["rejected"] > 0
    assert (previous["decided"], previous["rejected"], previous["deviation"]) == (3, 1, 1)
    assert Specimen.objects.filter(decision=Decision.DEVIATION, client_consulted=False).exists()

    response = client.get(previous["decided_url"])
    assert response.status_code == 200
    rows = list(response.context["page_obj"])
    assert {row["record_id"] for row in rows} == {specimen.pk for specimen in specimens}
    for specimen in specimens:
        assert specimen.display_code in response.content.decode()
        detail = client.get(reverse("accessions:specimen-detail", args=[specimen.pk]))
        assert detail.status_code == 200 and specimen.display_code in detail.content.decode()


@pytest.mark.django_db
def test_receipt_outcomes_identifies_counts_and_chart_from_demonstration_specimens(
    client, demo_env, monkeypatch, settings
):
    """Proposed rule 24 coverage for aggregates; the prior ruling marks specimen identifiers."""
    settings.TIME_ZONE = "America/New_York"
    moment = datetime(2026, 12, 3, 17, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: moment)
    call_command("seed_demo", verbosity=0, stdout=StringIO())

    response, data = _outcomes(client)
    assert data["previous"]["decided"] == 3 and data["previous"]["rejected"] == 1
    assert data["chart"]["points"]
    linked = client.get(data["previous"]["decided_url"])
    assert linked.status_code == 200
    specimens = list(linked.context["page_obj"])
    assert len(specimens) == 3 and all(row["evidence"]["demo"] for row in specimens)
    html = response.content.decode()
    marker = html.index('id="rejected"')
    group = html[html.rindex("<section", 0, marker) : html.index("</section>", marker)]
    # Ruled (Question): no mark on a count, which is not an invented value; the list a count
    # opens shows each demonstration specimen with its label (asserted above).
    assert "demonstration" not in strip_tags(group).casefold()
