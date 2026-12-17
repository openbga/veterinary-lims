"""Authorization, exact figures and their page links for live and saved months."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from accessions.days import day_start, laboratory_today
from accessions.specimens import update_rejection_reason
from catalog.services import update_section
from indicators import services
from indicators.counting import MEASURES
from indicators.models import MonthlyRevision
from indicators.months import following, month_key
from indicators.presentation import Period
from reports.tests.conftest import finish, release
from turnaround.services import save_target

pytestmark = pytest.mark.django_db

OVERVIEW = reverse("indicators:overview")
HISTORY = reverse("indicators:history")


def revision(row):
    return reverse("indicators:revision", args=[row.pk])


def recount(row):
    return reverse("indicators:recount", args=[row.pk])


def test_each_route_checks_lab_role_including_direct_links(client, counted, make_user, clinic):
    urls = [
        OVERVIEW,
        HISTORY,
        revision(counted),
        recount(counted),
        Period.saved(counted).link("received"),
    ]
    for url in urls:
        assert client.get(url).status_code == 302
    for user in (
        make_user("desk", "client_services"),
        make_user("bench", "technologist"),
        make_user("reader", "pathologist"),
        make_user("cashier", "billing"),
        make_user("console", is_superuser=True),
        make_user("portal", client=clinic),
    ):
        client.force_login(user)
        for url in urls:
            assert client.get(url).status_code == 403, (user.username, url)
        assert (
            client.post(recount(counted), {"expected_revision": 1, "reason": "Example"}).status_code
            == 403
        )
    assert not MonthlyRevision.objects.filter(number=2).exists()
    for name in ("admin", "supervisor"):
        client.force_login(make_user(name, name))
        for url in urls:
            response = client.get(url)
            assert response.status_code == 200, (name, url)
            assert "no-store" in response.headers["Cache-Control"]
    for url in (OVERVIEW, HISTORY, revision(counted), urls[-1]):
        assert client.post(url).status_code == 405


def assert_links(client, page, index):
    """Follow every distinct link for this column. Percentages point to the numerator."""
    html = page.content.decode()
    panels = page.context["panels"]
    keys = set()
    for panel in panels:
        for series in [panel, *panel.get("sections", ())]:
            points = [
                (cell["month"], cell["value"])
                for cell in series["rows"][-1]["cells"]
                if cell["value"] is not None
            ]
            chart = series["chart"]
            assert points == ([(p["month"], p["share"]) for p in chart["points"]] if chart else [])
            for row in series["rows"]:
                cell = row["cells"][index]
                if row.get("percent"):
                    assert cell["url"] == series["rows"][0]["cells"][index]["url"]
                    continue
                keys.add(row["key"])
                assert f'href="{escape(cell["url"])}"' in html
                result = client.get(cell["url"])
                assert result.status_code == 200, cell
                records = result.context["page_obj"]
                assert records.paginator.count == cell["value"]
                assert result.context["section"] == series["section"]
                for entry in records:
                    assert entry["url"] in result.content.decode()
                    assert entry["family"] == MEASURES[row["key"]].family
                    assert not series["section"] or series["section"] == entry["section_code"]
                    assert client.get(entry["url"]).status_code == 200
    assert keys == MEASURES.keys()


def test_live_preview_then_closed_charts_and_lists_match_every_measure(
    client, period, second, add, leaked, sup, tech, releaser, accession, monkeypatch
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Synthetic.")
    finish(second, tech, releaser)
    save_target(actor=sup, test_code=second.test.code, business_days=100, expected_revision=0)
    release(releaser, accession)
    client.force_login(sup)
    page = client.get(OVERVIEW)
    assert page.status_code == 200
    columns = page.context["columns"]
    assert (
        len(columns) == 13
        and columns[-1].first == period
        and columns[-1].last == laboratory_today()
    )
    assert columns[-1].totals["released"] == columns[-1].totals["reviewed"] == 1
    assert_links(client, page, -1)
    instant = day_start(following(period))
    monkeypatch.setattr(timezone, "now", lambda: instant)
    client.force_login(sup)  # The earlier session expired during the change of month.
    preview = client.get(OVERVIEW)
    assert period in preview.context["previews"]
    stale = preview.context["columns"][-2].link("reviewed")
    assert client.get(stale).context["page_obj"].paginator.count == 1
    assert services.close_months(now=instant)["closed"] == 12
    with CaptureQueriesContext(connection) as queries:
        page = client.get(OVERVIEW)
    assert all('FROM "indicators_member"' not in q["sql"] for q in queries)
    previous = page.context["columns"][-2]
    assert previous.totals == columns[-1].totals
    assert previous.revision and not page.context["previews"]
    assert client.get(stale).url == previous.link("reviewed")
    assert_links(client, page, -2)


def turnaround_lists(client, page, index):
    """Follow each turnaround row's link for one column: {measure: {order: outcome label}}."""
    (panel,) = [panel for panel in page.context["panels"] if panel["key"] == "on-time"]
    lists = {}
    for row in panel["rows"]:
        if row.get("percent"):
            continue
        cell = row["cells"][index]
        response = client.get(cell["url"])
        assert response.status_code == 200, cell
        records = response.context["page_obj"]
        assert records.paginator.count == cell["value"]
        lists[row["key"]] = {entry["record_id"]: entry["label"] for entry in records}
    return lists


def test_open_orders_past_due_and_not_yet_due_link_to_their_rows_live_and_saved(
    client, period, order, second, sup, tech, releaser, monkeypatch
):
    save_target(actor=sup, test_code=order.test.code, business_days=1, expected_revision=0)
    save_target(actor=sup, test_code=second.test.code, business_days=100, expected_revision=0)
    later = day_start(period + timedelta(days=20)) + timedelta(hours=9)
    monkeypatch.setattr(timezone, "now", lambda: later)
    client.force_login(sup)
    late = "Open past due (counted late)"
    waiting = "Open, not yet due"
    expected = {
        "on-time": {},
        "counted": {order.pk: late},
        "finished": {},
        "overdue": {order.pk: late},
        "not-yet-due": {second.pk: waiting},
    }
    page = client.get(OVERVIEW)
    assert turnaround_lists(client, page, -1) == expected
    live = client.get(page.context["columns"][-1].link("overdue"))
    html = live.content.decode()
    assert f'before <time datetime="{laboratory_today()}">' in html
    assert late in html and "<td>—</td>" in html
    instant = day_start(following(period)) + timedelta(minutes=3)
    monkeypatch.setattr(timezone, "now", lambda: instant)
    client.force_login(sup)
    assert services.close_months(now=instant)["closed"] == 12
    finish(second, tech, releaser)
    page = client.get(OVERVIEW)
    saved = page.context["columns"][-2]
    assert saved.revision and saved.revision.counted_on == following(period)
    assert turnaround_lists(client, page, -2) == expected
    for code, key, ids in (
        ("CLINPATH", "overdue", {order.pk}),
        ("SEROLOGY", "not-yet-due", {second.pk}),
    ):
        rows = client.get(saved.link(key, section=code)).context["page_obj"]
        assert {entry["record_id"] for entry in rows} == ids
    html = client.get(saved.link("not-yet-due")).content.decode()
    assert f'before <time datetime="{following(period)}">' in html
    assert_links(client, page, -2)


def test_empty_history_no_denominator_and_invalid_direct_queries(client, sup):
    client.force_login(sup)
    assert "No closed months yet" in client.get(HISTORY).content.decode()
    page = client.get(OVERVIEW)
    assert len(page.context["previews"]) == 12
    for panel in page.context["panels"]:
        if panel["percent"]:
            assert panel["chart"] is None
            assert all(cell["value"] is None for cell in panel["rows"][-1]["cells"])
        else:
            assert len(panel["chart"]["points"]) == 13
    today = laboratory_today()
    url = reverse("indicators:records", args=[month_key(today), "received"])
    q = f"?through={today}"
    assert "No records counted" in client.get(url + q).content.decode()
    for query in (
        "",
        "?revision=0",
        "?revision=1",
        "?revision=9999999999",
        q + "&revision=1",
        q + "&section=SEROLOGY",
        q + "&reason=QNS",
        q + "&per_page=1",
        "?through=never",
        f"?through={today + timedelta(days=1)}",
    ):
        assert client.get(url + query).status_code == 404
    for path in (url.replace("received", "guess"), url.replace(month_key(today), "2026-13")):
        assert client.get(path + q).status_code == 404


def test_earlier_count_keeps_labels_dates_links_and_stale_reason(
    client, counted, sup, serology, leaked
):
    client.force_login(sup)
    old = Period.saved(counted)
    url = recount(counted)
    info = client.get(url)
    assert info.context["form"]["expected_revision"].value() == 1
    assert client.post(url, {"reason": "missing number"}).context["form"].errors
    assert client.post(url, {"reason": "  ", "expected_revision": 1}).context["form"].errors
    update_section(
        actor=sup,
        section_id=serology.pk,
        expected_revision=serology.revision,
        reason="New section name.",
        name="Example antibodies",
    )
    update_rejection_reason(
        actor=sup,
        reason_id=leaked.pk,
        expected_revision=leaked.revision,
        reason="Clarify label.",
        label="Broken container",
    )
    why = "Review after relabelling."
    saved = client.post(url, {"reason": why, "expected_revision": 1})
    latest = MonthlyRevision.objects.get(month=counted.month, number=2)
    assert saved.url == revision(latest) and latest.reason == why
    obsolete = client.post(url, {"reason": "Concurrent note.", "expected_revision": 1})
    assert services.STALE in obsolete.content.decode()
    assert obsolete.context["form"]["reason"].value() == "Concurrent note."
    assert not MonthlyRevision.objects.filter(number=3).exists()
    history = client.get(HISTORY)
    assert history.context["page_obj"].paginator.count == 13
    assert why in history.content.decode()
    assert "Earlier count" in client.get(revision(counted)).content.decode()
    for column, section, label in (
        (old, "Serology", leaked.label),
        (Period.saved(latest), "Example antibodies", "Broken container"),
    ):
        assert label in client.get(column.reasons()[0]["url"]).content.decode()
        rows = client.get(column.link("reviewed", section=serology.code))
        assert section in rows.content.decode()


def test_closed_drill_pages_query_only_the_requested_members(client, period, add, sup, monkeypatch):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    decided = [add(decision="accepted").pk for _ in range(26)]
    instant = day_start(following(period))
    monkeypatch.setattr(timezone, "now", lambda: instant)
    services.close_months(now=instant)
    closed = MonthlyRevision.objects.get(month=period)
    url = Period.saved(closed).link("decided")
    client.force_login(sup)
    first = client.get(url)
    assert first.context["page_obj"].paginator.count == 26
    with CaptureQueriesContext(connection) as queries:
        second = client.get(url, {"page": 2, "per_page": 25, "revision": closed.number})
    assert second.status_code == 200
    pages = (first.context["page_obj"], second.context["page_obj"])
    assert [record["record_id"] for page in pages for record in page] == decided
    reads = [
        q["sql"]
        for q in queries
        if 'FROM "indicators_member"' in q["sql"] and '"evidence"' in q["sql"]
    ]
    assert len(reads) == 1 and "LIMIT 1 OFFSET 25" in reads[0]


def test_admin_can_recount_but_neither_a_forged_nor_obsolete_form_can(client, counted, make_user):
    client.force_login(make_user("another", "admin"))
    path = recount(counted)
    note = "Synthetic weekend correction."
    first = client.post(path, {"reason": note, "expected_revision": 1})
    assert first.status_code == 302
    attempt = client.post(path, {"reason": note, "expected_revision": 2})
    assert services.STALE in attempt.content.decode()
    assert MonthlyRevision.objects.filter(month=counted.month).count() == 2
