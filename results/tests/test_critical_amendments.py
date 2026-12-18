"""Critical flags and conversations remain private to staff across report amendments."""

import json
from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from authorizations.tests.helpers import authorize
from catalog.intervals import NO_UNIT, create_interval
from jobs.models import Notice
from reports.tests.conftest import finish, laboratory, pdf_text, release, releaser  # noqa: F401
from reports.tests.test_amendments import REASON, amend, line
from reports.tests.test_database import row_of
from reports.tests.test_notices import local_mail  # noqa: F401
from reports.tests.test_portal import portal_account
from reports.tests.test_report_data_downloads import route
from results.call_selectors import uncalled_results
from results.calls import record_call
from results.review_selectors import returned_orders, review_queue
from results.tests.conftest import complete, enter, review
from results.tests.test_calculations import by_code, calculated  # noqa: F401
from results.tests.test_critical_results import call_data
from results.tests.test_intervals import interval  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.mark.usefixtures("local_mail")
def test_returned_correction_reopens_the_call_but_releases_only_report_details(
    client,
    accession,
    order,
    tech,
    sup,
    releaser,  # noqa: F811
    interval,  # noqa: F811
    complete_order_of,
    make_user,
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    reader = portal_account(make_user, "portal-reader", accession.submitter, whole=True)
    interval("ALB", low="1.0", critical_high="31.000")
    complete_order_of(order)
    old = line(order)
    assert old.critical_flag == "high" and not old.flag
    data = call_data(tech, old.revisions.get())
    first = record_call(**data)
    review(releaser, order)
    with django_capture_on_commit_callbacks(execute=True):
        original = release(releaser, accession).version
    original_copy = row_of(original)
    amend(sup, accession, old)
    assert not uncalled_results(tech).exists() and not returned_orders().exists()
    enter(tech, order, {"ALB": "32.0"}, reason=REASON)
    assert uncalled_results(tech).get().revision == 2
    # The old selection can log a call made before the correction, never one made after it.
    with pytest.raises(ValidationError, match="corrected before the call time"):
        record_call(**(data | {"called_at": timezone.now()}))
    complete(tech, order)
    assert review_queue(releaser, mine=True).get().flagged == 1
    review(releaser, order, decision="returned", reason="Check the correction.")
    assert returned_orders(entrant=tech).get().flagged == 1
    enter(tech, order, {"ALB": "32.5"}, reason="Checked the worksheet again.")
    correction = record_call(
        **(data | {"replaces_id": first.pk, "reason": "Private call note.", "read_back": True})
    )
    assert (
        correction.lines.get().revision == first.lines.get().revision == old.revisions.get(number=1)
    )
    assert uncalled_results(tech).get().revision == 3
    client.force_login(tech)
    page = client.get(reverse("results:call-log", args=[accession.pk]))
    assert page.status_code == 200
    for text in ("revision 1", "revision 3", data["recipient"], correction.reason, "Critical high"):
        assert text in page.content.decode()
    complete(tech, order)
    review(releaser, order)
    with django_capture_on_commit_callbacks(execute=True):
        successor = release(releaser, accession).version
    assert uncalled_results(tech).get().revision == 3
    assert row_of(original) == original_copy
    assert json.loads(successor.content)["amendment"]["changes"] == [
        f"{order.specimen.display_code} — BIOPANEL / ALB"
    ]
    assert [m.subject for m in mailoutbox] == ["Report ready", "Report amended"]
    assert all(m.to == [reader.email] and not m.attachments for m in mailoutbox)
    assert list(Notice.objects.order_by("pk").values_list("object_id", "data")) == [
        (original.pk, {}),
        (successor.pk, {}),
    ]
    public = [m.body for m in mailoutbox]
    for version in (original, successor):
        public.extend([version.content, version.release, *pdf_text(version.pdf)])
        for scope, actor in (("staff", tech), ("portal", reader)):
            client.force_login(actor)
            for kind in ("json", "csv"):
                response = client.get(route(scope, kind, version.pk))
                assert response.status_code == 200
                public.append(response.content.decode())
    for secret in (data["recipient"], correction.reason, "Critical high", "critical_", "31.000"):
        assert secret not in "\n".join(public)


def test_rejudgement_moves_the_mark_without_moving_the_old_call(
    accession,
    order,
    tech,
    sup,
    releaser,  # noqa: F811
    interval,  # noqa: F811
    complete_order_of,
):
    interval("ALB", low="1.0", critical_high="31.0", sex="male")
    interval("RATIO", high="2", critical_high="2", sex="female")
    complete_order_of(order)
    alb, glu, ratio = [line(order, code) for code in ("ALB", "GLU", "RATIO")]
    before = alb.revisions.get()
    assert before.critical_flag == "high" and not ratio.critical_flag
    call = record_call(**call_data(tech, before))
    review(releaser, order)
    original = release(releaser, accession).version
    amendment = amend(
        sup, accession, alb, glu, ratio, animals={accession.subjects.get().pk: {"sex": "female"}}
    )
    assert amendment.targets.filter(rejudged=True).count() == 3
    latest = uncalled_results(tech).get()
    assert latest == ratio and latest.value_text == ratio.value_text and latest.revision == 2
    assert latest.critical_flag == latest.flag == "high"
    assert not alb.revisions.get(number=2).critical_flag
    assert call.lines.get().revision == before and call.lines.get().revision.critical_flag == "high"
    complete(tech, order)
    assert review_queue(releaser, mine=True).get().flagged == 1
    review(releaser, order)
    successor = release(releaser, accession).version
    assert successor.amendment.base == original
    assert "Critical high" not in successor.content
    record_call(**call_data(tech, latest.revisions.get(number=2)))
    assert not uncalled_results(tech).exists()


def test_amending_an_input_reopens_a_critical_calculation_even_at_a_rounded_tie(
    accession,
    tech,
    sup,
    releaser,  # noqa: F811
    calculated,  # noqa: F811
    dog,
    serology,
):
    authorize(sup, tech, serology)  # the calculated test's section
    create_interval(
        actor=sup,
        component=calculated.test.components.get(code="R"),
        species=dog,
        low="0.1",
        critical_high="0.600",
        valid_from=date(2000, 1, 1),
        source="Synthetic ratio",
        unit_shown=NO_UNIT,
    )
    order = finish(calculated, tech, releaser, {"A": "5.00", "B": "8.00"})
    old = by_code(order)
    first = record_call(**call_data(tech, old["R"].revisions.get()))
    original = release(releaser, accession).version
    amend(sup, accession, old["A"])
    enter(tech, order, {"A": "4.96"}, reason=REASON)
    current = uncalled_results(tech).get()
    assert current == old["R"] and current.revision == 2 and current.critical_flag == "high"
    assert current.value_text == first.lines.get().revision.value_text == "0.62"
    assert [item["revision"] for item in current.calculation["inputs"]] == [2, 1]
    complete(tech, order)
    assert review_queue(releaser, mine=True).get().flagged == 1
    review(releaser, order)
    successor = release(releaser, accession).version
    assert successor.amendment.base == original
    assert json.loads(successor.content)["amendment"]["changes"] == [
        f"{order.specimen.display_code} — MATH / A"
    ]
    assert "critical_" not in successor.content and "0.600" not in successor.content
    assert uncalled_results(tech).get().revision == 2
