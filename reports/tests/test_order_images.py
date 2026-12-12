"""The issued copy contains only the approved renderings, never the uploaded originals."""

import base64
import hashlib
import io
import json

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.urls import reverse
from PIL import Image

from attachments.inspection import inspect_bytes
from core import signoffs
from core.models import SignOff
from reports import pdf, report_data
from reports.content import canonical, read_accession
from reports.models import ReportVersion
from reports.tests.conftest import claim_now, pdf_text, release
from reports.tests.test_amendments import amend, line
from reports.tests.test_database import insert, next_row, row_of
from reports.tests.test_portal import portal_account
from reports.tests.test_report_data_downloads import route
from results.models import Review
from results.order_images import manifest
from results.selectors import entry_progress
from results.tests.conftest import complete, review
from results.tests.test_narrative import (
    approval,
    approve,
    page,
    pathology,  # noqa: F401
    waiting,  # noqa: F401
)
from results.tests.test_order_images import CAPTION, REASON, add_image, edit, withdraw
from results.tests.test_order_images_rendering import PRIVATE, inspected

STAFF = "Private caption"
NEW = "Revised diagram wording"


def copies(client, reader, version, scope="portal"):
    client.force_login(reader)
    values = {}
    for extension in ("pdf", "json", "csv"):
        response = client.get(route(scope, extension, version.pk))
        assert response.status_code == 200
        values[extension] = response.content
    return values


def test_signed_approved_images_reach_every_copy_and_only_the_right_audience(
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
):
    first = add_image(tech, waiting, reason=REASON)
    draft = approval(client, waiting, reviewer)
    shown = edit(sup, waiting, first, caption=NEW, selected=True)
    updated = approval(client, waiting, reviewer)
    # Even the new order number and claim cannot stand in for a new signed reading.
    stale = client.post(page(waiting), {**updated, "approval": draft["approval"]})
    assert stale.status_code == 200 and not Review.objects.exists() and not SignOff.objects.exists()
    hidden = add_image(tech, waiting, caption=STAFF, selected=False, reason=REASON)
    internal = add_image(
        tech,
        waiting,
        upload=inspect_bytes("memo.txt", b"Private note"),
        caption="",
        selected=False,
        reason=REASON,
    )
    signed = approve(client, waiting, reviewer)
    assert signoffs.intact(signed.sign_off)
    facts = signoffs.signed(signed.sign_off)["record"]
    assert facts["images"] == signed.image_manifest == manifest(waiting.pk)
    assert [item["revision"] for item in facts["images"]] == [shown.pk]
    assert facts["images"][0]["source_sha256"] == inspected().sha256
    reading = read_accession(accession.pk)
    images = reading.content["specimens"][0]["tests"][0]["images"]
    assert [image["caption"] for image in images] == [NEW]
    assert base64.b64decode(images[0]["jpeg"]) == bytes(shown.file.rendition)
    assert PRIVATE.encode() not in bytes(shown.file.rendition)
    version = release(reviewer, accession).version
    content = json.loads(version.content)
    assert content == reading.content
    assert pdf.render(content, json.loads(version.release)) == bytes(version.pdf)
    assert bytes(version.pdf).count(b"/Subtype /Image") == 1
    assert NEW in " ".join(pdf_text(version.pdf))
    html = client.get(reverse("reports:version", args=[version.pk])).content
    assert images[0]["jpeg"].encode() in html and NEW.encode() in html
    reader = portal_account(make_user, "allowed", clinic, whole=True)
    staff = copies(client, tech, version, "staff")
    assert copies(client, reader, version) == staff
    assert staff["pdf"] == bytes(version.pdf)
    projected = json.loads(staff["json"])
    assert projected["schema"] == "vl.report-data/5"
    assert projected["specimens"][0]["tests"][0]["images"] == [{"caption": NEW}]
    assert NEW.encode() not in staff["csv"] and b"jpeg" not in staff["json"]
    for secret in (
        CAPTION,
        STAFF,
        PRIVATE,
        "Private note",
        "memo.txt",
        inspected().name,
        inspected().sha256,
    ):
        assert all(
            secret.encode() not in body
            for body in [version.content.encode(), html, *staff.values()]
        )
    for row in (first, hidden, internal):
        assert client.get(reverse("attachments:download", args=[row.file_id])).status_code == 404
    for user in (
        portal_account(make_user, "site-only", clinic, sites=[site]),
        portal_account(make_user, "unrelated", other, whole=True),
        portal_account(make_user, "expired", clinic, whole=True, ended=True),
    ):
        client.force_login(user)
        for extension in staff:
            assert client.get(route("portal", extension, version.pk)).status_code == 404


def test_pdf_keeps_distinct_shapes_even_with_identical_pixel_bytes(
    order, tech, reviewer, complete_order_of, accession
):
    # Reinterpret one stream as a portrait with two bands and a landscape with four.
    pixels = (bytes(48) + b"\xff" * 48) * 64
    originals = []
    for width, height in ((32, 64), (64, 32)):
        source = io.BytesIO()
        Image.frombytes("RGB", (width, height), pixels).save(source, "PNG")
        entry = add_image(
            tech,
            order,
            caption=f"Stripes {width} by {height}",
            upload=inspect_bytes("stripes.png", source.getvalue()),
        )
        originals.append(bytes(entry.file.rendition))
    assert originals[0] != originals[1]
    assert all(Image.open(io.BytesIO(jpeg)).tobytes() == pixels for jpeg in originals)
    complete_order_of(order)
    review(reviewer, order)
    version = release(reviewer, accession).version
    document = bytes(version.pdf)
    assert document.count(b"/Subtype /Image") == 2
    assert b"/Width 32" in document and b"/Width 64" in document
    assert pdf.render(json.loads(version.content), json.loads(version.release)) == document


def test_ordered_images_on_pending_order_do_not_reach_preliminary(
    accession, reviewed_order, second, tech, reviewer
):
    add_image(tech, second)
    version = release(reviewer, accession).version
    assert CAPTION not in version.content and CAPTION not in " ".join(pdf_text(version.pdf))
    assert b"/Subtype /Image" not in bytes(version.pdf)
    assert (
        report_data.project(json.loads(version.content), json.loads(version.release))["schema"]
        == report_data.SCHEMA
    )


@pytest.mark.django_db(transaction=True)
def test_image_only_correction_and_withdrawal_preserve_every_previous_byte(
    order, tech, sup, reviewer, complete_order_of, accession, client, clinic, make_user
):
    first = add_image(tech, order)
    complete_order_of(order)
    review(reviewer, order)
    version = release(reviewer, accession).version
    original = row_of(version)
    reader = portal_account(make_user, "reader", clinic, whole=True)
    issued = copies(client, reader, version)
    with pytest.raises(ValidationError):
        withdraw(sup, order, first)
    amend(sup, accession, line(order), reason="Correct the image caption")
    # A private addition, or a change then undo, cannot justify a new report.
    add_image(tech, order, selected=False, caption=STAFF, reason=REASON)
    edit1 = edit(sup, order, first, selected=True, caption=NEW)
    undo = edit(sup, order, edit1, selected=True, caption=CAPTION)
    assert not entry_progress(type(order).objects.filter(pk=order.pk)).get().is_ready
    with pytest.raises(ValidationError, match="selected result"):
        complete(tech, order)
    changed = edit(sup, order, undo, selected=True, caption=NEW)
    assert entry_progress(type(order).objects.filter(pk=order.pk)).get().is_ready
    complete(tech, order)
    old_preview = claim_now(accession)
    review(reviewer, order)
    with pytest.raises(ValidationError):
        release(reviewer, accession, shown=old_preview)
    revised = release(reviewer, accession).version
    data = json.loads(copies(client, reader, revised)["json"])
    assert data["schema"] == report_data.IMAGE_SCHEMA
    assert data["report"]["amendment"]["changes"] == [
        f"{order.specimen.display_code} — {order.test_code} / Images"
    ]
    assert NEW in " ".join(pdf_text(revised.pdf))
    amend(sup, accession, line(order), reason="Remove the diagram")
    withdraw(sup, order, changed)
    complete(tech, order)
    review(reviewer, order)
    removed = release(reviewer, accession).version
    assert b"/Subtype /Image" not in bytes(removed.pdf)
    assert (
        json.loads(copies(client, reader, removed)["json"])["schema"]
        == report_data.AMENDMENT_SCHEMA
    )
    assert copies(client, reader, version) == issued
    assert row_of(version) == original and NEW in " ".join(pdf_text(revised.pdf))


def test_database_binds_review_and_report_to_the_original_image_set(
    order, tech, reviewer, complete_order_of, accession
):
    add_image(tech, order)
    done = complete_order_of(order)
    with pytest.raises(DatabaseError, match="exact selected images"), transaction.atomic():
        Review.objects.create(
            order=done,
            number=1,
            decision="accepted",
            order_revision=done.revision,
            reviewed_by=reviewer,
        )
    review(reviewer, order)
    version = release(reviewer, accession).version
    malformed = json.loads(version.content)
    malformed["specimens"][0]["tests"][0]["images"][0]["caption"] = STAFF
    content = canonical(malformed)
    with pytest.raises(DatabaseError, match="reviewed order images"), transaction.atomic():
        insert(
            next_row(
                version,
                content=content,
                content_sha256=hashlib.sha256(content.encode()).hexdigest(),
            )
        )


def test_image_report_size_refusal_is_atomic(
    order, tech, reviewer, complete_order_of, accession, monkeypatch
):
    add_image(tech, order)
    complete_order_of(order)
    review(reviewer, order)
    monkeypatch.setattr(pdf, "MAX_PDF_BYTES", 1000)
    with pytest.raises(ValidationError, match="larger"):
        release(reviewer, accession)
    assert not ReportVersion.objects.exists()


def test_only_printed_caption_is_projected_even_from_an_enriched_internal_copy():
    incoming = {
        "code": "FIG",
        "name": "Example",
        "state": "reviewed",
        "lines": [],
        "images": [
            {"caption": CAPTION, "source_sha256": PRIVATE, "file": PRIVATE, "jpeg": PRIVATE}
        ],
    }
    projected = report_data._test(incoming)
    assert projected["images"] == [{"caption": CAPTION}] and PRIVATE not in str(projected)
    for state in ("pending", "cancelled"):
        assert "images" not in report_data._test({**incoming, "state": state})


@pytest.mark.django_db(transaction=True)
def test_orphan_withdrawal_without_a_matching_order_revision_is_refused(order, tech, sup):
    first = add_image(tech, order)
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE attachments_attachment SET withdrawn_at = now(), "
            "withdrawn_by_id = %s, withdrawal_reason = %s WHERE id = %s",
            [sup.pk, REASON, first.file_id],
        )
    assert manifest(order.pk)
