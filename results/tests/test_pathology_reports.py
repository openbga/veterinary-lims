"""Only printable wording and the name frozen at sign-out reach release and downloads."""

import json
from dataclasses import replace

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.urls import reverse

from core.models import SignOff
from jobs.models import Notice
from reports.tests.conftest import laboratory, pdf_text, release  # noqa: F401
from reports.tests.test_amendments import amend
from reports.tests.test_database import row_of
from reports.tests.test_notices import local_mail  # noqa: F401
from reports.tests.test_portal import portal_account
from reports.tests.test_report_data_downloads import csv_rows, route
from results.narrative import PrintMode
from results.tests.conftest import complete, enter, review
from results.tests.test_narrative import (
    DRAFT,
    PRIVATE,
    REASON,
    approval,
    approve,
    page,
    pathology,  # noqa: F401
    waiting,  # noqa: F401
)

pytestmark = pytest.mark.django_db


def _copies(client, version, tech, reader):
    text = [version.content, "\n".join(pdf_text(version.pdf))]
    for actor, scope in ((tech, "staff"), (reader, "portal")):
        client.force_login(actor)
        data = client.get(route(scope, "json", version.pk))
        csv = client.get(route(scope, "csv", version.pk))
        pdf = client.get(route(scope, "pdf", version.pk))
        assert data.status_code == csv.status_code == pdf.status_code == 200
        assert bytes(version.pdf) == pdf.content
        text.extend([data.content.decode(), csv.content.decode()])
        rows = csv_rows(csv.content)
        assert rows[0]["reviewed_by"] == "Rory Example"
        assert "Maple\nRiver" in rows[0]["result"]
    client.force_login(tech)
    html = client.get(reverse("reports:version", args=[version.pk]))
    assert html.status_code == 200
    assert "vr-narrative-sections" not in html.content.decode()  # the staff layout stays off it
    text.append(html.content.decode())
    for copy in text:
        assert all(word in copy for word in ("Rory Example", "Maple", "River"))
    return "\n".join(text)


@pytest.mark.usefixtures("local_mail")
def test_diagnosis_only_then_full_amendment_keeps_original_private_and_rechecks_signer(
    waiting,  # noqa: F811
    client,
    tech,
    sup,
    reviewer,
    make_user,
    accession,
    clinic,
    other,
    site,
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    reader = portal_account(make_user, "reader", clinic, whole=True)
    reviewer.first_name, reviewer.last_name = "Rory", "Example"
    reviewer.save(update_fields=["first_name", "last_name"])
    original_post = approval(client, waiting, reviewer)
    assert client.post(page(waiting), original_post).status_code == 302
    first = waiting.reviews.get()
    reviewer.first_name = "Renamed"
    reviewer.save(update_fields=["first_name"])
    client.force_login(reviewer)
    preview = client.get(reverse("reports:release", args=[accession.pk])).content.decode()
    assert all(marker not in preview for marker in PRIVATE)
    with django_capture_on_commit_callbacks(execute=True):
        original = release(reviewer, accession).version
    frozen = row_of(original)
    first_copies = _copies(client, original, tech, reader)
    assert all(marker not in first_copies for marker in PRIVATE)
    for stranger in (
        portal_account(make_user, "elsewhere", other, whole=True),
        portal_account(make_user, "one-site", clinic, sites=[site]),
    ):
        client.force_login(stranger)
        for kind in ("pdf", "json", "csv"):
            assert client.get(route("portal", kind, original.pk)).status_code == 404
        assert client.get(page(waiting)).status_code == 403

    narrative = waiting.results.get(kind="narrative")
    amend(sup, accession, narrative)
    enter(tech, waiting, {"NAR": replace(DRAFT, print_mode=PrintMode.FULL)}, reason=REASON)
    complete(tech, waiting)
    reviewer.first_name = "Rory"
    reviewer.save(update_fields=["first_name"])
    client.force_login(reviewer)
    assert client.post(page(waiting), original_post).status_code == 200
    assert SignOff.objects.count() == 1
    latest = approve(client, waiting, reviewer)
    assert latest.sign_off_id != first.sign_off_id
    with django_capture_on_commit_callbacks(execute=True):
        updated = release(reviewer, accession).version
    assert json.loads(updated.content)["amendment"]["changes"]
    assert row_of(original) == frozen
    old_copies = _copies(client, original, tech, reader)
    assert all(marker not in old_copies for marker in PRIVATE)
    new_copies = _copies(client, updated, tech, reader)
    assert all(marker in new_copies for marker in PRIVATE)
    assert len(mailoutbox) == 2 and all(not notice.data for notice in Notice.objects.all())
    for notice in mailoutbox:
        assert not notice.attachments
        assert all(word not in notice.body for word in (*PRIVATE, "Maple", "Rory Example"))


def test_private_correction_on_a_mixed_order_requires_new_independent_approval(
    waiting,  # noqa: F811
    client,
    tech,
    sup,
    reviewer,
    make_user,
    make_result_user,
    authorize_review,
    accession,
    clinic,
):
    reviewer.first_name, reviewer.last_name = "Rory", "Example"
    reviewer.save(update_fields=["first_name", "last_name"])
    reader = portal_account(make_user, "reader", clinic, whole=True)
    # Granted entry and review, so that only authorship refuses this person's review.
    author = authorize_review(make_result_user("correction", "pathologist"))
    first = approve(client, waiting, reviewer)
    original = release(reviewer, accession).version
    frozen = row_of(original)
    narrative = waiting.results.get(kind="narrative")
    amend(sup, accession, narrative)
    corrected = replace(DRAFT, gross="RevisedPrivateMarker")
    enter(author, waiting, {"NAR": corrected}, reason=REASON)
    complete(author, waiting)
    client.force_login(author)
    assert client.get(page(waiting)).status_code == 302
    with pytest.raises(ValidationError, match="entered or changed"):
        review(author, waiting)
    review(reviewer, waiting, "returned", "Check the supplied wording.")
    complete(tech, waiting)
    with pytest.raises(ValidationError, match="entered or changed"):
        review(author, waiting)
    assert SignOff.objects.count() == 1
    signed = approve(client, waiting, reviewer)
    assert signed.number == 3 and signed.sign_off_id != first.sign_off_id
    updated = release(reviewer, accession).version
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert row_of(original) == frozen
    before = json.loads(original.content)["specimens"][0]["tests"][0]["lines"]
    after = json.loads(updated.content)["specimens"][0]["tests"][0]["lines"]
    assert len(before) == 2 and before == after
    assert json.loads(updated.content)["amendment"]["changes"] == [
        f"{waiting.specimen.display_code} — NARRATIVE / NAR"
    ]
    for version in (original, updated):
        copies = _copies(client, version, tech, reader)
        assert all(marker not in copies for marker in (*PRIVATE, corrected.gross))
