"""Independent regression tests for a result-entry form through its rendered controls."""

from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import urlencode

import pytest
from django.core.exceptions import ValidationError
from django.db import connections, transaction
from django.test import Client
from django.urls import reverse

from accessions.tests.order_fixtures import place
from catalog.choice_lists import update_choice_value
from catalog.lab_tests import add_component
from catalog.models import ChoiceValue, Component, ResultKind
from catalog.services import update_unit
from results import services, views
from results.forms import parse_claim
from results.models import Result
from results.tests.conftest import claim_now, enter
from results.tests.test_views import lines_of

pytestmark = pytest.mark.django_db


class Controls(HTMLParser):
    """Read only values that an ordinary HTML form would submit."""

    def __init__(self, response):
        super().__init__()
        self.inputs = {}
        self.options = {}
        self.selected = {}
        self.select = None
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and "name" in attrs:
            self.inputs[attrs["name"]] = attrs.get("value", "")
        if tag == "select":
            self.select = attrs.get("name")
            if self.select:
                self.options[self.select] = []
        if tag == "option" and self.select:
            value = attrs.get("value")
            self.options[self.select].append(value)
            if "selected" in attrs:
                self.selected[self.select] = value

    def handle_endtag(self, tag):
        if tag == "select":
            self.select = None

    def claim(self):
        return {
            "shown": self.inputs["shown"],
            "expected_revision": self.inputs["expected_revision"],
        }


def field(order, code):
    return f"line-{lines_of(order)[code]}"


def change_unit(sup, grams):
    update_unit(
        actor=sup,
        unit_id=grams.pk,
        expected_revision=grams.revision,
        reason="Correct the synthetic unit label.",
        symbol="g/dL",
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("redraw", [False, True], ids=["initial", "refused"])
def test_rendered_options_unit_and_claim_share_one_snapshot(
    client, tech, sup, order, grams, value, monkeypatch, redraw
):
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    hw, alb, ratio = (field(order, code) for code in ("HW", "ALB", "RATIO"))
    pos = value("POS")
    original = Controls(client.get(url)).claim()
    calls = 0
    offered = views.offered_choice_values

    def edit_catalog():
        try:
            with transaction.atomic():
                update_choice_value(
                    actor=sup,
                    choice_value_id=pos.pk,
                    expected_revision=pos.revision,
                    reason="Clarify the synthetic label.",
                    label="Reactive",
                )
                change_unit(sup, grams)
        finally:
            connections.close_all()

    def offered_with_commit(*args, **kwargs):
        nonlocal calls
        values = list(offered(*args, **kwargs))
        calls += 1
        if calls == (2 if redraw else 1):
            # The choice rows have been fetched. The unit rows and hidden fields have not.
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(edit_catalog).result()
        return values

    monkeypatch.setattr(views, "offered_choice_values", offered_with_commit)
    if redraw:
        response = client.post(url, {**original, hw: pos.pk, alb: "2.1", ratio: "2.5"})
    else:
        response = client.get(url)
    assert response.status_code == 200 and calls == (2 if redraw else 1)
    controls = Controls(response)
    claim = parse_claim(controls.inputs["shown"])
    assert claim.units[grams.pk] == grams.revision
    assert claim.values[pos.pk] == pos.revision
    page = response.content.decode()
    assert "Positive</option>" in page and "Reactive</option>" not in page
    assert "g/L" in page and "g/dL" not in page
    if redraw:
        assert controls.selected[hw] == str(pos.pk)
        assert controls.inputs[alb] == "2.1" and controls.inputs[ratio] == "2.5"

    retry = client.post(url, {**controls.claim(), hw: pos.pk, alb: "2.1"})
    assert retry.status_code == 200
    assert services.CHOICE_CHANGED.format(label="Reactive") in retry.context["form"].errors[hw]
    assert services.UNIT_CHANGED.format(symbol="g/dL") in retry.context["form"].errors[alb]
    assert not Result.objects.filter(order=order).exists()


@pytest.mark.parametrize("saved", [False, True], ids=["retired-during-entry", "already-saved"])
def test_two_lines_sharing_a_list_each_keep_its_own_retired_selection(
    client, tech, sup, specimen, panel, posneg, value, saved
):
    add_component(
        actor=sup,
        test_id=panel.pk,
        code="CTRL",
        name="Control",
        kind=ResultKind.CHOICE,
        choice_list=posneg.pk,
        order=6,
    )
    order = place(tech, specimen, panel)[0]
    pos, neg = value("POS"), value("NEG")
    if saved:
        enter(tech, order, {"HW": pos.pk, "CTRL": neg.pk})
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    hw, control = (field(order, code) for code in ("HW", "CTRL"))
    claim = Controls(client.get(url)).claim()
    for choice in (pos, neg):
        update_choice_value(
            actor=sup,
            choice_value_id=choice.pk,
            expected_revision=choice.revision,
            reason="Retire the old wording.",
            is_active=False,
        )

    response = (
        client.get(url) if saved else client.post(url, {**claim, hw: pos.pk, control: neg.pk})
    )
    assert response.status_code == 200
    controls = Controls(response)
    actual = {
        name: (controls.selected.get(name), set(controls.options[name])) for name in (hw, control)
    }
    assert actual == {
        hw: (str(pos.pk), {"", str(pos.pk)}),
        control: (str(neg.pk), {"", str(neg.pk)}),
    }


def test_service_reports_stale_unit_when_a_different_line_is_invalid(tech, sup, order, grams):
    shown = claim_now(order)
    change_unit(sup, grams)
    with pytest.raises(ValidationError) as error:
        enter(tech, order, {"ALB": "3.1", "RATIO": "2.5"}, shown=shown)
    assert not Result.objects.filter(order=order).exists()
    assert error.value.message_dict == {
        field(order, "ALB"): [services.UNIT_CHANGED.format(symbol="g/dL")],
        field(order, "RATIO"): ["This line reports whole numbers: enter no decimal places."],
    }


def test_submitted_number_rechecks_its_unit_even_if_decimal_is_unchanged(
    client, tech, sup, order, grams
):
    enter(tech, order, {"ALB": "3.0"})
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    claim = Controls(client.get(url)).claim()
    change_unit(sup, grams)
    alb, note = (field(order, code) for code in ("ALB", "NOTE"))
    response = client.post(url, {**claim, alb: "3", note: "Review note."})
    committed = list(
        Result.objects.filter(order=order, component__code="NOTE").values_list(
            "value_text", flat=True
        )
    )
    assert (response.status_code, committed) == (200, [])
    assert services.UNIT_CHANGED.format(symbol="g/dL") in response.context["form"].errors[alb]


def test_form_refuses_a_component_from_another_test_alongside_a_valid_result(
    client, tech, order, chem
):
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = Controls(client.get(url)).claim()
    foreign = Component.objects.get(test=chem, code="NA")
    response = client.post(
        url, {**data, field(order, "NOTE"): "Expected line.", f"line-{foreign.pk}": "Other line."}
    )
    committed = list(
        Result.objects.filter(order=order).values_list("component__code", "value_text")
    )
    assert not committed, (response.status_code, committed)
    assert response.status_code in (200, 400, 422)


def test_every_offered_choice_can_be_saved_from_the_rendered_form(client, tech, order, posneg):
    # The catalog permits more than two thousand values. Give them distinct labels and a
    # deterministic print order. Select the last value directly from the rendered options.
    ChoiceValue.objects.bulk_create(
        [
            ChoiceValue(choice_list=posneg, code=f"Q{i}", label=f"Synthetic {i}", order=i + 3)
            for i in range(2000)
        ]
    )
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    drawn = Controls(client.get(url))
    hw = field(order, "HW")
    chosen = drawn.options[hw][-1]
    assert len(drawn.options[hw]) == 2003
    response = client.post(url, {**drawn.claim(), hw: chosen})
    assert response.status_code == 302, response.context["form"].errors
    assert Result.objects.get(order=order).choice_id == int(chosen)


def test_demo_result_identified_on_forms_panels_and_history(client, tech, order):
    enter(tech, order, {"ALB": "< 3.1", "NOTE": "Synthetic observation."}, demo=True)
    client.force_login(tech)
    for name in ("results:order", "results:enter", "results:complete", "accessions:order-detail"):
        response = client.get(reverse(name, args=[order.pk]))
        assert response.status_code == 200
        page = response.content.decode()
        for text in ("&lt; 3.1 g/L", "Synthetic observation."):
            assert f"{text} (demonstration value)" in page, (name, text)
    accession = client.get(reverse("accessions:detail", args=[order.accession_id]))
    assert "Demonstration values" in accession.content.decode()


def test_entry_uses_server_drawn_claim_and_requires_session_csrf_token(tech, order):
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    initial = Controls(client.get(url))
    drawn = Controls(client.get(url, {"shown": "from-a-link", "expected_revision": "99"}))
    assert drawn.claim() == initial.claim()
    data = {**drawn.claim(), field(order, "NOTE"): "Synthetic note."}
    assert client.post(url, data).status_code == 403
    assert not Result.objects.filter(order=order).exists()
    data["csrfmiddlewaretoken"] = drawn.inputs["csrfmiddlewaretoken"]
    assert client.post(url, data).status_code == 302
    assert Result.objects.get(order=order).value_text == "Synthetic note."


def test_a_large_frozen_panel_accepts_a_single_result_from_its_own_entry_form(
    client, tech, sup, specimen, panel
):
    Component.objects.bulk_create(
        [
            Component(
                test=panel,
                code=f"N{i}",
                name=f"Synthetic measurement {i}",
                order=i + 10,
                kind=ResultKind.NUMERIC,
                decimals=0,
            )
            for i in range(330)
        ]
    )
    # Freeze the full panel through the catalog and order its new revision.
    add_component(actor=sup, test_id=panel.pk, code="LAST", name="Last line", kind=ResultKind.TEXT)
    order = place(tech, specimen, panel)[0]
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    response = client.get(url)
    assert response.status_code == 200
    controls = Controls(response)
    # All fields in this form are successful HTML controls, even when most lines are blank.
    form = response.context["form"]
    submitted = {name: "" for name in form.fields}
    submitted.update(controls.claim(), csrfmiddlewaretoken=controls.inputs["csrfmiddlewaretoken"])
    submitted[field(order, "NOTE")] = "First measurement received."
    response = client.post(
        url, urlencode(submitted), content_type="application/x-www-form-urlencoded"
    )
    assert response.status_code == 302, f"{len(submitted)} controls returned {response.status_code}"
    assert Result.objects.get(order=order).value_text == "First measurement received."
