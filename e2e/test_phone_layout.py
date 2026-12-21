"""Phone use (docs/ui-standards.md section 13) on every frame page: at the narrowest and widest
phone widths there is no horizontal page scrolling and no control under 44px, except links
inside running text (WCAG 2.5.8). Add a page here when you add one to the frame."""

import re

import pytest
from conftest import Lab, View
from helpers import contrast_ratio, grid_search, sign_in
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)

PHONES = [{"width": 360, "height": 780}, {"width": 430, "height": 900}]
ANONYMOUS = ["/accounts/login/", "/accounts/password/reset/"]
STAFF = [
    "/",
    "/clients/",
    "/clients/?active=yes&contacts=none",
    "/clients/{clinic}/",
    "/clients/new/",
    "/clients/{clinic}/edit/",
    "/clients/{clinic}/contacts/new/",
    "/clients/{clinic}/sites/new/",
    "/clients/{clinic}/timeline/",
    "/animals/",
    "/animals/groups/",
    "/animals/new/",
    "/animals/groups/new/",
    "/animals/groups/{group}/",
    "/animals/groups/{group}/edit/",
    "/animals/{animal}/",
    "/animals/{animal}/edit/",
    "/animals/{animal}/identifiers/new/",
    "/animals/{animal}/identifiers/{identifier}/",
    "/accessions/",
    "/submissions/",
    "/accessions/?status=received&specimens=none",
    "/accessions/specimens/",
    "/accessions/specimens/?decision=pending&cancelled=no",
    "/accessions/new/",
    "/accessions/new/?submitter={clinic}",
    "/accessions/{accession}/",
    "/accessions/{accession}/correct/",
    "/accessions/{accession}/official-form/",
    "/accessions/{accession}/cancel/",
    "/custody/{accession}/mark/",
    "/accessions/numbering/",
    "/accessions/{accession}/specimens/new/",
    "/accessions/specimens/{specimen}/",
    "/accessions/specimens/{specimen}/decide/",
    "/accessions/specimens/{specimen}/correct/",
    "/accessions/{derived_accession}/",
    "/accessions/specimens/{derived}/",
    "/accessions/specimens/{derived_parent}/derive/",
    "/accessions/specimens/{derived}/correct-derived/",
    "/accessions/rejection-reasons/",
    "/accessions/rejection-reasons/new/",
    "/accessions/rejection-reasons/{rejection_reason}/",
    "/accessions/rejection-reasons/{rejection_reason}/edit/",
    "/accessions/specimens/{orderable}/orders/new/",
    "/accessions/specimens/{orderable}/orders/panel/",
    "/accessions/orders/{order}/",
    "/accessions/orders/{order}/cancel/",
    "/referrals/",
    "/runs/",
    "/imports/mappings/",
    "/billing/prices/",
    "/billing/prices/new/",
    "/billing/prices/{price_list}/",
    "/billing/charges/",
    "/billing/charges/{bill}/",
    "/billing/charges/{bill}/new/",
    "/billing/charges/{bill}/{line}/price/",
    "/billing/invoices/",
    "/billing/invoices/new/",
    "/billing/invoices/{invoice}/",
    "/billing/invoices/{invoice}/credit/",
    "/billing/invoices/{note}/",
    "{invoice_preview}",
    "/referrals/{received}/",
    "/referrals/{unshipped}/",
    "/referrals/{order}/refer/",
    "/referrals/{unshipped}/ship/",
    "/referrals/{received}/receive/",
    "/referrals/{received}/withdraw/",
    "/referrals/laboratories/",
    "/referrals/laboratories/new/",
    "/referrals/laboratories/{laboratory}/",
    "/referrals/laboratories/{laboratory}/edit/",
    "/accessions/worklists/",
    "/accessions/worklists/{worklist_section}/",
    "/accessions/{ext_accession}/",
    "/accessions/specimens/{ext_specimen}/",
    "/animals/{ext_animal}/",
    "/external-identifiers/",
    "/external-identifiers/?q=rl-778120",
    "/external-identifiers/?q=v-",
    "/external-identifiers/?q=nothing-carries-this",
    "/external-identifiers/{ext_identifier}/",
    "/external-identifiers/{ext_ended}/",
    "/external-identifiers/{ext_identifier}/correct/",
    "/external-identifiers/{ext_identifier}/end/",
    "/external-identifiers/add/accession/{accession}/",
    "/external-identifiers/add/animal/{animal}/",
    "/external-identifiers/add/specimen/{specimen}/",
    "/external-identifiers/systems/",
    "/external-identifiers/systems/?active=no",
    "/external-identifiers/systems/new/",
    "/external-identifiers/systems/{ext_system}/",
    "/external-identifiers/systems/{ext_retired}/",
    "/external-identifiers/systems/{ext_system}/edit/",
    "/labels/accessions/{accession}/",
    "/labels/scan/",
    "/labels/size/",
    "/turnaround/",
    "/retention/",
    "/retention/classes/",
    "/turnaround/?section={worklist_section}&deadline=overdue",
    "/turnaround/?section={worklist_section}&deadline=today",
    "/turnaround/monthly/",
    "/turnaround/settings/",
    "/turnaround/settings/weekdays/",
    "/turnaround/settings/holidays/new/",
    "/turnaround/settings/holidays/{holiday}/",
    "/turnaround/settings/targets/{test}/",
    "/retention/?state=review",
    "/retention/{specimen}/",
    "/retention/{derived}/",
    "/retention/{specimen}/location/",
    "/retention/classes/{test}/",
    "/retention/classes/{test}/set/",
    "/authorizations/",
    "/authorizations/new/",
    "/authorizations/notice/",
    "/authorizations/{authorization}/",
    "/authorizations/{authorization}/withdraw/",
    "/results/worklists/",
    "/results/worklists/{worklist_section}/",
    "/results/orders/{order}/",
    "/results/accessions/{accession}/calls/",
    "/results/orders/{order}/enter/",
    "/results/orders/{order}/comment/",
    "/results/orders/{order}/complete/",
    "/results/pathology/",
    "/results/returned/",
    "/results/critical/",
    "/reports/versions/{report_version}/",
    "/holds/",
    "/holds/new/test/",
    "/holds/new/orders/",
    "/holds/{hold}/",
    "/holds/{hold}/lift/",
    "/holds/affected/",
    "/holds/affected/{report_version}/",
    "/reports/deliveries/",
    "/reports/accessions/{accession}/recipients/",
    "/reports/accessions/{accession}/recipients/add/",
    "/conditions/",
    "/conditions/?status=pending",
    "/conditions/{waiting}/",
    "/conditions/{recorded}/",
    "/conditions/{waiting}/record/",
    "/conditions/{recorded}/correct/",
    "/conditions/{recorded}/withdraw/",
    "/conditions/list/",
    "/conditions/list/new/",
    "/conditions/list/new/{condition_component}/",
    "/conditions/list/{condition}/",
    "/conditions/list/{condition}/revise/",
    "/conditions/list/{condition}/retire/",
    "/species/",
    "/species/{species}/",
    "/species/new/",
    "/species/{species}/edit/",
    "/species/{species}/breeds/new/",
    "/sections/",
    "/sections/{section}/",
    "/sections/new/",
    "/sections/{section}/edit/",
    "/specimen-types/",
    "/specimen-types/{specimen_type}/",
    "/specimen-types/new/",
    "/specimen-types/{specimen_type}/edit/",
    "/units/",
    "/units/{unit}/",
    "/units/new/",
    "/units/{unit}/edit/",
    "/tests/",
    "/tests/{test}/",
    "/tests/new/",
    "/tests/{test}/edit/",
    "/tests/{test}/components/new/",
    "/tests/{test}/components/{component}/",
    "/tests/{test}/revisions/1/",
    "/panels/",
    "/panels/{catalog_panel}/",
    "/panels/new/",
    "/panels/{catalog_panel}/edit/",
    "/panels/{catalog_panel}/revisions/1/",
    "/choice-lists/",
    "/choice-lists/{choice_list}/",
    "/choice-lists/new/",
    "/choice-lists/{choice_list}/edit/",
    "/choice-lists/{choice_list}/values/new/",
    "/catalog-csv/",
    "/catalog-csv/species/import/",
    "/code-maps/",
    "/code-maps/{code_map}/",
    "/code-maps/new/",
    "/code-maps/{code_map}/edit/",
    "/code-maps/import/",
    "/code-maps/not-yet-mapped/",
    "/intervals/",
    "/breakpoints/",
    "/organism-groups/",
    "/intervals/{interval}/",
    "/intervals/new/",
    "/intervals/{interval}/edit/",
    "/intervals/preview/",
    "/intervals/preview/?test={test}&species={species_dog}",
    "/methods/",
    "/methods/{method}/",
    "/methods/{method_development}/",
    "/tests/{test}/methods/new/",
    "/methods/{method_development}/edit/",
    "/methods/{method}/correct/",
    "/methods/{method_development}/evidence/new/",
    "/methods/{method_development}/evidence/{evidence}/withdraw/",
    "/methods/{method_development}/approve/",
    "/methods/{method}/retire/",
    "/methods/files/{file}/withdraw/",
    "/lab/profile/",
    "/lab/profile/edit/",
    "/lab/profile/logo/",
    "/lab/profile/certificates/new/",
    "/lab/contacts/privacy/",
    "/lab/contacts/security/",
    "/lab/security/second-factor/",
    "/lab/security/sessions/portal/",
    "/account/sessions/",
    "/account/sign-ins/",
    "/lab/security/",
    "/lab/announcements/",
    "/lab/announcements/new/",
    "/lab/record-retention/",
    "/lab/export-outbox/",
    "/lab/export-outbox/targets/",
    "/lab/export-outbox/targets/new/",
    "/lab/scheduled-jobs/",
    "/whats-new/",
    "/accounts/password/change/",
    "/accounts/email/",
    "/accounts/2fa/",
]
# The client portal's pages: the portal account's home, and the home of an account narrowed to
# the sites of its organization.
PORTAL = {
    "demo_client": [
        "/portal/",
        "/portal/requests/",
        "/portal/requests/new/",
        "/portal/animals/",
        "/portal/accessions/",
        "/portal/accessions/{portal_accession}/",
    ],
    "demo_client_farm": ["/portal/", "/portal/animals/", "/portal/accessions/"],
    "demo_client_invoices": ["/portal/", "/portal/invoices/"],
}
# Pages of an account that holds the capability to review and release results (the admin role
# does not): the release page of the accession the demonstration leaves reviewed and unreleased.
RELEASERS = ["/reports/accessions/{unreleased}/release/"]

# Controls a finger must hit. A link is exempt only when it sits in running text.
PROBE = """() => {
  const found = [];
  const inText = el => el.tagName === 'A' && getComputedStyle(el).display === 'inline'
    && !!el.closest('p, td, dd, .vr-facts, .form-text, .vr-form-note, label, .alert, '
      + '.breadcrumb, .vr-change-summary');
  const controls = 'a[href], button, '
    + 'input:not([type=hidden]):not([type=checkbox]):not([type=radio]), '
    + 'select:not(.tomselected), textarea, summary, .ts-wrapper, .form-check-label';
  for (const el of document.querySelectorAll(controls)) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || getComputedStyle(el).visibility === 'hidden') continue;
    if (el.closest('[hidden], .visually-hidden, .visually-hidden-focusable, .d-none')) continue;
    if (el.matches('input.tomselected, .ts-control input') || inText(el)) continue;
    if (r.height < 43.5) {
      const name = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim();
      const tag = `${el.tagName.toLowerCase()}.${el.className}`;
      found.push(`${tag} "${name.slice(0, 40)}" ${Math.round(r.height)}px`);
    }
  }
  return {overflow: document.documentElement.scrollWidth - window.innerWidth, small: found};
}"""


def check_portal_bar(page: Page, where: str, problems: list):
    """The portal's Home link is a full-height control at the bottom of the screen."""
    home = page.get_by_role("navigation", name="Portal").get_by_role("link", name="Home")
    box = home.bounding_box()
    if box is None or box["height"] < 44:
        problems.append(f"{where}: portal Home link {box}")


def check(page: Page, where: str, problems: list):
    result = page.evaluate(PROBE)
    if result["overflow"] > 0:
        problems.append(f"{where}: page scrolls sideways by {result['overflow']}px")
    problems.extend(f"{where}: {item}" for item in result["small"])


@pytest.mark.parametrize("phone", PHONES, ids=lambda size: f"{size['width']}px")
def test_frame_pages_fit_a_phone_with_44px_targets(page: Page, demo: Lab, phone):
    from accessions.models import Accession
    from accessions.order_models import OrderedTest
    from accessions.specimen_models import Decision, RejectionReason, Specimen
    from animals.models import Animal, AnimalGroup, Species
    from authorizations.models import Authorization
    from catalog.interval_models import ReferenceInterval
    from catalog.models import ChoiceList, Panel, Section, SpecimenType, Test, Unit
    from clients.models import Client
    from terminology.models import CodeMap
    from turnaround.models import Holiday

    authorization = Authorization.objects.order_by("pk").first().pk
    clinic = Client.objects.get(account_number="EXCAH").pk
    accession = Accession.objects.filter(status="received").order_by("number").first().pk
    specimen = Specimen.objects.get(decision=Decision.PENDING).pk
    from billing_examples import billing_examples
    from portal_invoice_examples import portal_invoice_examples
    from referral_examples import referral_examples

    price_list, bill, line = billing_examples()
    example = portal_invoice_examples(demo.password)
    laboratory, unshipped, received = referral_examples()
    order = (
        OrderedTest.objects.filter(status="ordered", referral_history__isnull=True)
        .order_by("pk")
        .first()
    )
    derived = Specimen.objects.filter(parent__isnull=False).first()
    orderable = order.specimen_id
    worklist_section = Section.objects.get(code="CLINPATH").pk
    rejection_reason = RejectionReason.objects.order_by("label").first().pk
    species = Species.objects.order_by("common_name").first().pk
    section = Section.objects.order_by("name").first().pk
    specimen_type = SpecimenType.objects.order_by("name").first().pk
    unit = Unit.objects.order_by("symbol").first().pk
    animal = Animal.objects.filter(identifiers__isnull=False).order_by("number").first()
    group = AnimalGroup.objects.first().pk
    identifier = animal.identifiers.order_by("pk").first().pk
    test = Test.objects.get(code="CBC")
    component = test.components.order_by("order").first().pk
    choice_list = ChoiceList.objects.order_by("name").first().pk
    catalog_panel = Panel.objects.get(code="LIVER").pk
    code_map = CodeMap.objects.order_by("pk").first().pk
    interval = ReferenceInterval.objects.order_by("pk").first().pk
    holiday = Holiday.objects.order_by("pk").first().pk
    species_dog = Species.objects.get(code="DOG").pk
    from method_fixtures import seeded_method_pages

    from holds.tests.examples import example_hold

    methods = seeded_method_pages()
    from reports.models import ReportVersion

    hold = example_hold()
    report_version = ReportVersion.objects.order_by("pk").first().pk
    from conditions.models import Condition, Match

    condition = Condition.objects.get(code="DEMO-A")
    waiting = Match.objects.filter(code="DEMO-A", entries__isnull=True).first()
    recorded = Match.objects.get(code="DEMO-B", entries__isnull=False)
    unreleased = Accession.objects.get(client_reference="CAH-8821").pk
    portal_accession = Accession.objects.get(client_reference="CAH-8904").pk
    from external_ids.models import ExternalIdentifier, ExternalSystem

    ext_identifier = ExternalIdentifier.objects.get(value="V-20944")
    ext_accession = ext_identifier.accession_id
    ext_ended = ExternalIdentifier.objects.exclude(ended_at=None).get().pk
    ext_specimen = ExternalIdentifier.objects.get(value="RL-778120", ended_at=None).specimen_id
    ext_animal = ExternalIdentifier.objects.get(value="P-4471").animal_id
    ext_system = ExternalSystem.objects.get(code="CAH-VISIT").pk
    ext_retired = ExternalSystem.objects.get(is_active=False).pk
    page.set_viewport_size(phone)
    problems = []
    for url in ANONYMOUS:
        page.goto(url)
        check(page, url, problems)

    sign_in(page, "demo_admin", demo.password)
    for url in STAFF:
        page.goto(
            url.format(
                clinic=clinic,
                authorization=authorization,
                species=species,
                section=section,
                specimen_type=specimen_type,
                unit=unit,
                animal=animal.pk,
                group=group,
                identifier=identifier,
                test=test.pk,
                catalog_panel=catalog_panel,
                component=component,
                choice_list=choice_list,
                accession=accession,
                code_map=code_map,
                interval=interval,
                holiday=holiday,
                species_dog=species_dog,
                specimen=specimen,
                rejection_reason=rejection_reason,
                order=order.pk,
                unshipped=unshipped,
                received=received,
                laboratory=laboratory,
                price_list=price_list,
                bill=bill,
                line=line,
                invoice=example.invoice.pk,
                note=example.note.pk,
                invoice_preview=example.preview_url,
                method=methods.approved,
                method_development=methods.development,
                evidence=methods.evidence,
                file=methods.file,
                orderable=orderable,
                derived_accession=derived.accession_id,
                derived=derived.pk,
                derived_parent=derived.parent_id,
                worklist_section=worklist_section,
                ext_identifier=ext_identifier.pk,
                ext_accession=ext_accession,
                ext_ended=ext_ended,
                ext_specimen=ext_specimen,
                ext_animal=ext_animal,
                ext_system=ext_system,
                ext_retired=ext_retired,
                report_version=report_version,
                condition=condition.pk,
                condition_component=condition.component_id,
                waiting=waiting.pk,
                recorded=recorded.pk,
                hold=hold.pk,
            )
        )
        check(page, url, problems)

    # Surfaces that open over a page: the navigation drawer, page help and a form dialog.
    page.goto("/clients/")
    page.get_by_role("navigation", name="Quick actions").get_by_role("button", name="Menu").click()
    page.locator("#vr-nav.show").wait_for()
    check(page, "navigation drawer", problems)
    page.keyboard.press("Escape")
    page.locator("#vr-nav.show").wait_for(state="detached")
    page.locator("[data-vr-documentation-toggle]").first.click()
    page.locator("#vr-documentation").wait_for()
    check(page, "page help", problems)
    page.get_by_role("button", name="Close documentation").click()
    page.goto(f"/clients/{clinic}/")
    page.get_by_role("link", name="Edit organization").click()
    page.get_by_role("dialog").get_by_role("button", name="Save changes").wait_for()
    check(page, "form dialog", problems)
    # The identifiers panel's row menu, and its forms as dialogs.
    page.goto(f"/accessions/{ext_accession}/")
    panel = page.get_by_role("region", name="External identifiers", exact=True)
    panel.get_by_role("button", name="External identifier actions", exact=True).first.click()
    page.locator(".dropdown-menu.show").wait_for()
    check(page, "identifier row actions", problems)
    page.locator(".dropdown-menu.show").get_by_role(
        "link", name=re.compile("^Correct external identifier ")
    ).click()
    page.get_by_role("dialog").get_by_role("button", name="Correct external identifier").wait_for()
    check(page, "correct identifier dialog", problems)

    page.context.clear_cookies()
    sign_in(page, "demo_pathologist", demo.password)
    for url in RELEASERS:
        response = page.goto(url.format(unreleased=unreleased))
        assert response.status == 200, url
        check(page, f"{url} as demo_pathologist", problems)

    for username, urls in PORTAL.items():
        page.context.clear_cookies()
        sign_in(page, username, demo.password)
        for url in urls:
            page.goto(url.format(portal_accession=portal_accession))
            check(page, f"{url} as {username}", problems)
        check_portal_bar(page, f"{username}", problems)

    assert not problems, "\n".join(problems)


# Every list page of the frame (one with a filter toolbar). Add a list here when you add one.
LISTS = [
    "/authorizations/",
    "/holds/",
    "/holds/affected/",
    "/reports/deliveries/",
    "/submissions/",
    "/portal/invoices/",
    "/billing/invoices/",
    "/billing/charges/",
    "/billing/prices/",
    "/referrals/",
    "/referrals/laboratories/",
    "/imports/mappings/",
    # Demonstration releases never enter the outbox. test_export_outbox exercises
    # populated dispatches on its own synthetic laboratory.
    "/lab/export-outbox/targets/",
    "/methods/",
    "/clients/",
    "/conditions/",
    "/conditions/list/",
    "/conditions/list/new/",
    "/lab/announcements/",
    "/species/",
    "/sections/",
    "/specimen-types/",
    "/units/",
    "/animals/",
    "/animals/groups/",
    "/tests/",
    "/panels/",
    "/choice-lists/",
    "/accessions/",
    "/accessions/specimens/",
    "/code-maps/",
    "/intervals/",
    "/accessions/rejection-reasons/",
    "/accessions/worklists/{worklist_section}/",
    "/external-identifiers/systems/",
    "/turnaround/",
    "/retention/",
    "/retention/classes/",
    "/results/worklists/{worklist_section}/",
    "/results/pathology/",
    "/results/returned/",
    "/results/critical/",
    "/results/snippets/",
]
THUMBBAR = 64  # the phone bottom bar, --vr-thumbbar-height
SHEET = "Filter and sort"


def filter_button(page: Page):
    return page.get_by_role("button", name=re.compile(rf"^{SHEET}"))


def open_filter_sheet(page: Page):
    filter_button(page).click()
    sheet = page.get_by_role("dialog", name=SHEET)
    expect(sheet).to_be_visible()
    expect(sheet).not_to_have_class(re.compile(r"\bshowing\b"))  # opened; focus has moved in
    expect(sheet).to_be_focused()
    return sheet


def post_announcement():
    """A row for the announcements list (the demo laboratory posts none)."""
    from django.utils import timezone

    from accounts.models import User
    from core.announcements import save_announcement
    from core.models import Announcement

    save_announcement(
        actor=User.objects.get(username="demo_admin"),
        instance=Announcement(
            title="Synthetic maintenance notice",
            body="The portal restarts on Sunday.",
            show_to_staff=True,
            starts_at=timezone.now(),
        ),
    )


@pytest.mark.parametrize("phone", PHONES, ids=lambda size: f"{size['width']}px")
def test_review_pages_fit_a_phone_with_44px_targets(page: Page, demo: Lab, phone):
    """The review queue and an order's review page (for a reviewer; others are refused)."""
    from accessions.order_models import OrderedTest

    order = OrderedTest.objects.get(status="complete", test__code="HW-AG")
    page.set_viewport_size(phone)
    sign_in(page, "demo_pathologist", demo.password)
    problems = []
    for url in (
        "/results/review/",
        "/results/review/?reviewer=any",
        f"/results/orders/{order.pk}/review/",
    ):
        page.goto(url)
        expect(page.locator("table.vr-table tbody tr").first).to_be_visible()
        check(page, url, problems)
    page.goto(f"/results/orders/{order.pk}/review/")
    page.get_by_label("Return them to the entrant", exact=True).check()
    page.get_by_role("button", name="Save review", exact=True).click()
    expect(page.get_by_text("Say why the order is returned to the entrant.").first).to_be_visible()
    check(page, "refused review", problems)
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("phone", PHONES, ids=lambda size: f"{size['width']}px")
def test_list_rows_come_first_behind_one_filter_and_sort_button(page: Page, demo: Lab, phone):
    """Owner requirement: on a phone the rows come first. The toolbar and the sort row collapse
    behind one "Filter and sort" button that opens a bottom sheet holding the whole toolbar and
    the sort links."""
    from billing_examples import billing_examples
    from portal_invoice_examples import portal_invoice_examples

    from holds.tests.examples import example_hold
    from reports.tests.delivery_examples import pending_delivery

    billing_examples()
    portal_invoice_examples(demo.password)
    post_announcement()
    pending_delivery()
    example_hold()
    page.set_viewport_size(phone)
    signed_in = None
    problems = []
    from catalog.models import Section

    worklist_section = Section.objects.get(code="CLINPATH").pk
    for url in LISTS:
        url = url.format(worklist_section=worklist_section)
        account = "demo_client_invoices" if url == "/portal/invoices/" else "demo_admin"
        if account != signed_in:
            page.context.clear_cookies()
            sign_in(page, account, demo.password)
            signed_in = account
        page.goto(url)
        row = page.locator("table.vr-table tbody tr").first
        expect(row).to_be_visible()
        # The first row starts in the first screen, above the thumb bar, with its title showing.
        top = row.bounding_box()["y"]
        if top > phone["height"] - THUMBBAR - 80:
            problems.append(f"{url}: first row starts at {top:.0f}px of {phone['height']}px")
        check(page, url, problems)

        button = filter_button(page)
        expect(button).to_be_visible()
        expect(button).to_have_attribute("aria-expanded", "false")
        assert button.bounding_box()["height"] >= 44, url
        # The toolbar, its search box and the table's own sort chips are out of the way.
        expect(grid_search(page, re.compile("^Filter"))).to_be_hidden()
        # The head holds the sort chips, which the sheet copies.
        expect(page.locator("table.vr-table > thead")).to_be_hidden()
        summary = page.locator(".vr-filter-summary")
        expect(summary).to_contain_text("No filters")

        sheet = open_filter_sheet(page)
        expect(button).to_have_attribute("aria-expanded", "true")
        expect(sheet.get_by_role("button", name="Apply")).to_be_visible()
        box = sheet.bounding_box()
        assert box["y"] >= phone["height"] * 0.1, f"{url}: sheet taller than 85% of the screen"
        assert box["y"] + box["height"] >= phone["height"] - 1, f"{url}: sheet not at the bottom"
        check(page, f"{url} filter sheet", problems)
        expect(sheet.get_by_role("searchbox")).to_be_visible()
        expect(sheet.get_by_role("heading", name="Sort by")).to_be_visible()

        # Choosing a sort reloads the list sorted, and the summary says so.
        chips = sheet.locator(".vr-sort-chips a")
        assert chips.count() >= 2, url
        chip = sheet.locator(".vr-sort-chips a:not([aria-current])").first
        label = chip.inner_text().strip()
        chip.click()
        expect(page).to_have_url(re.compile(r"[?&]sort="))
        expect(page.locator(".vr-filter-summary")).to_contain_text(f"Sorted by {label}")
        expect(page.locator(".vr-filter-summary")).to_contain_text("No filters")
        sheet = open_filter_sheet(page)
        expect(sheet.locator(".vr-sort-chips a[aria-current]")).to_have_text(re.compile(label))

        # Close returns focus to the button, by the Close button and by Escape.
        sheet.get_by_role("button", name=f"Close {SHEET}").click()
        expect(sheet).to_be_hidden()
        expect(filter_button(page)).to_be_focused()
        expect(filter_button(page)).to_have_attribute("aria-expanded", "false")
        open_filter_sheet(page)
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog", name=SHEET)).to_be_hidden()
        expect(filter_button(page)).to_be_focused()
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("phone", PHONES, ids=lambda size: f"{size['width']}px")
def test_filter_summary_and_count_follow_the_active_filters(page: Page, demo: Lab, phone):
    page.set_viewport_size(phone)
    sign_in(page, "demo_admin", demo.password)
    page.goto("/clients/?active=yes&contacts=none")
    button = filter_button(page)
    expect(button).to_contain_text("2 active")
    summary = page.locator(".vr-filter-summary")
    expect(summary).to_contain_text("Status: Active")
    # The chips row gives way to the summary; the sheet keeps Clear all.
    expect(page.locator(".vr-chips")).to_be_hidden()
    sheet = open_filter_sheet(page)
    sheet.get_by_role("link", name="Clear all").click()
    expect(page).to_have_url(re.compile(r"/clients/$"))
    expect(page.locator(".vr-filter-summary")).to_contain_text("No filters")
    # One line, cut with an ellipsis rather than wrapping.
    height = page.locator(".vr-filter-summary").bounding_box()["height"]
    assert height < 30, height


def colour(page: Page, selector: str, prop: str) -> tuple:
    value = page.locator(selector).first.evaluate("(el, prop) => getComputedStyle(el)[prop]", prop)
    return tuple(int(part) for part in re.findall(r"\d+", value)[:3])


def test_filter_sheet_in_every_view(page: Page, demo: Lab, view: View):
    """The journey in {desktop 1366, phone 390} x {light, dark}: on a desktop the toolbar is
    inline as ever and no sheet is offered; on a phone the sheet opens and stays legible."""
    sign_in(page, "demo_admin", demo.password)
    page.goto("/clients/")
    search = grid_search(page, re.compile("^Filter"))
    if not view.phone:
        expect(search).to_be_visible()
        expect(filter_button(page)).to_be_hidden()
        expect(page.locator(".vr-grid-sheet .vr-sheet-header")).to_be_hidden()
        expect(page.locator("table.vr-table > thead")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
        return
    sheet = open_filter_sheet(page)
    expect(sheet.get_by_role("searchbox")).to_be_visible()
    sheet_bg = colour(page, ".vr-grid-sheet", "backgroundColor")
    for selector, background in (
        (".vr-sheet-title", sheet_bg),
        (".vr-sheet-section-title", sheet_bg),
        (
            ".vr-sort-chips a:not([aria-current])",
            colour(page, ".vr-sort-chips a:not([aria-current])", "backgroundColor"),
        ),
        (
            ".vr-sort-chips a[aria-current]",
            colour(page, ".vr-sort-chips a[aria-current]", "backgroundColor"),
        ),
    ):
        ratio = contrast_ratio(colour(page, selector, "color"), background)
        assert ratio >= 4.5, f"{view.theme}: {selector} {ratio:.2f}:1"
    sheet.get_by_role("button", name=f"Close {SHEET}").click()
    page.goto("/clients/?active=yes&contacts=none")
    summary = contrast_ratio(
        colour(page, ".vr-filter-summary", "color"),
        colour(page, ".vr-table-card", "backgroundColor"),
    )
    assert summary >= 4.5, f"{view.theme}: filter summary {summary:.2f}:1"
    badge = contrast_ratio(
        colour(page, ".vr-filter-count", "color"),
        colour(page, ".vr-filter-count", "backgroundColor"),
    )
    assert badge >= 4.5, f"{view.theme}: count badge {badge:.2f}:1"
