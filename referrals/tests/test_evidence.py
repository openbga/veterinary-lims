"""Check the source at its boundaries with correction, release and the client portal."""

from copy import copy
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse

from accessions.add_ons import check_receipt_correction
from accessions.days import day_start, laboratory_today
from attachments.models import Attachment
from attachments.selectors import files_of
from referrals.models import Referral, ResultSource, ReviewSource
from referrals.services import save_laboratory
from reports.tests.conftest import finish, release
from reports.tests.test_amendments import amend
from reports.tests.test_portal import portal_account
from results.tests.conftest import FULL_PANEL, complete, enter, review

from .conftest import DATA, NAME, NUMBER, TRACKING, assign, receive_file, ship
from .test_pages import dashboard
from .test_referrals import VALUE, edit, withdraw

pytestmark = pytest.mark.django_db


def test_staff_source_never_reaches_portal_even_with_report_access(
    client, make_user, clinic, site, accession, tech, second, reviewer, received
):
    finish(second, tech, reviewer, values=VALUE)
    version = release(reviewer, accession).version
    document = files_of(received).get()
    client.force_login(tech)
    html = client.get(reverse("reports:version", args=[version.pk])).content.decode()
    assert f"Performed by {NAME}" in html
    pdf_url = reverse("portal_reports:pdf", args=[version.pk])
    for marker in (document.original_name, NUMBER, TRACKING, DATA.decode()):
        assert marker not in html
    for name, options, allowed in (
        ("whole", {"whole": True}, True),
        ("site-only", {"sites": [site]}, accession.submitter_site_id == site.pk),
        ("ended", {"whole": True, "ended": True}, False),
    ):
        account = portal_account(make_user, name, clinic, **options)
        client.force_login(account)
        response = client.get(pdf_url)
        if allowed:
            assert response.content == bytes(version.pdf)
        else:
            assert response.status_code == 404
        assert client.get(reverse("attachments:download", args=[document.pk])).status_code == 404
        assert client.get(reverse("referrals:detail", args=[second.pk])).status_code == 403


def test_receipt_correction_may_not_postdate_shipment(accession, shipped):
    proposed = copy(accession)
    proposed.received_at = day_start(shipped.shipped_on + timedelta(days=1))
    with pytest.raises(ValidationError, match="shipping date"):
        check_receipt_correction(proposed, accession)


def test_the_overdue_clock_starts_after_the_earliest_due_date(
    cs, sup, outside, order, second, client
):
    slow = edit(sup, outside, deadline_days=3)
    quick = save_laboratory(actor=sup, code="FAST", name="Example Bay Laboratory", deadline_days=0)
    assign(cs, order, slow)
    later = ship(cs, order)
    assign(cs, second, quick)
    earlier = ship(cs, second)
    client.force_login(cs)
    with patch(
        "referrals.selectors.laboratory_today", return_value=laboratory_today() + timedelta(days=4)
    ):
        assert dashboard(client, "overdue") == [earlier, later]


def test_evidence_changes_require_all_lines_in_an_amendment(
    cs, sup, tech, reviewer, order, value, accession, outside
):
    assign(cs, order, outside)
    ship(cs, order)
    first = receive_file(cs, order)
    finish(order, tech, reviewer, values=dict(FULL_PANEL, HW=value("NEG").pk))
    release(reviewer, accession)
    selected = order.results.get(component__code="ALB")
    amend(sup, accession, selected)
    with pytest.raises(ValidationError, match="every result"):
        receive_file(cs, order, b"New report", reason="Updated")
    with pytest.raises(ValidationError, match="every result"):
        withdraw(sup, order, first)
    enter(tech, order, {"ALB": "32.6"}, reason="Corrected transcription")
    complete(tech, order)
    review(reviewer, order)
    assert set(ReviewSource.objects.values_list("source_id", flat=True)) == {first.pk}
    assert set(ResultSource.objects.values_list("source_id", flat=True)) == {first.pk}


def test_limits_and_receipt_file_constraint(cs, second, shipped, settings):
    settings.ATTACHMENT_MAX_FILE_BYTES = 3
    with pytest.raises(ValidationError):
        receive_file(cs, second)
    assert not Attachment.objects.exists()
    # A receipt and its one matching file must commit together, including direct writes.
    with pytest.raises(IntegrityError, match="Record the report"), transaction.atomic():
        row = copy(shipped)
        row.pk = None
        row.number += 1
        row.received_on = row.shipped_on
        row.outside_accession = NUMBER
        row.confirmed = True
        row.save(force_insert=True)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS referrals_receipt_file IMMEDIATE")
    assert Referral.objects.first() == shipped
