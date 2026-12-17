"""The Specimens list: every staff role reads the received specimens with their receipt decisions
from Accessioning in the sidebar, filters them by decision ("May take tests" included) and by
whether the accession is cancelled, finds one by its identifier, and meets an empty result with a
way back. Run at a desktop and a phone width in both themes (the `view` fixture)."""

import re
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import View
from helpers import field, grid_search, pick, sign_in
from playwright.sync_api import Page, expect
from test_phone_layout import open_filter_sheet

pytestmark = pytest.mark.django_db(transaction=True)


def fits(page: Page, view: View) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]


def received():
    from accessions.specimen_selectors import received_specimens

    return received_specimens()


def cancel_an_accession_with_specimens() -> list[str]:
    """Cancel the first accession that has specimens; returns the codes of its specimens."""
    from accessions.models import Accession
    from accessions.services import cancel_accession
    from accounts.models import User

    accession = Accession.objects.filter(status="received", specimens__isnull=False).first()
    cancel_accession(
        actor=User.objects.get(username="demo_admin"),
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic cancellation for the Specimens list",
    )
    return list(received().filter(accession=accession).values_list("code", flat=True))


def open_specimens(page: Page, view: View) -> None:
    page.goto("/")
    if view.phone:
        page.get_by_role("navigation", name="Quick actions").get_by_role(
            "button", name="Menu"
        ).click()
    nav = page.locator("#vr-nav")
    expect(nav.locator(".vr-nav-heading", has_text="Accessioning")).to_be_visible()
    nav.get_by_role("link", name="Specimens", exact=True).click()
    expect(page).to_have_url(re.compile(r"/accessions/specimens/$"))
    expect(page.get_by_role("heading", level=1, name="Specimens", exact=True)).to_be_visible()


def rows(page: Page):
    return page.locator("table.vr-table tbody tr")


def filter_by(page: Page, view: View, **choices: str) -> None:
    """Choose `choices` (label -> option) in the list's filters and apply them, on a phone in the
    Filter and sort sheet."""
    scope = open_filter_sheet(page) if view.phone else page
    for label, option in choices.items():
        pick(field(scope, label), label=option)
    scope.get_by_role("button", name="Apply").click()


def search_for(page: Page, view: View, text: str) -> None:
    scope = open_filter_sheet(page) if view.phone else page
    grid_search(scope, re.compile("^Filter")).fill(text)
    scope.get_by_role("button", name="Apply").click()
    expect(page).to_have_url(re.compile(r"q="))


def footer(page: Page):
    return page.locator(".vr-pagination p.vr-count")


def expect_specimens(page: Page, view: View, specimens, *, includes=None, excludes=None) -> None:
    expected = sorted(specimen.display_code for specimen in specimens)
    if not expected:
        expect(rows(page)).to_have_count(0)
        fits(page, view)
        return

    shown = []
    next_page = page.get_by_role("link", name="Next page", exact=True)
    params = parse_qs(urlsplit(page.url).query, keep_blank_values=True)
    per_page = int(page.locator('.vr-pagination select[name="per_page"]').input_value())
    for number, start in enumerate(range(0, len(expected), per_page), start=1):
        if number > 1:
            expect(next_page).to_be_visible()
            next_page.click()
            expect(page).to_have_url(re.compile(rf"[?&]page={number}(?:&|$)"))
            assert parse_qs(urlsplit(page.url).query, keep_blank_values=True) == {
                **params,
                "page": [str(number)],
            }
        end = min(start + per_page, len(expected))
        expect(footer(page)).to_contain_text(
            f"Showing {start + 1:,}–{end:,} of {len(expected):,} specimens"
        )
        expect(rows(page)).to_have_count(end - start)
        shown.extend(rows(page).locator("th[scope=row] a").all_text_contents())
        if includes is not None:
            expect(rows(page)).to_contain_text([includes] * (end - start))
        if excludes is not None:
            expect(page.locator("table.vr-table tbody")).not_to_contain_text(excludes)
        fits(page, view)
    expect(next_page).to_have_count(0)
    assert sorted(shown) == expected


def test_the_specimens_list_filters_by_decision_and_cancelled_and_finds_by_identifier(
    page: Page, demo, view: View
):
    from accessions.specimen_models import TESTABLE, Decision

    cancelled_codes = cancel_an_accession_with_specimens()
    everything = received()
    assert cancelled_codes and everything.count() > len(cancelled_codes)

    sign_in(page, "demo_technologist", demo.password)
    open_specimens(page, view)
    expect(rows(page).first).to_be_visible()
    for head in ("Specimen", "Accession", "Subject", "Decision"):
        header = page.locator("table.vr-table > thead").get_by_text(head, exact=True)
        if view.phone:
            expect(header).to_be_attached()
        else:
            expect(header).to_be_visible()
    # The row's specimen and accession are links, and the decision is worded, not coloured.
    first = rows(page).first
    expect(first.get_by_role("link")).to_have_count(2)
    if view.phone:
        expect(first.locator('td[data-vr-label="Subject"]')).to_be_visible()
    expect_specimens(page, view, everything)

    # By decision.
    rejected = received().filter(decision=Decision.REJECTED)
    assert rejected.exists()
    filter_by(page, view, Decision="Rejected")
    expect(page).to_have_url(re.compile(r"decision=rejected"))
    assert "page" not in parse_qs(urlsplit(page.url).query, keep_blank_values=True)
    expect_specimens(page, view, rejected, includes="Rejected", excludes="Not decided yet")

    # May take tests: accepted, or accepted with a deviation.
    page.goto("/accessions/specimens/")
    testable = received().filter(decision__in=TESTABLE)
    filter_by(page, view, Decision="May take tests")
    expect(page).to_have_url(re.compile(r"decision=testable"))
    expect_specimens(
        page, view, testable, includes="Accepted", excludes=re.compile("Rejected|Not decided yet")
    )

    # Whether the accession is cancelled, which the list says beside its number.
    page.goto("/accessions/specimens/")
    filter_by(page, view, Accession="Cancelled")
    expect(page).to_have_url(re.compile(r"cancelled=yes"))
    expect_specimens(page, view, everything.filter(code__in=cancelled_codes), includes="Cancelled")
    page.goto("/accessions/specimens/")
    filter_by(page, view, Accession="Not cancelled")
    expect(page).to_have_url(re.compile(r"cancelled=no"))
    expect_specimens(page, view, everything.exclude(code__in=cancelled_codes), excludes="Cancelled")

    # Both filters together narrow the list further.
    page.goto("/accessions/specimens/")
    filter_by(page, view, Decision="May take tests", Accession="Cancelled")
    expect(page).to_have_url(re.compile(r"decision=testable"))
    expect(page).to_have_url(re.compile(r"cancelled=yes"))
    expect_specimens(page, view, testable.filter(code__in=cancelled_codes))

    # By the specimen's identifier, in lower case.
    page.goto("/accessions/specimens/")
    code = received().order_by("pk").first().code
    expected = received().filter(code__icontains=code.lower())
    search_for(page, view, code.lower())
    expect(rows(page).first).to_contain_text(code)
    expect(footer(page)).to_contain_text("matching filters")
    expect_specimens(page, view, expected)

    # By the accession's number.
    from accessions.models import Accession

    number = Accession.objects.get(specimens__code=code).number
    page.goto("/accessions/specimens/")
    search_for(page, view, number)
    expect(rows(page).first).to_contain_text(number)
    expect_specimens(page, view, received().filter(accession__number=number), includes=number)

    # Nothing found says so and offers the way back.
    page.goto("/accessions/specimens/")
    search_for(page, view, "no specimen has this")
    expect(page.get_by_text("No specimens match these filters")).to_be_visible()
    expect(rows(page)).to_have_count(0)
    fits(page, view)
    (open_filter_sheet(page) if view.phone else page).get_by_role("link", name="Clear all").click()
    expect(page).to_have_url(re.compile(r"/accessions/specimens/$"))
    expect_specimens(page, view, everything)
    assert page.console_errors == []


def test_every_control_of_the_specimens_list_has_its_own_name(page: Page, demo, view: View):
    sign_in(page, "demo_client_services", demo.password)
    page.goto("/accessions/specimens/?decision=testable&cancelled=no")
    if view.phone:
        open_filter_sheet(page)
    toolbar = page.get_by_role("search", name="Filter specimens")
    more = toolbar.get_by_role("button", name="More filters")
    if more.get_attribute("aria-expanded") != "true":
        more.click()
    expect(field(toolbar, "Reason for rejecting")).to_be_visible()
    controls = [
        line
        for line in toolbar.aria_snapshot().splitlines()
        if re.match(r"\s*- (button|combobox|searchbox|textbox|checkbox|link|spinbutton) ", line)
    ]
    names = [re.match(r'\s*- \w+ "(.*?)"', line) for line in controls]
    assert all(names), f"A control has no name: {controls}"
    names = [match.group(1) for match in names]
    assert len(names) >= 8, names
    for label in (
        "Search",
        "Decision",
        "Accession",
        "More filters",
        "Apply",
        "Client consulted",
        "Reason for rejecting",
        "Received from",
        "Received to",
        "Decided from",
        "Decided to",
    ):
        assert any(name.startswith(label) for name in names), f"{label} is missing from {names}"
    assert len(set(names)) == len(names), f"Two controls share a name: {names}"
    fits(page, view)
    assert page.console_errors == []
