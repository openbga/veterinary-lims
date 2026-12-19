"""The mapping pages, the import page, the file page and who may use them."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core.models import AccessRecord
from imports.models import Mapping, ResultFile
from imports.services import mappable_components
from results.models import Result

from .conftest import csv_bytes, imported, mapping_for

pytestmark = pytest.mark.django_db

HEADER = ("Well", "Albumin", "Glucose", "Heartworm", "Note")


def test_staff_read_mappings_and_only_keepers_change_them(client, make_user, sup, panel):
    desk = make_user("desk", "client_services")
    client.force_login(desk)
    assert client.get(reverse("imports:mappings")).status_code == 200
    # Without a mapping, only a keeper has a page to open for the test.
    assert client.get(reverse("imports:mapping", args=[panel.pk])).status_code == 404
    mapping_for(sup, panel)
    listed = client.get(reverse("imports:mappings"))
    assert [test.pk for test in listed.context["page_obj"]] == [panel.pk]
    page = client.get(reverse("imports:mapping", args=[panel.pk]))
    assert page.status_code == 200
    assert reverse("imports:mapping-edit", args=[panel.pk]) not in page.content.decode()
    assert client.get(reverse("imports:mapping-edit", args=[panel.pk])).status_code == 403
    assert client.get(reverse("imports:mapping-new")).status_code == 403


def test_a_keeper_saves_a_mapping_through_the_form(client, sup, panel):
    client.force_login(sup)
    chosen = client.post(reverse("imports:mapping-new"), {"test": panel.pk})
    assert chosen.url == reverse("imports:mapping-edit", args=[panel.pk])
    form = client.get(chosen.url).context["form"]
    assert "reason" not in form.fields
    data = {
        "expected_version": 0,
        "separator": "comma",
        "decimal_mark": "point",
        "header_row": "1",
        "identifier_column": "Well",
        "identifies": "place",
        "shape": "wide",
        "line_column": "",
        "value_column": "",
    }
    for component in mappable_components(panel):
        data[f"line_{component.component_id}"] = component.code if component.code != "NOTE" else ""
    response = client.post(chosen.url, data)
    assert response.url == reverse("imports:mapping", args=[panel.pk])
    mapping = Mapping.objects.get()
    assert sorted(line.name for line in mapping.lines.all()) == ["ALB", "GLU", "HW", "RATIO"]
    # A change needs a reason; the page keeps what was typed and says so.
    data.update(expected_version=1, separator="semicolon")
    refused = client.post(chosen.url, data)
    assert refused.status_code == 200
    assert refused.context["form"].errors["reason"]
    assert Mapping.objects.count() == 1
    data["reason"] = "The reader exports with semicolons."
    client.post(chosen.url, data)
    page = client.get(reverse("imports:mapping", args=[panel.pk]))
    assert page.context["mapping"].version == 2
    assert [v.version for v in page.context["earlier"]] == [1]
    assert "The reader exports with semicolons." in page.content.decode()


def test_a_file_is_previewed_and_imported_through_the_page(
    client, sup, tech, order, plate_run, panel
):
    mapping_for(sup, panel)
    client.force_login(tech)
    url = reverse("imports:import", args=[plate_run.pk])
    assert client.get(url).status_code == 200
    data = csv_bytes(HEADER, ("A1", "31.5", "5.25", "Positive", ""), ("Z9", "1", "", "", ""))
    page = client.post(url, {"file": SimpleUploadedFile("plate.csv", data)})
    assert page.status_code == 200
    assert page.context["confirm"]
    content = page.content.decode()
    assert "Will set" in content and "Nothing is at Z9 on this run." in content
    assert not Result.objects.exists()
    form = page.context["form"]
    response = client.post(url, {name: form.initial[name] for name in ("payload", "name", "token")})
    result_file = ResultFile.objects.get()
    assert response.url == reverse("imports:file", args=[result_file.pk])
    assert Result.objects.filter(order=order).count() == 3
    detail = client.get(response.url)
    assert detail.status_code == 200
    assert len(detail.context["values"]) == 3
    # The same preview cannot be imported twice.
    again = client.post(url, {name: form.initial[name] for name in ("payload", "name", "token")})
    assert again.status_code == 200
    assert "changed since the preview" in again.content.decode()
    assert ResultFile.objects.count() == 1


def test_the_page_says_when_the_test_has_no_mapping(client, tech, sup, order, plate_run):
    client.force_login(tech)
    page = client.get(reverse("imports:import", args=[plate_run.pk]))
    assert "has no result file mapping" in page.content.decode()
    assert reverse("imports:mapping-edit", args=[plate_run.test_id]) not in page.content.decode()
    client.force_login(sup)
    page = client.get(reverse("imports:import", args=[plate_run.pk]))
    assert reverse("imports:mapping-edit", args=[plate_run.test_id]) in page.content.decode()


def test_only_entrants_open_the_import_page(client, make_user, sup, order, plate_run, panel):
    mapping_for(sup, panel)
    client.force_login(make_user("desk", "client_services"))
    url = reverse("imports:import", args=[plate_run.pk])
    assert client.get(url).status_code == 403
    data = csv_bytes(HEADER, ("A1", "31.5", "", "", ""))
    assert client.post(url, {"file": SimpleUploadedFile("plate.csv", data)}).status_code == 403
    assert not Result.objects.exists()


def test_the_run_order_and_file_pages_show_where_values_came_from(
    client, make_user, sup, tech, order, plate_run, panel
):
    mapping_for(sup, panel)
    data = csv_bytes(HEADER, ("A1", "31.5", "", "", ""))
    _, result_file = imported(tech, plate_run, data)
    desk = make_user("desk", "client_services")
    client.force_login(desk)
    run_page = client.get(reverse("runs:detail", args=[plate_run.pk]))
    assert [f.pk for f in run_page.context["result_files"]] == [result_file.pk]
    assert not run_page.context["can_import"]
    assert reverse("imports:import", args=[plate_run.pk]) not in run_page.content.decode()
    order_page = client.get(reverse("results:order", args=[order.pk]))
    rows = {row["line"].code: row["origin"] for row in order_page.context["rows"]}
    assert rows["ALB"] == ("From plate.csv, row 2", reverse("imports:file", args=[result_file.pk]))
    assert rows["GLU"] is None
    assert "From plate.csv, row 2" in order_page.content.decode()
    download = client.get(reverse("imports:file-download", args=[result_file.pk]))
    assert download.status_code == 200
    assert (
        b"".join(download.streaming_content if download.streaming else [download.content]) == data
    )
    assert AccessRecord.objects.filter(
        account=desk, kind="file", object_type="imports.resultfile", object_id=str(result_file.pk)
    ).exists()


def test_portal_accounts_open_nothing(client, sup, tech, order, plate_run, panel):
    from accounts.models import User

    mapping_for(sup, panel)
    _, result_file = imported(tech, plate_run, csv_bytes(HEADER, ("A1", "31.5", "", "", "")))
    portal = User.objects.create_user(
        "portal", "portal@example.invalid", "synthetic-pass-2026", client=order.accession.submitter
    )
    client.force_login(portal)
    for url in (
        reverse("imports:mappings"),
        reverse("imports:mapping", args=[panel.pk]),
        reverse("imports:file", args=[result_file.pk]),
        reverse("imports:file-download", args=[result_file.pk]),
        reverse("imports:import", args=[plate_run.pk]),
    ):
        assert client.get(url).status_code in (302, 403, 404), url


def test_a_file_name_with_surrounding_spaces_imports_at_the_first_attempt(
    client, sup, tech, order, plate_run, panel
):
    mapping_for(sup, panel)
    client.force_login(tech)
    url = reverse("imports:import", args=[plate_run.pk])
    data = csv_bytes(HEADER, ("A1", "31.5", "", "", ""))
    page = client.post(url, {"file": SimpleUploadedFile(" plate.csv ", data)})
    form = page.context["form"]
    response = client.post(url, {name: form.initial[name] for name in ("payload", "name", "token")})
    assert form.initial["name"] == " plate.csv "
    assert response.status_code == 302  # the name previewed is the name confirmed
    assert ResultFile.objects.get().original_name == "plate.csv"


def test_a_test_without_a_revision_is_not_offered_for_a_mapping(client, sup, panel):
    from catalog.models import Test

    # Inserted without a revision, as the catalog's rules still allow (never set back to none).
    draft = Test.objects.create(code="DRAFT", name="Synthetic draft panel", section=panel.section)
    client.force_login(sup)
    page = client.get(reverse("imports:mapping-new"))
    offered = [test.pk for test in page.context["form"].fields["test"].queryset]
    assert panel.pk in offered and draft.pk not in offered
    assert client.get(reverse("imports:mapping-edit", args=[draft.pk])).status_code == 404


def test_a_decided_run_offers_no_import_and_its_page_goes_back_to_the_run(
    client, sup, tech, second, order, plate_run, panel
):
    from runs.models import Decision
    from runs.services import DECIDED
    from runs.tests.conftest import decide

    mapping_for(sup, panel)
    url = reverse("imports:import", args=[plate_run.pk])
    client.force_login(tech)
    assert url in client.get(reverse("runs:detail", args=[plate_run.pk])).content.decode()
    upload = SimpleUploadedFile("plate.csv", csv_bytes(HEADER, ("A1", "31.5", "", "", "")))
    preview = client.post(url, {"file": upload})
    assert preview.context["confirm"]
    decide(second, plate_run, Decision.REJECTED, reason="Control failed.")
    # The preview open while the run was decided imports nothing and goes back to the run.
    response = client.post(url, preview.context["form"].initial)
    assert response.status_code == 302 and response.url == reverse(
        "runs:detail", args=[plate_run.pk]
    )
    run_page = client.get(response.url)
    page = run_page.content.decode()
    assert DECIDED in page and url not in page
    assert "no more files are imported onto it" in page
    assert client.get(url).status_code == 302
    assert not Result.objects.exists() and not ResultFile.objects.exists()
