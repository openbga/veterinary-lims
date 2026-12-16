"""One staff queue and exact result selections, including pages open when a value changes."""

from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_zone
from accessions.tests.specimens.test_verify_recovery import RecordForm
from core import request_limits
from results import call_forms, calls
from results.models import ResultCall
from results.tests.conftest import enter, review
from results.tests.test_critical_results import call_data, marked  # noqa: F401
from results.tests.test_intervals import interval  # noqa: F401

pytestmark = pytest.mark.django_db

QUEUE = "results:critical-results"
KEY = "results.critical_without_call"


def url(name, order, *ids):
    return reverse("results:" + name, args=[order.accession_id, *ids])


def form_data(client, address, revision):
    form = client.get(address).context["form"]
    token = next(key for key, row in form.offered.items() if row == revision)
    return {
        "revisions": [token],
        "recipient": "Example Rivers",
        "method": "phone",
        "read_back": "no",
        "called_at": timezone.localtime(timezone.now(), laboratory_zone()).strftime(
            "%Y-%m-%dT%H:%M"
        ),
    }


def test_the_risk_card_counts_the_same_current_revisions_and_the_oldest_mark(
    client,
    make_user,
    order,
    tech,
    sup,
    interval,  # noqa: F811
):
    interval("ALB", low="2.0", critical_low="1.1")
    interval("RATIO", low="1", critical_high="10")
    enter(tech, order, {"ALB": "1.0"})
    first = order.results.get().revisions.get()
    enter(tech, order, {"RATIO": "11"})
    second = order.results.get(component__code="RATIO").revisions.get()
    pathologist = make_user("path", "pathologist")

    def check(actor, rows):
        client.force_login(actor)
        figures = client.get(reverse("dashboard")).context["figures"]
        figure = next(f for f in figures if f["key"] == KEY)
        assert figure["group"] == "risk" and not figure["failed"]
        assert figure["count"] == len(rows)
        assert figure["oldest_at"] == (rows[0].changed_at if rows else None)
        assert figure["url"] == reverse(QUEUE)
        listed = client.get(figure["url"]).context["page_obj"]
        assert listed.paginator.count == len(rows)
        assert [(r.pk, r.revision) for r in listed] == [(r.result_id, r.number) for r in rows]

    for actor in (tech, sup, pathologist):
        check(actor, [first, second])
    calls.record_call(**call_data(tech, first))
    check(sup, [second])
    calls.record_call(**call_data(sup, second))
    check(tech, [])
    enter(tech, order, {"ALB": "0.9"}, reason="Corrected the first entry.")
    check(sup, [first.result.revisions.get(number=2)])


def test_read_only_staff_can_find_the_line_but_cannot_record_or_correct(
    client,
    cs,
    tech,
    order,
    marked,  # noqa: F811
):
    client.force_login(cs)
    for text in (order.accession.number, order.specimen.code, order.test_code, "RATIO"):
        page = client.get(reverse(QUEUE), {"q": text})
        assert list(page.context["page_obj"]) == [marked.result]
        assert not page.context["can_enter"]
        assert url("record-call", order) not in page.content.decode()
    assert (
        b"No critical results match this search"
        in client.get(reverse(QUEUE), {"q": "an-unrelated-code"}).content
    )
    call = calls.record_call(**call_data(tech, marked))
    log = client.get(url("call-log", order))
    assert call.recipient in log.content.decode()
    assert not log.context["can_enter"]
    assert url("correct-call", order, call.pk) not in log.content.decode()
    assert url("record-call", order) not in log.content.decode()
    for address in (url("record-call", order), url("correct-call", order, call.pk)):
        assert client.get(address).status_code == 403
        assert client.post(address).status_code == 403
    assert ResultCall.objects.count() == 1


def test_client_accounts_and_unassigned_readers_are_denied_even_with_a_known_url(
    client,
    make_user,
    clinic,
    tech,
    order,
    marked,  # noqa: F811
):
    call = calls.record_call(**call_data(tech, marked))
    for reader in (make_user("none"), make_user("portal", "supervisor", client=clinic)):
        client.force_login(reader)
        for address in (
            reverse(QUEUE),
            url("call-log", order),
            url("record-call", order),
            url("correct-call", order, call.pk),
        ):
            assert client.get(address).status_code == 403
            assert client.post(address).status_code == 403


def test_the_signed_choice_is_bound_to_the_recorder_and_the_displayed_revision(
    client,
    tech,
    sup,
    order,
    marked,  # noqa: F811
):
    address = url("record-call", order)
    client.force_login(tech)
    data = form_data(client, address, marked)
    token = data["revisions"][0]
    client.force_login(sup)
    assert "revisions" in client.post(address, data).context["form"].errors
    client.force_login(tech)
    refused = client.post(address, data | {"revisions": [token + "1"]})
    assert "revisions" in refused.context["form"].errors
    # A value that was never critical is not offered once corrected.
    note = order.results.get(component__code="NOTE").revisions.get()
    data = form_data(client, address, note)
    enter(sup, order, {"NOTE": "Another synthetic note."}, reason="Check the note.")
    refused = client.post(address, data)
    assert "revisions" in refused.context["form"].errors
    assert refused.context["form"]["recipient"].value() == data["recipient"]
    assert not ResultCall.objects.exists()


def test_a_call_given_before_a_correction_can_name_the_earlier_critical_revision(
    client,
    tech,
    sup,
    order,
    marked,  # noqa: F811
):
    address = url("record-call", order)
    client.force_login(tech)
    data = form_data(client, address, marked)  # its call time comes before the correction
    enter(sup, order, {"RATIO": "13"}, reason="Check the number.")
    current = marked.result.revisions.get(number=2)
    corrected = timezone.localtime(current.changed_at, laboratory_zone())
    form = client.get(address).context["form"]
    labels = dict(form.fields["revisions"].choices)
    shown = {
        row.number: str(labels[key])
        for key, row in form.offered.items()
        if row.result_id == marked.result_id
    }
    assert shown[1].endswith(f" · revision 1 (corrected at {corrected:%Y-%m-%d %H:%M})")
    assert shown[2].endswith(" · revision 2")
    assert client.post(address, data).url == url("call-log", order)
    assert ResultCall.objects.get().lines.get().revision == marked
    waiting = client.get(reverse(QUEUE)).context["page_obj"]
    assert [(row.pk, row.revision) for row in waiting] == [(marked.result_id, 2)]


def test_correction_cannot_replace_someone_elses_call_or_a_superseded_one(
    client,
    tech,
    sup,
    make_user,
    order,
    marked,  # noqa: F811
):
    client.force_login(tech)
    address = url("record-call", order)
    data = form_data(client, address, marked)
    assert "read_back" in client.post(address, data | {"read_back": ""}).context["form"].errors
    assert client.post(address, data | {"caller": sup.pk}).url == url("call-log", order)
    call = ResultCall.objects.get()
    assert call.caller == tech and not call.read_back
    address = url("correct-call", order, call.pk)
    client.force_login(make_user("another", "pathologist"))
    assert client.get(address).status_code == client.post(address, data).status_code == 403
    client.force_login(sup)
    withdrawal = form_data(client, address, marked) | {"withdraw": "on", "revisions": []}
    assert "reason" in client.post(address, withdrawal).context["form"].errors
    withdrawal["reason"] = "Entered against this accession in error."
    for _ in range(2):
        assert client.post(address, withdrawal).url == url("call-log", order)
    assert ResultCall.objects.count() == 2
    assert call.replacement.withdrawn and call.replacement.recorded_by == sup
    assert call.replacement.caller == tech
    assert list(client.get(reverse(QUEUE)).context["page_obj"]) == [marked.result]
    assert b"Call withdrawn" in client.get(url("call-log", order)).content


@pytest.mark.parametrize(
    "limits,flags,count",
    [
        ({"low": "1"}, ("", ""), None),
        ({"high": "2"}, ("high", ""), 1),
        ({"low": "1", "critical_high": "2"}, ("", "high"), 1),
        ({"high": "2", "critical_high": "2"}, ("high", "high"), 1),
    ],
)
def test_flagged_counts_each_line_once_before_review_and_on_return(
    client,
    order,
    tech,
    reviewer,
    complete_order_of,
    interval,  # noqa: F811
    limits,
    flags,
    count,
):
    interval("RATIO", **limits)
    done = complete_order_of(order)
    line = done.results.get(component__code="RATIO")
    assert (line.flag, line.critical_flag) == flags
    client.force_login(reviewer)
    queue = client.get(reverse("results:review-queue"))
    (waiting,) = queue.context["page_obj"]
    assert waiting.flagged == count
    assert (b"1 flagged" in queue.content) is bool(count)
    review(reviewer, done, "returned", "Check the saved example.")
    client.force_login(tech)
    returned = client.get(reverse("results:returned"))
    (row,) = returned.context["page_obj"]
    assert row.flagged == count


def test_multiple_call_selections_use_the_eligible_forms_field_count_only(
    settings,
    monkeypatch,
    tech,
    order,
    marked,  # noqa: F811
):
    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = 5
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    request = SimpleNamespace(user=tech)
    address = url("record-call", order)
    encoded = "application/x-www-form-urlencoded"

    def submit(path, payload):
        return client.post(path, urlencode(payload, doseq=True), content_type=encoded)

    def drawn(path):
        page = client.get(path)
        data = RecordForm(page.content.decode()).values
        assert data["csrfmiddlewaretoken"] and data["_vr_kept"]
        # Check both boxes for a new call. Its correction must already have both checked.
        if "reason" not in data:
            data["revisions"] = list(page.context["form"].offered)
        assert len(data["revisions"]) == 2
        return data

    data = drawn(address)
    data.update(recipient="Example Rivers", method="phone", read_back="no")
    assert len(urlencode(data, doseq=True).split("&")) == 8
    assert call_forms.posted_fields(request, order.accession_id) == 8
    with monkeypatch.context() as limited:
        limited.setattr(request_limits, "FIELDS_CAP", 7)
        assert submit(address, data).status_code == 400
    assert submit(address, data | {"extra": ""}).status_code == 400
    assert client.post(address, data).status_code == 400  # multipart keeps the default
    assert submit(url("call-log", order), data).status_code == 400
    assert submit(address, data).url == url("call-log", order)
    first = ResultCall.objects.get()
    assert first.lines.count() == 2

    address = url("correct-call", order, first.pk)
    data = drawn(address)
    data.update(read_back="yes", reason="Correct read-back.")
    assert len(urlencode(data, doseq=True).split("&")) == 9
    assert call_forms.posted_fields(request, order.accession_id, first.pk) == 10
    with monkeypatch.context() as limited:
        limited.setattr(request_limits, "FIELDS_CAP", 8)
        assert submit(address, data).status_code == 400
    assert submit(address, data | {"extra": "", "another": ""}).status_code == 400
    assert submit(address, data).url == url("call-log", order)
    assert first.replacement.lines.count() == 2
    assert call_forms.posted_fields(request, order.accession_id, first.pk) is None

    address = url("correct-call", order, first.replacement.pk)
    data = drawn(address)
    data.update(withdraw="on", reason="Recorded on the wrong accession.")
    assert len(urlencode(data, doseq=True).split("&")) == 10
    assert submit(address, data).url == url("call-log", order)
    assert first.replacement.replacement.withdrawn
    assert settings.DATA_UPLOAD_MAX_NUMBER_FIELDS == 5


def test_ineligible_and_missing_calls_keep_the_default_budget(tech, cs, make_user, clinic, order):
    def fields(user, pk, call_id=None):
        return call_forms.posted_fields(SimpleNamespace(user=user), pk, call_id)

    assert fields(tech, order.accession_id) is None  # no saved results
    enter(tech, order, {"RATIO": "2"})
    revision = order.results.get().revisions.get()
    call = calls.record_call(**call_data(tech, revision))
    for user in (AnonymousUser(), cs, make_user("portal-reader", "supervisor", client=clinic)):
        assert fields(user, order.accession_id) is None
        assert fields(user, order.accession_id, call.pk) is None
    assert fields(tech, 0) is None
    assert fields(tech, order.accession_id, 0) is None
    assert fields(tech, 0, call.pk) is None
    assert fields(make_user("other", "technologist"), order.accession_id, call.pk) is None
