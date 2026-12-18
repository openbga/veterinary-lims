"""A technologist sets up a plate run, adds a control, prints the run sheet and enters results
down the run, and accepts a run someone else operated once its control values are within range,
in the real form dialogs, on a phone and a desktop in both themes."""

import csv
import io
import re

import pytest
from django.urls import reverse
from helpers import field, pick
from playwright.sync_api import Page, expect

from catalog.models import ResultKind
from catalog.revisions import revision_components
from results.models import Result
from runs.models import ControlReading, Decision, Position, Run
from runs.seed import CHEMISTRY_INSTRUMENT, INSTRUMENT

pytestmark = pytest.mark.django_db(transaction=True)


def fits(page, view):
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)


def test_set_up_a_plate_run_add_a_control_print_and_enter(page: Page, sign_in_as, view):
    sign_in_as("technologist")
    seeded = Run.objects.get(instrument=INSTRUMENT)
    existing = list(Run.objects.values_list("pk", flat=True))
    order = Position.objects.get(run=seeded, order__isnull=False).order
    page.goto(reverse("runs:list"))
    expect(page.locator("h1")).to_have_text("Runs")
    fits(page, view)

    # A new, empty run of the same test, through the form dialog.
    page.get_by_role("link", name="New run", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    pick(field(dialog, "Test"), label=seeded.test.name)
    field(dialog, "Instrument").fill("Example analyser 7")
    pick(field(dialog, "Layout"), label="96-well plate (8 × 12)")
    dialog.get_by_role("button", name="Set up run", exact=True).click()
    expect(dialog).to_be_hidden()
    created = Run.objects.exclude(pk__in=existing).get()
    expect(page).to_have_url(re.compile(re.escape(reverse("runs:detail", args=[created.pk]))))
    expect(page.get_by_text("Nothing on this run", exact=True)).to_be_visible()
    fits(page, view)

    # The seeded run: a control in a chosen well, then the plate shows it.
    page.goto(reverse("runs:detail", args=[seeded.pk]))
    page.get_by_role("link", name="Add control", exact=True).click()
    expect(dialog).to_be_visible()
    field(dialog, "Control").fill("Calibrator")
    field(dialog, "Well").fill("Z1")
    dialog.get_by_role("button", name="Add control", exact=True).click()
    expect(field(dialog, "Well")).to_have_attribute("aria-invalid", "true")
    expect(field(dialog, "Control")).to_have_value("Calibrator")
    field(dialog, "Well").fill("A12")
    dialog.get_by_role("button", name="Add control", exact=True).click()
    expect(dialog).to_be_hidden()
    plate = page.get_by_role("table", name="Plate wells, filled down each column")
    expect(plate).to_contain_text("Calibrator")
    expect(plate).to_contain_text(order.specimen.display_code)
    assert Position.objects.get(run=seeded, control="Calibrator").number == 89
    fits(page, view)

    # The run sheet as CSV lists the positions in order.
    page.get_by_role("button", name="Run sheet", exact=True).click()
    with page.expect_download() as caught:
        page.get_by_role("link", name="Run sheet CSV", exact=True).click()
    rows = list(csv.DictReader(io.StringIO(caught.value.path().read_text("utf-8-sig"))))
    assert [(r["position"], r["well"]) for r in rows] == [
        ("1", "A1"),
        ("89", "A12"),
        ("95", "G12"),
        ("96", "H12"),
    ]

    # Results down the run for the order's text line.
    text = next(c for c in revision_components(order.test_revision) if c.kind == ResultKind.TEXT)
    lines = page.get_by_role("table", name="Lines with empty cells")
    lines.get_by_role(
        "link", name=re.compile(rf"Enter results\s*: {re.escape(text.name)},")
    ).click()
    expect(dialog.locator("#vr-form-title")).to_have_text("Enter results by line")
    cells = dialog.locator("[name^=result-]")
    expect(cells).to_have_count(1)
    before = Result.objects.filter(order=order).count()
    cells.first.fill("Synthetic note: clear band.")
    dialog.get_by_role("button", name="Save results", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Saved 1 result.", exact=True)).to_be_visible()
    assert Result.objects.filter(order=order).count() == before + 1
    fits(page, view)
    assert page.console_errors == []


def test_accept_a_run_another_person_operated(page: Page, sign_in_as, view):
    sign_in_as("technologist")
    run = Run.objects.get(instrument=CHEMISTRY_INSTRUMENT)
    page.goto(reverse("dashboard"))
    page.get_by_role("link", name=re.compile("Runs waiting for acceptance")).first.click()
    expect(page.get_by_role("link", name=run.number, exact=True)).to_be_visible()
    page.get_by_role("link", name=run.number, exact=True).click()
    controls = page.get_by_role("table", name="Control values")
    expect(controls).to_contain_text("Within range")
    fits(page, view)

    # Correct one control value with a reason, in the dialog.
    page.get_by_role("link", name="Record control values", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    first = dialog.get_by_role("textbox", name=re.compile("^Glucose on "))
    first.fill("111")
    dialog.get_by_role("button", name="Save control values", exact=True).click()
    expect(dialog.get_by_role("textbox", name="Reason")).to_have_attribute("aria-invalid", "true")
    dialog.get_by_role("textbox", name="Reason").fill("Read again from the analyser print.")
    dialog.get_by_role("button", name="Save control values", exact=True).click()
    expect(dialog).to_be_hidden()
    assert ControlReading.objects.filter(position__run=run, number=2).count() == 1

    # Accept the run.
    page.get_by_role("link", name="Accept or reject run", exact=True).click()
    expect(dialog).to_be_visible()
    dialog.get_by_label("Accept the run: its results go on to review").check()
    dialog.get_by_role("button", name="Record decision", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_text("Decision recorded.", exact=True)).to_be_visible()
    assert Run.objects.get(pk=run.pk).decision == Decision.ACCEPTED
    expect(page.get_by_role("link", name="Record control values")).to_have_count(0)
    fits(page, view)
    assert page.console_errors == []
