"""A technologist imports a plate reader's file onto the demonstration run with its saved mapping:
the preview names each refused row, the import sets the rest, and the order shows the file and row
each value came from. In the real form dialog, on a phone and a desktop in both themes."""

import re

import pytest
from django.urls import reverse
from playwright.sync_api import Page, expect

from imports.models import ImportedValue, Mapping, ResultFile
from results.models import Result
from runs.models import Position, Run

pytestmark = pytest.mark.django_db(transaction=True)


def fits(page, view):
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)


def test_import_a_plate_file_onto_the_run(page: Page, sign_in_as, view):
    sign_in_as("technologist")
    # The run the demonstration's mapping was seeded for (imports/seed.py: the first run).
    run = Run.objects.filter(test__in=Mapping.objects.values("test")).order_by("pk").first()
    order = Position.objects.get(run=run, order__isnull=False).order
    data = (
        b"Well,BVDV,BVDV-NOTE\r\n"
        b"A1,Not detected,Synthetic note: clear band.\r\n"
        b"G12,Detected,\r\n"
        b"C5,Detected,\r\n"
    )

    page.goto(reverse("runs:detail", args=[run.pk]))
    files = page.get_by_role("region", name="Result files")
    expect(files.get_by_text("No result files", exact=True)).to_be_visible()
    files.get_by_role("link", name="Import result file", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog.locator("#vr-form-title")).to_have_text("Import result file")
    dialog.locator("input[type=file]").set_input_files(
        files=[{"name": "plate.csv", "mimeType": "text/csv", "buffer": data}]
    )
    dialog.get_by_role("button", name="Preview", exact=True).click()
    expect(dialog.get_by_text("Ready to import", exact=True)).to_be_visible()
    expect(
        dialog.get_by_text("A control is at G12. Control values are not imported.")
    ).to_be_visible()
    expect(dialog.get_by_text("Nothing is at C5 on this run.")).to_be_visible()
    assert not Result.objects.filter(order=order).exists()  # the preview saved nothing

    dialog.get_by_role("button", name="Import results", exact=True).click()
    expect(page.get_by_text("Imported 2 results.", exact=True)).to_be_visible()
    result_file = ResultFile.objects.get()
    expect(page).to_have_url(re.compile(re.escape(reverse("imports:file", args=[result_file.pk]))))
    expect(page.get_by_text(result_file.sha256, exact=True)).to_be_visible()
    assert ImportedValue.objects.filter(file=result_file).count() == 2
    fits(page, view)

    page.goto(reverse("results:order", args=[order.pk]))
    expect(page.get_by_role("link", name="From plate.csv, row 2")).to_have_count(2)
    fits(page, view)
    assert page.console_errors == []
