"""A technologist imports a plate reader's file onto the demonstration run with its saved mapping:
the preview names each refused row, the import sets the rest, and the order shows the file and row
each value came from. In the real form dialog, on a phone and a desktop in both themes."""

import re

import pytest
from django.urls import reverse
from playwright.sync_api import Page, expect

from imports.models import ImportedValue, Mapping, ResultFile
from imports.services import mappable_components, save_mapping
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


def test_import_the_file_the_interface_engine_wrote(page: Page, sign_in_as, view):
    """The chemistry analyzer's file from docs/examples/interface-engine/, as OpenBGA Interface
    Engine wrote it, imported with the mapping docs/interface-engine.md gives onto a run holding
    the chemistry profile ordered on a new aliquot of the dog's serum."""
    from test_panels import aliquot_of_the_dog

    from accessions.days import laboratory_today
    from accessions.orders import order_tests
    from accounts.models import User
    from catalog.models import Test
    from imports.tests.engine_example import DOCUMENTED, EXAMPLE, SPECIMEN
    from runs.services import create_run

    chemistry = Test.objects.get(code="CHEM")
    tech = User.objects.get(username="demo_technologist")
    specimen = aliquot_of_the_dog()
    (order,) = order_tests(
        actor=User.objects.get(username="demo_client_services"),
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        tests=[chemistry.pk],
        revisions_shown={chemistry.pk: chemistry.current_revision.number},
    )
    run = create_run(
        actor=tech,
        test_id=chemistry.pk,
        set_up_on=laboratory_today(),
        instrument="Synthetic chemistry analyzer CHEM-1",
        operator_id=tech.pk,
        layout="list",
        gather=False,
        order_ids=[order.pk],
    )
    lines = {c.component_id: c.code for c in mappable_components(chemistry)}
    save_mapping(
        actor=User.objects.get(username="demo_supervisor"),
        test_id=chemistry.pk,
        expected_version=0,
        lines={pk: code for pk, code in lines.items() if code in ("GLU", "ALB")},
        **DOCUMENTED,
    )
    data = EXAMPLE.read_bytes().replace(SPECIMEN, specimen.code.encode())

    sign_in_as("technologist")
    page.goto(reverse("runs:detail", args=[run.pk]))
    page.get_by_role("region", name="Result files").get_by_role(
        "link", name="Import result file", exact=True
    ).click()
    dialog = page.locator("#vr-form-dialog")
    dialog.locator("input[type=file]").set_input_files(
        files=[{"name": EXAMPLE.name, "mimeType": "text/csv", "buffer": data}]
    )
    dialog.get_by_role("button", name="Preview", exact=True).click()
    expect(dialog.get_by_text("Ready to import", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Import results", exact=True).click()
    expect(page.get_by_text("Imported 2 results.", exact=True)).to_be_visible()
    assert {r.component.code: r.value_text for r in Result.objects.filter(order=order)} == {
        "GLU": "98",
        "ALB": "3.1",
    }
    fits(page, view)

    page.goto(reverse("results:order", args=[order.pk]))
    expect(page.get_by_role("link", name=f"From {EXAMPLE.name}, row 2")).to_be_visible()
    expect(page.get_by_role("link", name=f"From {EXAMPLE.name}, row 3")).to_be_visible()
    fits(page, view)
    assert page.console_errors == []
