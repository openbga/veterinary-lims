"""The staff pages share one filtered reading with the dashboard. Each send-out names its
submitter, owner and the specimen's own subject, and search finds it by them."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from accessions.days import day_start, laboratory_today
from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import cancel, place
from accessions.tests.pool_fixtures import sources  # noqa: F401
from attachments.models import Attachment
from core.models import AuditEvent
from referrals.models import Laboratory, Referral
from referrals.selectors import SEND_OUTS
from reports.tests.subject_examples import GROUP_NAME, POOL, group_specimen, pooled_order
from results.selectors import entry_progress
from results.tests.conftest import complete, enter, review

from .conftest import DATA, NAME, NUMBER, TRACKING, assign, receive_file, ship, shown_now
from .test_referrals import VALUE, edit, withdraw

pytestmark = pytest.mark.django_db


def url(action, row=None):
    return reverse("referrals:" + action, args=[row.pk] if row else [])


def dashboard(client, key):
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    for figure in response.context["figures"]:
        if figure["key"] == "referrals." + key:
            assert not figure["failed"]
            assert figure["group"] == ("now" if key == "unshipped" else "risk")
            linked = client.get(figure["url"])
            assert linked.status_code == 200
            page = linked.context["page_obj"]
            assert page.paginator.count == figure["count"]
            if page.paginator.count:
                expected = (
                    page[0].referred_at
                    if key == "unshipped"
                    else day_start(page[0].due_day + timedelta(days=1))
                )
                assert expected == figure["oldest_at"]
            return list(page)
    return None


def test_empty_register_hides_risk_but_keeps_the_now_link(client, cs):
    client.force_login(cs)
    assert dashboard(client, "overdue") is None
    assert dashboard(client, "unshipped") == []


def test_deadline_is_optional_and_uses_current_rule_for_shipped_orders(
    client, cs, sup, second, order, outside
):
    client.force_login(cs)
    assert dashboard(client, "overdue") is None
    first = assign(cs, second, outside)
    other = assign(cs, order, outside)
    assert set(dashboard(client, "unshipped")) == {first, other}
    sent = ship(cs, second)
    assert dashboard(client, "unshipped") == [other]
    assert dashboard(client, "overdue") is None
    live = edit(sup, outside, deadline_days=0)
    assert dashboard(client, "overdue") == []
    tomorrow = laboratory_today() + timedelta(days=1)
    with patch("referrals.selectors.laboratory_today", return_value=tomorrow):
        assert dashboard(client, "overdue") == [sent]
        later = edit(sup, live, deadline_days=1)
        assert dashboard(client, "overdue") == []
        edit(sup, later, deadline_days=0, is_active=False)
        assert dashboard(client, "overdue") == [sent]
        row = receive_file(cs, second)
        assert dashboard(client, "overdue") == []
        assert SEND_OUTS.filtered(cs, {"state": "received"}).get() == row
        withdraw(sup, second, row)
        assert dashboard(client, "overdue") == [row]
        assert not SEND_OUTS.filtered(cs, {"state": "received"}).exists()
        cancel(sup, second)
        cancel(sup, order)
        assert dashboard(client, "overdue") == []
        assert dashboard(client, "unshipped") == []
        assert set(SEND_OUTS.filtered(cs, {"state": "cancelled"})) == {row, other}
        assert not SEND_OUTS.filtered(cs, {}).exists()


def test_laboratory_pages_and_scoped_role_checks(client, cs, sup, tech, second, clinic, make_user):
    client.force_login(cs)
    assert client.get(url("laboratory-list")).status_code == 200
    assert client.get(url("laboratory-create")).status_code == 403
    assert client.post(url("laboratory-create"), {"code": "EX", "name": NAME}).status_code == 403
    client.force_login(sup)
    assert (
        client.post(
            url("laboratory-create"), {"code": "EX", "name": NAME, "deadline_days": 0}
        ).status_code
        == 302
    )
    lab = Laboratory.objects.get()
    response = client.get(url("laboratory-detail", lab))
    assert response.status_code == 200 and NAME in response.content.decode()
    edit_url = url("laboratory-edit", lab)
    form = {"expected_revision": lab.revision, "name": "Renamed laboratory", "deadline_days": 1}
    response = client.post(edit_url, form)
    assert response.status_code == 200 and "reason" in response.context["form"].errors
    assert client.post(edit_url, dict(form, reason="Retired this laboratory")).status_code == 302
    response = client.get(url("laboratory-detail", lab))
    assert "Retired this laboratory" in response.content.decode()
    assert (
        client.get(url("laboratory-list"), {"active": "no"}).context["page_obj"].paginator.count
        == 1
    )
    assert "Renamed laboratory" not in client.get(url("refer", second)).content.decode()
    client.force_login(tech)
    assert client.get(url("laboratory-detail", lab)).status_code == 200
    assert client.post(edit_url, form).status_code == 403
    for action in ("refer", "ship", "receive", "withdraw"):
        assert client.get(url(action, second)).status_code == 403
        assert client.post(url(action, second)).status_code == 403
    client.force_login(make_user("viewer", client=clinic))
    for page in (
        url("laboratory-list"),
        url("laboratory-detail", lab),
        url("list"),
        url("detail", second),
    ):
        assert client.get(page).status_code == 403


def test_record_referral_and_checked_file_with_posted_forms(
    client, cs, sup, tech, second, outside, reviewer
):
    client.force_login(cs)
    order = reverse("accessions:order-detail", args=[second.pk])
    refer = url("refer", second)
    assert refer in client.get(order).content.decode()
    assert client.get(refer).status_code == 200
    assert (
        client.post(
            refer, {"shown": shown_now(second), "laboratory": f"{outside.pk}.1"}
        ).status_code
        == 302
    )
    assert url("detail", second) in client.get(order).content.decode()
    stale = shown_now(second)
    ship_url = url("ship", second)
    today = laboratory_today().isoformat()
    assert (
        client.post(
            ship_url, {"shown": stale, "shipped_on": today, "tracking_number": TRACKING}
        ).status_code
        == 302
    )
    report_url = url("receive", second)
    values = {
        "shown": shown_now(second),
        "received_on": today,
        "outside_accession": NUMBER,
        "confirmed": "on",
    }
    for invalid in ({"shown": stale}, {"confirmed": ""}, {"received_on": "2000-01-01"}):
        response = client.post(
            report_url, dict(values, **invalid, files=SimpleUploadedFile("report.txt", DATA))
        )
        assert response.status_code == 200 and response.context["form"].errors
        assert NUMBER in response.content.decode()
    for content in (b"<!doctype html><script></script>", b""):
        response = client.post(
            report_url, dict(values, files=SimpleUploadedFile("report.txt", content))
        )
        assert "files" in response.context["form"].errors
    assert not Attachment.objects.exists()
    response = client.post(
        report_url, dict(values, files=SimpleUploadedFile("report.txt", DATA)), follow=True
    )
    assert response.status_code == 200
    file = Attachment.objects.get()
    download = reverse("attachments:download", args=[file.pk])
    assert download in response.content.decode()
    assert client.post(url("withdraw", second), {}).status_code == 403
    client.force_login(tech)
    for route in ("results:order", "results:enter"):
        response = client.get(reverse(route, args=[second.pk]))
        assert response.status_code == 200 and download in response.content.decode()
    enter(tech, second, VALUE)
    response = client.get(reverse("results:complete", args=[second.pk]))
    assert download in response.content.decode()
    complete(tech, second)
    client.force_login(reviewer)
    assert download in client.get(reverse("results:review", args=[second.pk])).content.decode()
    review(reviewer, second)
    history = client.get(url("detail", second)).content.decode()
    assert "RESULT revision 1" in history and "review " in history
    assert url("receive", second) not in history


def outside_number_at_limit(*, max_length):
    assert Referral._meta.get_field("outside_accession").max_length == max_length
    return NUMBER.ljust(max_length, "0")


@pytest.mark.parametrize("via", ["form", "service"])
def test_outside_number_limit_keeps_the_accepted_report(client, cs, second, shipped, via):
    number = outside_number_at_limit(max_length=120)
    client.force_login(cs)

    def post(value, **changes):
        return client.post(
            url("receive", second),
            {
                "shown": shown_now(second),
                "received_on": laboratory_today().isoformat(),
                "outside_accession": value,
                "confirmed": "on",
                "files": SimpleUploadedFile("report.txt", DATA),
                **changes,
            },
        )

    if via == "form":
        assert post(number).status_code == 302
    else:
        receive_file(cs, second, outside_accession=number)
    history = Referral.objects.filter(order=second)
    original = history.get(received_on__isnull=False)
    assert original.outside_accession == number
    file = Attachment.objects.get()
    revisions = list(history)
    events = AuditEvent.objects.filter(action__in=("referral.received", "attachment.added"))
    assert events.count() == 2

    changes = {
        "reason": "Correct the outside number",
        "shipped_on": shipped.shipped_on,
        "tracking_number": shipped.tracking_number,
    }
    if via == "form":
        response = post(number + "1", **changes)
        assert response.status_code == 200
        assert response.context["form"].has_error("outside_accession", "max_length")
    else:
        with pytest.raises(ValidationError) as refused:
            receive_file(cs, second, outside_accession=number + "1", **changes)
        assert refused.value.error_dict["outside_accession"][0].code == "max_length"
    assert list(history.all()) == revisions
    assert Attachment.objects.get() == file
    assert events.count() == 2


def test_search_and_filters_preserve_order_identity(client, cs, second, received, outside):
    client.force_login(cs)
    for search in (
        NAME.lower(),
        outside.code,
        second.test_code,
        second.test_name,
        second.specimen.code,
        TRACKING,
        NUMBER,
        second.accession.number,
    ):
        result = client.get(
            url("list"), {"q": search, "laboratory": outside.pk, "state": "received"}
        )
        assert list(result.context["page_obj"]) == [received], search
    bad = client.get(url("list"), {"state": "other"})
    assert bad.context["filter_form"].errors
    assert url("detail", second) not in bad.content.decode()
    assert len(Referral.objects.filter(order=second)) == 3


def test_entry_worklist_respects_source_and_recheck(cs, tech, second, shipped):
    def offered():
        return entry_progress(OrderedTest.objects.filter(pk=second.pk)).get()

    assert offered().waiting_for_source and not offered().is_ready
    receive_file(cs, second)
    assert not offered().waiting_for_source
    enter(tech, second, VALUE)
    assert offered().is_ready
    receive_file(cs, second, b"Another source", reason="New revision")
    assert not offered().is_ready
    enter(tech, second, VALUE, reason="Rechecked")
    assert offered().is_ready


def first_cell(response):
    """The first row's row header (the Accession column) as rendered."""
    assert response.status_code == 200
    body = response.content.decode().split("<tbody>", 1)[1]
    return body.split('<th scope="row">', 1)[1].split("</th>", 1)[0]


def tags(html):
    """The texts of the signalment tags in `html`."""
    found = html.split('<ul class="vr-signalment"', 1)[1].split("</ul>", 1)[0]
    return [part.split("</li>", 1)[0].rsplit(">", 1)[-1] for part in found.split("<li")[1:]]


def test_each_send_out_names_the_submitter_the_owner_and_the_specimens_subject(
    client, cs, second, assigned, subject, farm
):
    client.force_login(cs)
    cell = first_cell(client.get(url("list")))
    accession = second.accession
    assert accession.number in cell
    # One line: the submitter (and owner) and the subject; then its signalment tags.
    assert (
        f'<div class="small"><span class="vr-muted"><bdi>{accession.submitter.name}</bdi> · </span>'
        "<bdi>Rex</bdi> "
        '<span class="vr-id vr-muted">AN-000901</span></div>'
    ) in cell
    assert tags(cell) == ["Dog", "Beagle", subject.get_sex_display(), subject.age_text]
    # The owner shows only when the accession names one, and it is never the submitter.
    Accession.objects.filter(pk=accession.pk).update(owner=farm)
    cell = first_cell(client.get(url("list")))
    assert (
        f"<bdi>{accession.submitter.name}</bdi> · Owner <bdi>{farm.name}</bdi> · </span>"
        "<bdi>Rex</bdi>"
    ) in cell
    Accession.objects.filter(pk=accession.pk).update(owner=None, owner_name="Example Owner")
    assert " · Owner <bdi>Example Owner</bdi> · </span>" in first_cell(client.get(url("list")))


def test_search_finds_a_send_out_by_the_submitter_or_the_animal(
    client, cs, second, assigned, rex, clinic
):
    client.force_login(cs)
    for search in (clinic.name.upper(), "rex", rex.number.lower()):
        found = client.get(url("list"), {"q": search}).context["page_obj"]
        assert list(found) == [assigned], search
    assert not client.get(url("list"), {"q": "Nobody here"}).context["page_obj"]


def test_a_group_send_out_shows_the_groups_number_name_species_and_kind(
    client, cs, tech, receive, add, farm, site, dog, titre, outside
):
    specimen = group_specimen(cs, receive, add, farm, site, dog)
    row = assign(cs, place(tech, specimen, titre)[0], outside)
    number = specimen.subject.number
    client.force_login(cs)
    cell = first_cell(client.get(url("list")))
    assert (
        f" · Owner <bdi>{farm.name}</bdi> · </span><bdi>{number} {GROUP_NAME}</bdi></div>" in cell
    )
    assert tags(cell) == ["Dog", "Pen"]
    for search in ("meadow", number):
        assert list(client.get(url("list"), {"q": search}).context["page_obj"]) == [row]


def test_a_pooled_send_out_shows_the_pool_and_its_species(
    client,
    cs,
    sup,
    sources,  # noqa: F811
    titre,
    outside,
):
    row = assign(cs, pooled_order(cs, sup, sources, titre), outside)
    client.force_login(cs)
    cell = first_cell(client.get(url("list")))
    assert f' · </span>Pool <span class="vr-id-text">{POOL}</span></div>' in cell
    assert tags(cell) == ["Dog"]
    assert list(client.get(url("list"), {"q": POOL.lower()}).context["page_obj"]) == [row]


def test_the_send_outs_list_reads_the_names_without_a_query_per_row(
    client, cs, second, order, outside, django_assert_max_num_queries
):
    assign(cs, second, outside)
    client.force_login(cs)
    client.get(url("list"))  # warm the per-request reads (preferences, menu)
    with django_assert_max_num_queries(80) as one:
        assert len(client.get(url("list")).context["page_obj"]) == 1
    assign(cs, order, outside)
    with django_assert_max_num_queries(len(one.captured_queries)):
        assert len(client.get(url("list")).context["page_obj"]) == 2


def test_a_corrected_referral_is_filed_under_corrections_in_its_history(
    client, cs, second, shipped
):
    """A correction records the same audit action as the first shipment (referral.shipped); the
    History panel still files it under Corrections (core.history.kind_of)."""
    import re

    ship(cs, second, tracking_number="DEMO-TRACKING-743", reason="Tracking number misread")
    client.force_login(cs)
    html = client.get(url("detail", second)).content.decode()
    entries = re.findall(r"<li class=\"vr-history-item\"[^>]*>.*?</li>", html, re.S)
    corrected = [entry for entry in entries if "Referral corrected" in entry]
    assert corrected and all('data-vr-history-kind="corrections"' in e for e in corrected)
    first = [entry for entry in entries if "Shipment recorded" in entry]
    assert first and all('data-vr-history-kind="orders"' in e for e in first)
