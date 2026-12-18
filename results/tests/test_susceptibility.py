"""Antimicrobial susceptibility on a culture isolate, with invented drugs, organisms and limits.

The breakpoints here are synthetic test values, not those of any published table."""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from accessions.order_models import OrderedTest
from accessions.specimen_models import DerivedKind
from accessions.tests.order_fixtures import place
from catalog import breakpoints
from catalog.breakpoint_models import Breakpoint, Interpretation, Measure, Middle
from catalog.choice_lists import add_choice_value, create_choice_list, update_choice_value
from catalog.lab_tests import add_component
from catalog.models import ChoiceValue, Test
from catalog.tests.test_culture_lists import lists
from core.models import AuditEvent
from results import susceptibility
from results.findings import GROWTH, Reference
from results.forms import claim_text
from results.services import Line, ShownClaim, save_results
from results.susceptibility import Measurement
from results.tests.test_derived_specimens import derive  # noqa: F401

pytestmark = pytest.mark.django_db


def bp(measure, susceptible, resistant=None, middle=""):
    """An unsaved breakpoint for interpretation alone."""
    return Breakpoint(
        measure=measure,
        susceptible=Decimal(susceptible),
        resistant=None if resistant is None else Decimal(resistant),
        middle=middle,
    )


@pytest.mark.parametrize(
    ("row", "typed", "expected"),
    [
        (bp(Measure.MIC, "1", "4", Middle.INTERMEDIATE), "1", Interpretation.SUSCEPTIBLE),
        (bp(Measure.MIC, "1", "4", Middle.INTERMEDIATE), "2", Interpretation.INTERMEDIATE),
        (bp(Measure.MIC, "1", "4", Middle.SDD), "2", Interpretation.SDD),
        (bp(Measure.MIC, "1", "4", Middle.NONE), "2", Interpretation.NONE),
        (bp(Measure.MIC, "1", "4"), "4", Interpretation.RESISTANT),
        (bp(Measure.MIC, "1"), "2", Interpretation.NONE),
        (bp(Measure.MIC, "1", "4"), "<=0.5", Interpretation.SUSCEPTIBLE),
        (bp(Measure.MIC, "1", "4"), "≤1", Interpretation.SUSCEPTIBLE),
        (bp(Measure.MIC, "1", "4"), "<=2", Interpretation.NONE),
        (bp(Measure.MIC, "1", "4"), ">4", Interpretation.RESISTANT),
        (bp(Measure.MIC, "1", "4"), ">2", Interpretation.NONE),
        (bp(Measure.MIC, "1"), ">8", Interpretation.NONE),
        (bp(Measure.ZONE, "18", "14", Middle.INTERMEDIATE), "20", Interpretation.SUSCEPTIBLE),
        (bp(Measure.ZONE, "18", "14", Middle.INTERMEDIATE), "16", Interpretation.INTERMEDIATE),
        (bp(Measure.ZONE, "18", "14", Middle.INTERMEDIATE), "14", Interpretation.RESISTANT),
        (bp(Measure.ZONE, "18", "14"), ">=18", Interpretation.SUSCEPTIBLE),
        (bp(Measure.ZONE, "18", "14"), "<6", Interpretation.RESISTANT),
        (bp(Measure.ZONE, "18", "14"), "<=16", Interpretation.NONE),
    ],
)
def test_interpretation_follows_the_limits_and_never_guesses_a_qualified_value(
    row, typed, expected
):
    qualifier, number, _ = susceptibility.read_value(typed, row.measure)
    assert breakpoints.interpret(row, qualifier, number)[0] == expected


@pytest.mark.parametrize("typed", ["", "abc", "1,5", "-1", "<<2", "0.1234567", "> "])
def test_a_value_is_a_number_with_an_optional_qualifier(typed):
    with pytest.raises(ValidationError):
        susceptibility.read_value(typed, Measure.ZONE)


def test_an_mic_is_above_zero():
    with pytest.raises(ValidationError, match="above 0"):
        susceptibility.read_value("0", Measure.MIC)
    assert susceptibility.read_value(" >= 0 ", Measure.ZONE)[2] == "≥0"


# --- On an order ---------------------------------------------------------------------------------


@pytest.fixture
def ast(sup, tech, make_test, clinpath, serum, specimen, derive):  # noqa: F811
    amount, identification = lists(sup)
    drugs = create_choice_list(actor=sup, code="EX-DRUGS", name="Example drugs")

    def value(vocabulary, code, label):
        return add_choice_value(actor=sup, choice_list_id=vocabulary.pk, code=code, label=label)

    culture = make_test("EX-CULT", "Example culture", clinpath, [], [serum], components=[])
    growth = add_component(
        actor=sup,
        test_id=culture.pk,
        code="EX-G",
        name="Growth",
        kind="culture",
        amount_list=amount,
        identification_list=identification,
    )
    culture_order = place(tech, specimen, culture)[0]
    isolate = derive(specimen, DerivedKind.ISOLATE)
    x = SimpleNamespace(
        specimen=specimen,
        isolate=isolate,
        growth=growth,
        culture_order=culture_order,
        amount=value(amount, "HEAVY", "Heavy"),
        organism=value(identification, "ORG-A", "Example organism A"),
        other=value(identification, "ORG-B", "Example organism B"),
        drug_a=value(drugs, "DRUG-A", "Example drug A"),
        drug_b=value(drugs, "DRUG-B", "Example drug B"),
        drug_c=value(drugs, "DRUG-C", "Example drug C"),
        species=specimen.subject.species,
    )
    test = make_test("EX-AST", "Example susceptibility", clinpath, [], [serum], components=[])
    x.component = add_component(
        actor=sup, test_id=test.pk, code="EX-MIC", name="MIC panel", kind="mic", choice_list=drugs
    )
    x.order = place(tech, isolate, test)[0]
    x.group = breakpoints.create_group(
        actor=sup, code="EX-GROUP", name="Example group", members=[x.organism]
    )
    common = dict(
        actor=sup,
        measure=Measure.MIC,
        species=x.species,
        organism_group=x.group,
        document="Synthetic test table",
        edition="Edition 1",
    )
    x.any_site = breakpoints.create_breakpoint(
        drug=x.drug_a,
        susceptible=Decimal("1"),
        resistant=Decimal("4"),
        middle=Middle.INTERMEDIATE,
        **common,
    )
    x.at_site = breakpoints.create_breakpoint(
        drug=x.drug_a, susceptible=Decimal("0.5"), resistant=Decimal("2"), body_site=serum, **common
    )
    x.only_b = breakpoints.create_breakpoint(
        drug=x.drug_b, susceptible=Decimal("8"), resistant=Decimal("32"), **common
    )
    return x


def identify(actor, x, organism):
    revision = OrderedTest.objects.get(pk=x.culture_order.pk).revision
    save_results(
        actor=actor,
        order_id=x.culture_order.pk,
        expected_revision=revision,
        shown=ShownClaim(units={}, values=dict(ChoiceValue.objects.values_list("pk", "revision"))),
        lines={
            x.growth.pk: Line(
                value=GROWTH,
                findings=(Reference(x.isolate.pk, x.amount.pk, getattr(organism, "pk", None)),),
            )
        },
        reason="Identification supplied." if revision > 1 else "",
    )


def measure(actor, x, *rows, reason="", not_done="", order=None, **kwargs):
    order = order or x.order
    args = {
        "order_id": order.pk,
        "expected_revision": OrderedTest.objects.get(pk=order.pk).revision,
        "shown": ShownClaim(
            units={}, values=dict(ChoiceValue.objects.values_list("pk", "revision"))
        ),
        "lines": {
            x.component.pk: Line(
                not_done=not_done,
                susceptibility=tuple(Measurement(drug.pk, text) for drug, text in rows),
            )
        },
        "reason": reason,
    }
    return save_results(actor=actor, **(args | kwargs)).results[0]


def test_each_drug_is_interpreted_with_the_breakpoint_for_the_site_and_keeps_its_copy(
    ast, tech, sup
):
    x = ast
    identify(tech, x, x.organism)
    result = measure(tech, x, (x.drug_b, "16"), (x.drug_a, "<=0.5"), (x.drug_c, "2"))
    copy = result.susceptibility
    assert copy["organism"]["code"] == "ORG-A"
    assert copy["species"]["code"] == x.species.code
    assert copy["body_site"]["code"] == "SERUM"
    assert [row["drug"]["code"] for row in copy["rows"]] == ["DRUG-A", "DRUG-B", "DRUG-C"]
    a, b, c = copy["rows"]
    assert (a["value"], a["interpretation"]) == ("≤0.5", "susceptible")
    assert a["breakpoint"]["id"] == x.at_site.pk  # the row for the site comes first
    assert a["breakpoint"]["document"] == "Synthetic test table"
    assert (b["interpretation"], b["note"]) == ("none", breakpoints.BETWEEN)
    assert (c["interpretation"], c["breakpoint"]) == ("none", None)
    assert c["note"] == breakpoints.NO_BREAKPOINT
    assert (
        result.value_text
        == "DRUG-A ≤0.5 S · DRUG-B 16 no interpretation · DRUG-C 2 no interpretation"
    )
    assert result.revisions.get().susceptibility == copy

    # Nothing typed differently and nothing in the table changed: nothing to save.
    with pytest.raises(ValidationError, match="Nothing changed"):
        measure(tech, x, (x.drug_a, "≤0.5"), (x.drug_b, "16"), (x.drug_c, "2"))

    # A later table keeps the saved copy until the line is saved again, with a reason.
    breakpoints.end_breakpoint(
        actor=sup, breakpoint_id=x.at_site.pk, expected_revision=1, reason="Superseded."
    )
    result.refresh_from_db()
    assert result.susceptibility == copy
    with pytest.raises(ValidationError, match="why"):
        measure(tech, x, (x.drug_a, "<=0.5"), (x.drug_b, "16"), (x.drug_c, "2"))
    again = measure(
        tech, x, (x.drug_a, "<=0.5"), (x.drug_b, "16"), (x.drug_c, "2"), reason="Table updated."
    )
    assert again.susceptibility["rows"][0]["breakpoint"]["id"] == x.any_site.pk
    assert [r.number for r in again.revisions.all()] == [1, 2]


def test_without_one_identification_nothing_is_interpreted(ast, tech, sup):
    x = ast
    result = measure(tech, x, (x.drug_a, "1"))
    assert result.susceptibility["organism"] is None
    assert result.susceptibility["rows"][0]["note"] == breakpoints.NO_IDENTIFICATION
    identify(tech, x, x.other)  # identified, but in no group
    changed = measure(tech, x, (x.drug_a, "1"), reason="Identification supplied.")
    assert changed.susceptibility["rows"][0]["note"] == breakpoints.NO_BREAKPOINT


def test_two_rows_that_apply_equally_give_no_interpretation(ast, tech, sup):
    x = ast
    second = breakpoints.create_group(
        actor=sup, code="EX-WIDE", name="Example wide group", members=[x.organism]
    )
    breakpoints.create_breakpoint(
        actor=sup,
        measure=Measure.MIC,
        species=x.species,
        organism_group=second,
        drug=x.drug_b,
        susceptible=Decimal("2"),
        document="Synthetic test table",
        edition="Edition 1",
    )
    identify(tech, x, x.organism)
    result = measure(tech, x, (x.drug_b, "1"))
    assert result.susceptibility["rows"][0]["note"] == breakpoints.TWO_BREAKPOINTS


def test_only_an_isolate_takes_a_susceptibility_result(ast, tech, place_on_received):
    x = ast
    with pytest.raises(ValidationError, match="culture isolate"):
        measure(tech, x, (x.drug_a, "1"), order=place_on_received)


@pytest.fixture
def place_on_received(ast, tech):
    return place(tech, ast.specimen, Test.objects.get(code="EX-AST"))[0]


def test_a_drug_of_another_list_or_renamed_since_the_page_is_refused(ast, tech, sup):
    x = ast
    with pytest.raises(ValidationError) as caught:
        measure(tech, x, (x.amount, "1"))
    assert susceptibility.NOT_OFFERED in str(caught.value)
    shown = ShownClaim(units={}, values=dict(ChoiceValue.objects.values_list("pk", "revision")))
    update_choice_value(
        actor=sup,
        choice_value_id=x.drug_a.pk,
        expected_revision=1,
        reason="Wording.",
        label="Example drug A, renamed",
    )
    with pytest.raises(ValidationError) as caught:
        measure(tech, x, (x.drug_a, "1"), shown=shown)
    assert susceptibility.CHANGED in str(caught.value)


def test_a_line_not_done_keeps_no_drugs(ast, tech):
    x = ast
    result = measure(tech, x, not_done="Isolate did not grow on subculture.")
    assert result.susceptibility is None
    assert result.not_done_reason


def test_breakpoints_never_change_once_saved_and_are_never_deleted(ast, sup):
    x = ast
    with pytest.raises(IntegrityError), transaction.atomic():
        Breakpoint.objects.filter(pk=x.only_b.pk).update(susceptible=Decimal("4"))
    with pytest.raises(IntegrityError), transaction.atomic():
        Breakpoint.objects.filter(pk=x.only_b.pk).delete()
    with pytest.raises(ValidationError, match="already covers"):
        breakpoints.create_breakpoint(
            actor=sup,
            measure=Measure.MIC,
            species=x.species,
            organism_group=x.group,
            drug=x.drug_b,
            susceptible=Decimal("4"),
            document="Synthetic test table",
            edition="Edition 2",
        )
    ended = breakpoints.end_breakpoint(
        actor=sup, breakpoint_id=x.only_b.pk, expected_revision=1, reason="Superseded."
    )
    assert (ended.is_active, ended.ended_by, ended.revision) == (False, sup, 2)
    with pytest.raises(ValidationError, match="changed"):
        breakpoints.end_breakpoint(
            actor=sup, breakpoint_id=x.only_b.pk, expected_revision=1, reason="Again."
        )
    assert AuditEvent.objects.filter(action="breakpoint.ended", object_id=str(x.only_b.pk)).exists()


def test_only_supervisors_keep_breakpoints(ast, tech):
    from django.core.exceptions import PermissionDenied

    with pytest.raises(PermissionDenied):
        breakpoints.end_breakpoint(
            actor=tech, breakpoint_id=ast.only_b.pk, expected_revision=1, reason="No."
        )


def test_the_entry_page_draws_a_box_per_drug_and_saves_them(ast, tech, client):
    x = ast
    identify(tech, x, x.organism)
    client.force_login(tech)
    url = reverse("results:enter", kwargs={"pk": x.order.pk})
    page = client.get(url)
    assert page.status_code == 200
    for drug in (x.drug_a, x.drug_b, x.drug_c):
        assert f'name="{susceptibility.field_name(x.component.pk, drug.pk)}"' in page.text
    posted = {
        "expected_revision": OrderedTest.objects.get(pk=x.order.pk).revision,
        "shown": claim_text([], ChoiceValue.objects.all()),
        susceptibility.field_name(x.component.pk, x.drug_a.pk): "<=0.5",
        susceptibility.field_name(x.component.pk, x.drug_b.pk): "",
        susceptibility.field_name(x.component.pk, x.drug_c.pk): "nope",
        f"line-{x.component.pk}-not-done": "",
    }
    refused = client.post(url, posted)
    assert refused.status_code == 200
    assert "Enter a number" in refused.text
    posted[susceptibility.field_name(x.component.pk, x.drug_c.pk)] = ""
    saved = client.post(url, posted)
    assert saved.status_code == 302
    order_page = client.get(reverse("results:order", kwargs={"pk": x.order.pk}))
    assert "Example drug A" in order_page.text
    assert "Susceptible" in order_page.text
    assert "Synthetic test table" in order_page.text


def test_the_entry_page_says_when_saving_would_change_an_interpretation(ast, tech, sup, client):
    x = ast
    identify(tech, x, x.organism)
    measure(tech, x, (x.drug_a, "<=0.5"), (x.drug_b, "16"))
    client.force_login(tech)
    url = reverse("results:enter", kwargs={"pk": x.order.pk})
    assert "since this line was saved" not in client.get(url).text
    breakpoints.end_breakpoint(
        actor=sup, breakpoint_id=x.at_site.pk, expected_revision=1, reason="Superseded."
    )
    page = client.get(url).text
    assert "since this line was saved" in page
    assert "Example drug A" in page.split("since this line was saved")[1][:600]


def test_a_panel_with_no_active_drugs_still_draws_the_entry_page(ast, tech, sup, client):
    x = ast
    for drug in (x.drug_a, x.drug_b, x.drug_c):
        update_choice_value(
            actor=sup,
            choice_value_id=drug.pk,
            expected_revision=1,
            reason="Panel withdrawn.",
            is_active=False,
        )
    client.force_login(tech)
    page = client.get(reverse("results:enter", kwargs={"pk": x.order.pk}))
    assert page.status_code == 200
    assert "has no active drugs" in page.text


def test_the_entry_page_says_when_the_identification_changed(ast, tech, client):
    x = ast
    identify(tech, x, x.organism)
    measure(tech, x, (x.drug_c, "2"))  # no breakpoint for this drug either way
    identify(tech, x, x.other)
    client.force_login(tech)
    page = client.get(reverse("results:enter", kwargs={"pk": x.order.pk})).text
    assert "since this line was saved" in page
