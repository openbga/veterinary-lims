"""The run pages, the entry grid, the run sheet and who may use them."""

import csv
import io

import pytest
from django.urls import reverse

from catalog.revisions import revision_components
from core.models import AccessRecord
from results.models import Result
from results.tests.test_calculations import calculated  # noqa: F401  the fixture
from runs.models import Layout, Position, Run

from .conftest import add_ctrl, new_run

pytestmark = pytest.mark.django_db


def line(order, code):
    return next(c for c in revision_components(order.test_revision) if c.code == code)


def test_staff_read_runs_and_only_entrants_see_the_changes(client, make_user, tech, order, panel):
    run = new_run(tech, panel, layout=Layout.PLATE_96)
    desk = make_user("desk", "client_services")
    client.force_login(desk)
    listed = client.get(reverse("runs:list"))
    assert listed.status_code == 200
    assert [row.number for row in listed.context["page_obj"]] == [run.number]
    page = client.get(reverse("runs:detail", args=[run.pk]))
    assert page.status_code == 200
    assert reverse("runs:add-orders", args=[run.pk]) not in page.content.decode()
    assert page.context["plate"][0][0] == "A"
    assert page.context["plate"][0][1][0].order.pk == order.pk
    for name in ("runs:add-orders", "runs:add-control"):
        assert client.get(reverse(name, args=[run.pk])).status_code == 403
    assert client.get(reverse("runs:create")).status_code == 403
    position = Position.objects.get(run=run)
    assert client.get(reverse("runs:remove", args=[run.pk, position.pk])).status_code == 403
    alb = line(order, "ALB")
    enter_url = reverse("runs:enter", args=[run.pk, order.test_revision_id, alb.component_id])
    assert client.get(enter_url).status_code == 403


def test_a_run_is_set_up_through_the_form(client, tech, order, panel):
    client.force_login(tech)
    assert client.get(reverse("runs:create")).status_code == 200
    response = client.post(
        reverse("runs:create"),
        {
            "test": panel.pk,
            "set_up_on": "2026-12-17",
            "instrument": "Example analyser 2",
            "operator": tech.pk,
            "layout": Layout.PLATE_96,
            "gather": "on",
        },
    )
    run = Run.objects.get()
    assert response.status_code == 302 and response.url == reverse("runs:detail", args=[run.pk])
    assert Position.objects.get(run=run).order_id == order.pk


def test_orders_controls_and_removal_through_the_forms(client, tech, order, more_orders, panel):
    run = new_run(tech, panel, gather=False)
    other = more_orders(1)[0]
    client.force_login(tech)
    page = client.get(reverse("runs:add-orders", args=[run.pk]))
    assert {pk for pk, _ in page.context["form"].fields["orders"].choices} == {order.pk, other.pk}
    response = client.post(
        reverse("runs:add-orders", args=[run.pk]), {"expected_revision": 1, "orders": [other.pk]}
    )
    assert response.status_code == 302
    stale = client.post(
        reverse("runs:add-control", args=[run.pk]), {"expected_revision": 1, "label": "Blank"}
    )
    assert stale.status_code == 200 and "This run changed" in stale.content.decode()
    client.post(
        reverse("runs:add-control", args=[run.pk]),
        {"expected_revision": 2, "label": "Blank", "place": "5"},
    )
    position = Position.objects.get(run=run, control="Blank")
    assert position.number == 5
    response = client.post(
        reverse("runs:remove", args=[run.pk, position.pk]),
        {"expected_revision": 3, "reason": "Control set up on the wrong run."},
    )
    assert response.status_code == 302
    page = client.get(reverse("runs:detail", args=[run.pk]))
    assert [row.pk for row in page.context["removed"]] == [position.pk]
    assert [entry["title"] for entry in page.context["history"]] == [
        "Run set up",
        "Orders added",
        "Control added",
        "Removed from the run",
    ]


def test_results_are_entered_down_the_run(client, tech, order, more_orders, panel):
    other = more_orders(1)[0]
    run = new_run(tech, panel)
    client.force_login(tech)
    page = client.get(reverse("runs:detail", args=[run.pk]))
    columns = page.context["columns"]
    assert [(c[1].code, c[2]) for c in columns][:2] == [("ALB", 2), ("GLU", 2)]
    alb = line(order, "ALB")
    url = reverse("runs:enter", args=[run.pk, order.test_revision_id, alb.component_id])
    drawn = client.get(url)
    assert drawn.status_code == 200
    form = drawn.context["form"]
    names = list(form.names)
    assert [r["cell"].reference for r in form.rows] == ["1", "2"]
    token = form.initial["shown"]
    response = client.post(url, {"shown": token, names[0]: "31.5", names[1]: "28.0"})
    assert response.status_code == 302
    saved = dict(
        Result.objects.filter(component_id=alb.component_id).values_list("order_id", "value_text")
    )
    assert saved == {order.pk: "31.5", other.pk: "28.0"}
    # The page drawn before the save is stale now: nothing more is saved from it.
    again = client.post(url, {"shown": token, names[0]: "1.0"})
    assert again.status_code == 200
    assert Result.objects.filter(component_id=alb.component_id).count() == 2


def test_the_run_sheet_downloads_as_csv_and_pdf(client, make_user, tech, order, panel):
    run = new_run(tech, panel, layout=Layout.PLATE_96)
    add_ctrl(tech, run, "=Positive control", "H12")
    desk = make_user("desk", "client_services")
    client.force_login(desk)
    response = client.get(reverse("runs:sheet-csv", args=[run.pk]))
    assert response.status_code == 200
    assert response["Content-Disposition"] == f'attachment; filename="{run.number}.csv"'
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert [(r["position"], r["well"], r["kind"]) for r in rows] == [
        ("1", "A1", "order"),
        ("96", "H12", "control"),
    ]
    assert rows[0]["accession"] == order.accession.number
    assert rows[1]["control"] == "'=Positive control"
    pdf = client.get(reverse("runs:sheet-pdf", args=[run.pk]))
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
    assert AccessRecord.objects.filter(object_id=str(run.pk), kind="file").count() == 2


def test_a_portal_account_reads_no_run(client, make_user, clinic, tech, order, panel):
    run = new_run(tech, panel)
    portal = make_user("portal", client=clinic)
    client.force_login(portal)
    for name, args in (
        ("runs:list", []),
        ("runs:detail", [run.pk]),
        ("runs:sheet-csv", [run.pk]),
        ("runs:sheet-pdf", [run.pk]),
        ("runs:create", []),
    ):
        assert client.get(reverse(name, args=args)).status_code in (403, 404), name


def test_calculated_lines_are_not_offered_on_the_run(client, tech, calculated):  # noqa: F811
    run = new_run(tech, calculated.test)
    client.force_login(tech)
    page = client.get(reverse("runs:detail", args=[run.pk]))
    assert {c[1].code for c in page.context["columns"]} == {"A", "B"}
    ratio = line(calculated, "R")
    url = reverse("runs:enter", args=[run.pk, calculated.test_revision_id, ratio.component_id])
    assert client.get(url).status_code == 404


def test_a_column_drawn_before_a_cancellation_saves_nothing(
    client, sup, tech, order, more_orders, panel
):
    from accessions.tests.order_fixtures import cancel

    other = more_orders(1)[0]
    run = new_run(tech, panel)
    client.force_login(tech)
    alb = line(order, "ALB")
    url = reverse("runs:enter", args=[run.pk, order.test_revision_id, alb.component_id])
    form = client.get(url).context["form"]
    names = list(form.names)
    cancel(sup, other)
    response = client.post(url, {"shown": form.initial["shown"], names[0]: "31.5"})
    assert response.status_code == 200
    assert "This column changed" in response.content.decode()
    assert not Result.objects.filter(component_id=alb.component_id).exists()
