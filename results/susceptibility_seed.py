"""An invented susceptibility on a demonstration isolate, on a fresh demonstration only.

The drugs, organism and breakpoints are invented and marked as demonstration values: they are not
the breakpoints of any published table."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.order_models import OrderedTest
from accessions.orders import order_tests
from accessions.specimen_models import DerivedKind
from catalog import breakpoints
from catalog.breakpoint_models import Measure, Middle
from catalog.choice_lists import add_choice_value, create_choice_list
from catalog.demo_methods import example_revision
from catalog.lab_tests import add_component, create_test
from catalog.models import ChoiceValue, ResultKind

from .findings import GROWTH, Reference
from .services import Line, ShownClaim, save_results
from .susceptibility import Measurement

REASON = "Demonstration seed with invented drugs, organism and breakpoints."
DOCUMENT = "Demonstration breakpoints (invented)"
EDITION = "Not for use"
DRUGS = (
    ("DRUG-X1", "Example drug X1"),
    ("DRUG-X2", "Example drug X2"),
    ("DRUG-X3", "Example drug X3"),
)
# (drug, susceptible, resistant, middle): invented limits in µg/mL.
LIMITS = (
    ("DRUG-X1", "2", "8", Middle.INTERMEDIATE),
    ("DRUG-X2", "0.5", "2", Middle.NONE),
)
VALUES = (("DRUG-X1", "<=1"), ("DRUG-X2", "4"), ("DRUG-X3", "16"))


def _list(supervisor, code, name, entries):
    vocabulary = create_choice_list(actor=supervisor, code=code, name=name, reason=REASON)
    return vocabulary, {
        key: add_choice_value(
            actor=supervisor, choice_list_id=vocabulary.pk, code=key, label=label, reason=REASON
        )
        for key, label in entries
    }


def _claim():
    return ShownClaim({}, dict(ChoiceValue.objects.values_list("pk", "revision")))


def seed_susceptibility(ctx, *, supervisor, entrant):
    first = ctx.created.get("accessions", {}).get("first")
    if first is None or not ctx.created.get("catalog_tests"):
        return
    # A received specimen of its own: the supplied-finding example's numbered references are
    # the isolates under its specimen (results.finding_seed).
    taken = OrderedTest.objects.filter(test__code="DEMO-FIND").values("specimen_id")
    example = next(
        (
            order
            for order in OrderedTest.objects.filter(
                specimen__parent__isnull=True, specimen__is_demonstration=True
            )
            .exclude(specimen_id__in=taken)
            .select_related(
                "specimen__specimen_type", "specimen__subject__species", "test__section"
            )
            .order_by("accession_id", "pk")
            if order.specimen.is_testable and order.accession_id == first.pk
        ),
        None,
    )
    if not example:
        return
    specimen, species = example.specimen, example.specimen.subject.species
    section, kind = example.test.section, specimen.specimen_type
    try:
        with transaction.atomic():
            amounts, amount = _list(
                supervisor, "DEMO-AST-AMT", "Example growth amounts", [("MODERATE", "Moderate")]
            )
            ids, organism = _list(
                supervisor, "DEMO-AST-ORG", "Example organisms", [("ORG-X", "Example organism X")]
            )
            drugs, drug = _list(supervisor, "DEMO-AST-DRUGS", "Example drug panel", DRUGS)
            culture = create_test(
                actor=supervisor,
                code="DEMO-CULT",
                name="Demonstration culture",
                section=section,
                specimen_types=[kind],
                species=[species],
                reason=REASON,
            )
            growth = add_component(
                actor=supervisor,
                test_id=culture.pk,
                code="GROWTH",
                name="Culture",
                kind=ResultKind.CULTURE,
                amount_list=amounts,
                identification_list=ids,
                reason=REASON,
            )
            ast = create_test(
                actor=supervisor,
                code="DEMO-AST",
                name="Demonstration susceptibility (MIC)",
                section=section,
                specimen_types=[kind],
                species=[species],
                reason=REASON,
            )
            panel = add_component(
                actor=supervisor,
                test_id=ast.pk,
                code="MIC",
                name="MIC panel",
                kind=ResultKind.MIC,
                choice_list=drugs,
                reason=REASON,
            )
            group = breakpoints.create_group(
                actor=supervisor,
                code="DEMO-GROUP-X",
                name="Example organism group X",
                members=[organism["ORG-X"]],
                reason=REASON,
            )
            for code, susceptible, resistant, middle in LIMITS:
                breakpoints.create_breakpoint(
                    actor=supervisor,
                    measure=Measure.MIC,
                    species=species,
                    organism_group=group,
                    drug=drug[code],
                    susceptible=Decimal(susceptible),
                    resistant=Decimal(resistant),
                    middle=middle,
                    document=DOCUMENT,
                    edition=EDITION,
                    demo=True,
                    reason=REASON,
                )
            specimen.refresh_from_db()
            (culture_order,) = order_tests(
                actor=entrant,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                tests=[culture.pk],
                revisions_shown={culture.pk: example_revision(ctx, culture, supervisor)},
            )
            specimen.refresh_from_db()
            isolate = add_derived_specimen(
                actor=supervisor,
                parent_id=specimen.pk,
                expected_revision=specimen.revision,
                specimen_type=kind,
                type_shown=kind.name,
                kind=DerivedKind.ISOLATE,
                made_on=laboratory_today(),
            )
            save_results(
                actor=entrant,
                order_id=culture_order.pk,
                expected_revision=culture_order.revision,
                lines={
                    growth.pk: Line(
                        value=GROWTH,
                        findings=(
                            Reference(isolate.pk, amount["MODERATE"].pk, organism["ORG-X"].pk),
                        ),
                    )
                },
                shown=_claim(),
                demo=True,
            )
            (order,) = order_tests(
                actor=entrant,
                specimen_id=isolate.pk,
                expected_revision=isolate.revision,
                tests=[ast.pk],
                revisions_shown={ast.pk: example_revision(ctx, ast, supervisor)},
            )
            save_results(
                actor=entrant,
                order_id=order.pk,
                expected_revision=order.revision,
                lines={
                    panel.pk: Line(
                        susceptibility=tuple(
                            Measurement(drug[code].pk, text) for code, text in VALUES
                        )
                    )
                },
                shown=_claim(),
                demo=True,
            )
    except ValidationError:
        if ctx.stdout is not None:
            ctx.stdout.write("Left out the susceptibility example because the settings differ.")
