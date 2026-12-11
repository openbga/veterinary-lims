"""Independent review (2026-12-11): a released version never changes, and the sequences of
versions (the author's departure 1) are numbered, worded and kinded right.

Synthetic data only, on the reports tests' fixtures."""

import datetime
import json

import pytest
from django.db import IntegrityError, connection, transaction
from django.urls import reverse

from accessions.services import correct_accession
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import place
from animals.models import Animal
from catalog.models import Test
from clients.models import Client
from core.models import AccessRecord, Lab
from reports.models import ReportedOrder, ReportVersion
from reports.tests.conftest import finish, pdf_text, release


def stored(version_id):
    """Every column of a version as the database holds it, read raw."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM reports_reportversion WHERE id = %s", [version_id])
        names = [column.name for column in cursor.description]
        row = cursor.fetchone()
    found = dict(zip(names, row, strict=True))
    found["pdf"] = bytes(found["pdf"])
    return found


def main(response):
    """The page's main content (the top bar names the laboratory as it reads now, as page
    chrome)."""
    content = response.content.decode()
    return content[content.index("<main") : content.index("</main>")]


def reported(version_id):
    return list(
        ReportedOrder.objects.filter(version_id=version_id)
        .order_by("pk")
        .values_list("pk", "order_id", "state", "review_id")
    )


@pytest.fixture
def preliminary(accession, reviewed_order, second, releaser):
    """R1, preliminary: the panel reviewed, the titre pending."""
    return release(releaser, accession).version


# --- Against later changes of what the version copied ------------------------------------------


def test_the_version_reads_as_released_after_everything_it_copied_changes(
    client, accession, preliminary, releaser, tech, cs, specimen, rex, clinic, panel
):
    before = stored(preliminary.pk)
    orders_before = reported(preliminary.pk)
    client.force_login(tech)
    page_before = client.get(reverse("reports:version", kwargs={"pk": preliminary.pk}))
    assert b"Rex" in page_before.content

    # An animal corrected, a client renamed, a catalog test revised, the laboratory's profile
    # changed, the releaser's name changed, a specimen corrected, the accession corrected.
    Animal.objects.filter(pk=rex.pk).update(name="Renamed-Animal-QA")
    Client.objects.filter(pk=clinic.pk).update(name="Renamed-Client-QA")
    Test.objects.filter(pk=panel.pk).update(name="Renamed-Test-QA")
    Lab.objects.filter(pk=1).update(name="Renamed-Lab-QA", address_line1="1 Elsewhere Road")
    type(releaser).objects.filter(pk=releaser.pk).update(
        first_name="Renamed", last_name="Releaser-QA"
    )
    specimen.refresh_from_db()
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason="Synthetic correction for the review.",
        containers=specimen.containers + 1,
    )
    accession.refresh_from_db()
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic correction for the review.",
        client_reference="QA-REF-CHANGED",
    )

    assert stored(preliminary.pk) == before
    assert reported(preliminary.pk) == orders_before

    response = client.get(reverse("reports:version-pdf", kwargs={"pk": preliminary.pk}))
    assert response.content == before["pdf"]
    text = "\n".join(pdf_text(response.content))
    for renamed in ("Renamed-Animal-QA", "Renamed-Client-QA", "Renamed-Test-QA", "Renamed-Lab-QA"):
        assert renamed not in text
    assert "QA-REF-CHANGED" not in text

    page = main(client.get(reverse("reports:version", kwargs={"pk": preliminary.pk})))
    for renamed in (
        "Renamed-Animal-QA",
        "Renamed-Client-QA",
        "Renamed-Test-QA",
        "Renamed-Lab-QA",
        "Releaser-QA",
        "QA-REF-CHANGED",
    ):
        assert renamed not in page, renamed


def test_the_accession_page_names_who_released_a_version_as_released(
    client, accession, preliminary, releaser, tech
):
    """The Reports panel names the releaser from the account as it reads now, not from the
    version's release details: renaming the account rewrites what the panel says of a released
    version, while the version's own page keeps the released name."""
    type(releaser).objects.filter(pk=releaser.pk).update(
        first_name="Renamed", last_name="Releaser-QA"
    )
    client.force_login(tech)
    version_page = client.get(reverse("reports:version", kwargs={"pk": preliminary.pk}))
    assert "Releaser-QA" not in main(version_page)
    accession_page = client.get(reverse("accessions:detail", kwargs={"pk": accession.pk}))
    # Ruled (verification, question 2): the release moves the accession's status with its own audit
    # event, which the accession's history names by its actor as the account reads now (the
    # app's convention for every history entry); the Reports panel is where the page shows the
    # version, and it names the releaser as released.
    panel = main(accession_page)
    panel = panel[panel.index('id="reports-heading"') :]
    panel = panel[: panel.index("</section>")] if "</section>" in panel else panel
    assert "Releaser-QA" not in panel


def test_versions_released_in_the_same_minute_read_apart_on_the_accession_page(
    client, accession, reviewed_order, second, releaser, tech
):
    """Rule 14: where two instants would read the same, show seconds and the numeric offset. The
    Reports panel shows released times to the minute in the zone active now."""
    first = release(releaser, accession).version
    finish(second, tech, releaser)
    # Ruled (F4): to the second, as the ruling says; the second release is pinned 5 s later so
    # the assertion does not depend on how fast this machine runs (push.md, timing).
    from unittest import mock

    from django.utils import timezone

    later = timezone.now() + datetime.timedelta(seconds=5)
    with mock.patch("reports.services.timezone.now", return_value=later):
        final = release(releaser, accession).version
    client.force_login(tech)
    page = client.get(reverse("accessions:detail", kwargs={"pk": accession.pk}))
    content = page.content.decode()
    first_row = content[content.index(f">{first.code}<") :]
    final_row = content[content.index(f">{final.code}<") :]

    def released_cell(row):
        """The released time as the panel's reader sees it (the element's text)."""
        start = row.index("<time")
        start = row.index(">", start) + 1
        return row[start : row.index("</time>", start)]

    assert released_cell(first_row) != released_cell(final_row)


# --- Against raw SQL ------------------------------------------------------------------------------

VERSION_COLUMNS = {
    "accession_id": "accession_id",
    "number": "number + 0",
    "code": "code || ''",
    "kind": "kind",
    "released_at": "released_at",
    "released_by_id": "released_by_id",
    "content": "content || ' '",
    "content_sha256": "content_sha256",
    "release": "release",
    "pdf": "pdf || '\\x00'::bytea",
    "pdf_sha256": "pdf_sha256",
    "pdf_size": "pdf_size",
    "orders_count": "orders_count",
}


def refused(sql, params):
    with pytest.raises(IntegrityError), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql, params)
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_no_column_of_a_version_or_reported_order_changes_even_to_itself(preliminary):
    before = stored(preliminary.pk)
    for column, value in VERSION_COLUMNS.items():
        refused(
            f"UPDATE reports_reportversion SET {column} = {value} WHERE id = %s", [preliminary.pk]
        )
    for column in ("version_id", "order_id", "state", "review_id"):
        refused(
            f"UPDATE reports_reportedorder SET {column} = {column} WHERE version_id = %s",
            [preliminary.pk],
        )
    assert stored(preliminary.pk) == before


def test_no_order_is_added_to_a_committed_version(
    preliminary, accession, specimen, tech, make_test, clinpath, dog
):
    """After R1 committed, one more ReportedOrder for it (even of an order placed since) is
    refused."""
    extra = make_test("QAX", "Extra test", clinpath, [dog], [specimen.specimen_type])
    added = place(tech, specimen, extra)[0]
    refused(
        "INSERT INTO reports_reportedorder (version_id, order_id, state) "
        "VALUES (%s, %s, 'pending')",
        [preliminary.pk, added.pk],
    )
    assert ReportedOrder.objects.filter(version=preliminary).count() == 2


def test_what_a_version_references_is_not_deleted_under_it(preliminary, reviewed_order, releaser):
    for sql, params in (
        ("DELETE FROM accessions_accession WHERE id = %s", [preliminary.accession_id]),
        ("DELETE FROM accounts_user WHERE id = %s", [releaser.pk]),
        ("DELETE FROM results_review WHERE order_id = %s", [reviewed_order.pk]),
        ("DELETE FROM accessions_orderedtest WHERE id = %s", [reviewed_order.pk]),
    ):
        refused(sql, params)
    assert ReportVersion.objects.filter(pk=preliminary.pk).exists()


def test_the_admin_offers_no_way_to_change_a_version(client, preliminary, make_user):
    admin = make_user("qa-superuser", "admin", is_staff=True, is_superuser=True)
    client.force_login(admin)
    for name in ("reportversion", "reportedorder", "download"):
        response = client.get(f"/admin/reports/{name}/{preliminary.pk}/change/")
        assert response.status_code in (302, 404), name
        response = client.post(f"/admin/reports/{name}/{preliminary.pk}/delete/", {"post": "yes"})
        assert response.status_code in (302, 404), name
    assert ReportVersion.objects.filter(pk=preliminary.pk).exists()
    assert not AccessRecord.objects.filter(kind="file").exists()  # Ruled (staff downloads)


# --- Sequences of versions (departure 1) -------------------------------------------------------


def release_text(version):
    version = ReportVersion.objects.get(pk=version.pk)
    return json.loads(version.release), "\n".join(pdf_text(bytes(version.pdf)))


def test_preliminary_preliminary_final(
    accession, reviewed_order, second, releaser, tech, specimen, titre, make_test, clinpath, dog
):
    third = place(
        tech, specimen, make_test("QA3", "Third test", clinpath, [dog], [specimen.specimen_type])
    )[0]
    r1 = release(releaser, accession).version
    finish(second, tech, releaser)
    r2 = release(releaser, accession).version
    finish(third, tech, releaser)
    r3 = release(releaser, accession).version
    assert [(v.number, v.kind) for v in (r1, r2, r3)] == [
        (1, "preliminary"),
        (2, "preliminary"),
        (3, "final"),
    ]
    details, text = release_text(r3)
    assert details["replaces"] == [r1.code, r2.code]
    assert f"This final report replaces the preliminary versions {r1.code}, {r2.code}." in text
    details, text = release_text(r2)
    assert f"This version replaces the preliminary version {r1.code}." in text
    assert "Third test (QA3)" in text and "Pending: not reviewed yet" in text


def test_final_then_a_test_added_pending_then_reviewed(
    accession, reviewed_order, releaser, tech, specimen, titre
):
    r1 = release(releaser, accession).version
    assert r1.kind == "final"
    added = place(tech, specimen, titre)[0]
    # Ruled (Q3): after a final version nothing is released until an added order is reviewed.
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        release(releaser, accession)
    assert ReportVersion.objects.filter(accession=accession).count() == 1
    finish(added, tech, releaser)
    r2 = release(releaser, accession).version
    assert (r2.number, r2.kind) == (2, "final")
    details, text = release_text(r2)
    assert details["replaced_kinds"] == ["final"]
    assert f"This final report replaces the final version {r1.code}." in text
    assert "Antibody titre (TITRE)" in text


@pytest.mark.parametrize("change", ["client_reference", "client_renamed", "laboratory_address"])
def test_a_final_version_is_not_followed_by_another_when_no_test_was_ordered_since(
    accession, reviewed_order, releaser, cs, clinic, change
):
    """Departure 1 lets a version follow a final one when a test was ordered since (the
    service's docstring and the roadmap's 'a test ordered after the final version reported by a
    next version'). A changed detail with no test ordered since is a change to an issued final
    report: an amendment, which the roadmap leaves to Amended reports (headed 'Amendment to
    report' with a reason; ISO/IEC 17025:2017 §7.8.8.2). The service releases it as a plain
    second final version instead."""
    from django.core.exceptions import ValidationError

    r1 = release(releaser, accession).version
    assert r1.kind == "final"
    if change == "client_reference":
        accession.refresh_from_db()
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Synthetic correction for the review.",
            client_reference="QA-REF-2",
        )
    elif change == "client_renamed":
        Client.objects.filter(pk=clinic.pk).update(name="Example Clinic Renamed")
    else:
        Lab.objects.filter(pk=1).update(address_line1="300 Example Way")
    with pytest.raises(ValidationError):
        release(releaser, accession)
    assert ReportVersion.objects.filter(accession=accession).count() == 1


# Ruled (Q2): held by the database when a version is written; the xfail mark is dropped.
def test_the_release_details_name_the_account_that_released(preliminary, cs):
    """Question Q2: the release details' `released_by` (the name the PDF prints as who released
    it) is a copied value of `released_by_id`; raw SQL may write a version naming someone other
    than the account recorded."""
    from reports.content import canonical
    from reports.tests.test_database import insert, next_row

    row = next_row(preliminary, released_by_id=cs.pk)
    details = json.loads(row["release"])
    details["released_by"] = "Somebody Else Entirely"
    row["release"] = canonical(details)
    reported_rows = list(
        ReportedOrder.objects.filter(version=preliminary).values_list(
            "order_id", "state", "review_id"
        )
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        version_id = insert(row)
        with connection.cursor() as cursor:
            for order_id, state, review in reported_rows:
                cursor.execute(
                    "INSERT INTO reports_reportedorder (version_id, order_id, state, review_id) "
                    "VALUES (%s, %s, %s, %s)",
                    [version_id, order_id, state, review],
                )
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
