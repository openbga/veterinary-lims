"""A historical release and its bytes survive an upgrade from the report notices schema."""

import pytest
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.models import Accession, Status, Subject
from reports.content import canonical, person
from reports.models import Amendment, AmendmentTarget, ReportVersion
from reports.tests.conftest import release
from reports.tests.test_amendments import amend
from reports.tests.test_database import sha
from reports.tests.test_upgrade import rows

NOTICES = ("reports", "0003_report_notices")
RECEIPT = ("accessions", "0051_specimen_decided_at_index")


def previous_release(old, clerk, rex, serum, releaser):
    """Use only fields from the predecessor, even in a shallow checkout."""
    now = timezone.now()
    day = laboratory_date(now)
    number = f"{day.year % 100:02d}-000001"
    accession = old.get_model("accessions.Accession").objects.create(
        number=number,
        year=day.year,
        sequence=1,
        status="final",
        submitter_id=rex.client_id,
        bill_to_id=rex.client_id,
        client_reference="CASE-62",
        collected_on=day,
        received_at=now,
        received_by_id=clerk.pk,
        created_by_id=clerk.pk,
        route="courier",
    )
    subject = old.get_model("accessions.Subject").objects.create(
        accession=accession,
        sequence=1,
        animal_id=rex.pk,
        species_id=rex.species_id,
        breed_id=rex.breed_id,
        sex=rex.sex,
        birth_date=rex.birth_date,
    )
    reason = old.get_model("accessions.RejectionReason").objects.create(
        code="ID", label="Identifier missing"
    )
    old.get_model("accessions.Specimen").objects.create(
        accession=accession,
        subject=subject,
        code=f"{number}-1",
        sequence=1,
        specimen_type_id=serum.pk,
        coolant_state="cold",
        created_by_id=clerk.pk,
        decision="rejected",
        decided_at=now,
        decided_by_id=clerk.pk,
        rejection_reason=reason,
        rejection_note="Example case, no identifier.",
    )
    code = f"{number}-R1"
    content = canonical({"accession": {"client_reference": accession.client_reference}})
    pdf = b"%PDF-1.4 synthetic predecessor"
    metadata = canonical(
        {
            "code": code,
            "number": 1,
            "kind": "final",
            "released_at": now.isoformat(),
            "released_by": person(releaser),
            "replaces": [],
            "replaced_kinds": [],
        }
    )
    return old.get_model("reports.ReportVersion").objects.create(
        accession=accession,
        number=1,
        code=code,
        kind="final",
        released_at=now,
        released_by_id=releaser.pk,
        content=content,
        content_sha256=sha(content),
        release=metadata,
        pdf=pdf,
        pdf_sha256=sha(pdf),
        pdf_size=len(pdf),
        orders_count=0,
    )


@pytest.mark.django_db(transaction=True)
def test_upgrade_preserves_the_previous_release_and_links_only_its_successor(
    cs, rex, serum, sup, releaser
):
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        MigrationExecutor(connection).migrate([NOTICES, RECEIPT])
        loader = MigrationExecutor(connection).loader
        assert {NOTICES, RECEIPT, ("jobs", "0002_report_notices")} <= set(loader.applied_migrations)
        old = loader.project_state(list(loader.applied_migrations)).apps
        with connection.cursor() as cursor:
            assert "reports_amendment" not in connection.introspection.table_names(cursor)
            for table, column in (
                ("accessions_subject", "amended_name"),
                ("reports_reportversion", "amendment_id"),
            ):
                fields = connection.introspection.get_table_description(cursor, table)
                assert column not in {field.name for field in fields}
        original = previous_release(old, cs, rex, serum, releaser)
        historical = tuple(
            old.get_model(label)
            for label in (
                "accessions.Accession",
                "accessions.Subject",
                "accessions.Specimen",
                "reports.ReportVersion",
                "reports.ReportedOrder",
                "core.AuditEvent",
            )
        )
        before = rows(*historical)
        MigrationExecutor(connection).migrate(latest)
        assert rows(*historical) == before
        assert not Amendment.objects.exists() and not AmendmentTarget.objects.exists()
        assert Subject.objects.get().amended_name is None
        assert ReportVersion.objects.get().amendment_id is None

        accession = Accession.objects.get(pk=original.accession_id)
        instruction = amend(sup, accession, details={"client_reference": "CASE-26"})
        new = release(releaser, accession).version
        assert new.number == 2 and new.amendment_id == instruction.pk
        assert instruction.base_id == original.pk
        accession.refresh_from_db()
        assert accession.status == Status.AMENDED
        with pytest.raises(IntegrityError, match="manage.py migrate"):
            MigrationExecutor(connection).migrate([NOTICES])
        old_release = historical[3].objects.values().get(pk=original.pk)
        assert old_release == before["reports.ReportVersion"][0]
    finally:
        MigrationExecutor(connection).migrate(latest)
