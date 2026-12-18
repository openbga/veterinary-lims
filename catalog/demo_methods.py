"""Demonstration seed for the method register (catalog.seed.seed_records runs it), written through
the audited services. Every method and evidence record here is invented for the demonstration and
saved with `is_demo`, so every page that shows one says "Demonstration value".

The demonstration's supervisor records each method and its evidence; the demonstration's
pathologist, who wrote neither, approves it. Most demonstration tests get an approved method. The
Chemistry profile shows a method replaced by a newer one (the older is retired by the approval);
the histopathology method is still in development and the fecal smear's was retired.
Both orders are refused with an explanation. Evidence reports precede approval. Only the new
sealed demo gets a historical method, for the two examples in indicators.seed.
"""

import datetime
from contextlib import nullcontext

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction

from accounts.models import User
from core.demo import is_sealed
from core.seeding import clock

from .intervals import today
from .method_models import Method
from .methods import approve_method, record_evidence, record_method, retire_method
from .models import Test

RECORDER = "demo_supervisor"
APPROVER = "demo_pathologist"
REASON = "Demonstration seed"
NOTE = "Demonstration record, invented: not a description of any real procedure or study."

# (test code, method name, procedure document, evidence kind, days before today the report was
# completed, what happens next: "approve", "develop" or "retire")
DEMO_METHODS = (
    ("CBC", "Hematology record", "DEMO-HEM-01", "verification", 60, "approve"),
    ("CHEM", "Chemistry record A", "DEMO-CHEM-01", "verification", 400, "approve"),
    ("CHEM", "Chemistry record B", "DEMO-CHEM-02", "verification", 30, "approve"),
    ("BILE-ACIDS", "Bile acids record", "DEMO-CHEM-07", "verification", 90, "approve"),
    ("UA", "Urinalysis record", "DEMO-UA-01", "verification", 120, "approve"),
    ("HW-AG", "Antigen record", "DEMO-SER-04", "verification", 75, "approve"),
    ("BVDV-PCR", "Molecular section record", "DEMO-MOL-02", "validation", 10, "approve"),
    ("FEC-FLOT", "Parasitology record", "DEMO-PAR-01", "other", 200, "approve"),
    ("HISTO-1", "Histopathology record", "DEMO-HIS-01", "other", 300, "develop"),
    ("FEC-SMEAR", "Previous parasitology record", "DEMO-PAR-03", "other", 500, "retire"),
)
RETIRE_REASON = "Demonstration seed. This method is no longer used."


def example_clock(ctx, code):
    """Date the historical test, method, evidence and approval before both monthly examples.

    Only a newly sealed demonstration gets those orders. Use the transaction's one instant,
    checked independently by catalog.0022, for both the test and the method services.
    """
    lab = ctx.created.get("sealed_lab")
    if code != "BVDV-PCR" or lab is None or not is_sealed(lab):
        return nullcontext()
    with connection.cursor() as cursor:
        # Without the dated examples migration, this is an ordinary, present-day test.
        cursor.execute(
            "SELECT now() - interval '2880 hours' "
            "WHERE to_regprocedure('turnaround_seed_write(xid)') IS NOT NULL"
        )
        return clock(row[0], fixed=True) if (row := cursor.fetchone()) else nullcontext()


def seed_methods(ctx):
    """Add the demonstration's methods once, when the register is empty, to the tests the
    demonstration's catalog seed created in this same run (a laboratory's own catalog, and a test
    of its own that shares a demonstration code, get none).

    Each method, with its evidence and its approval or retirement, is added in its own savepoint
    through the services, so it stands or falls alone: a method the laboratory's records refuse
    (its test retired is not one: a retired test keeps its methods; the accounts no longer holding
    their roles, say) leaves nothing behind. Nothing the laboratory configured is changed. How many
    were left out is reported."""
    if Method.objects.exists():
        return
    # Only the tests the demonstration's catalog seed created in this run (catalog.demo_catalog
    # records them in ctx.created), never a test found by its code: a laboratory's own test with
    # the same code is its own, and gets no invented method.
    created = ctx.created.get("catalog_tests") or {}
    tests = {
        test.code: test
        for test in Test.objects.filter(pk__in=[test.pk for test in created.values()])
    }
    if not tests:
        return
    recorder = User.objects.filter(username=RECORDER).first()
    approver = User.objects.filter(username=APPROVER).first()
    made = []
    for code, name, procedure, kind, days_before, next_step in DEMO_METHODS:
        test = tests.get(code)
        if test is None or recorder is None or approver is None:
            continue
        try:
            with transaction.atomic(), example_clock(ctx, code):
                made.append(
                    _add(test, name, procedure, kind, days_before, next_step, recorder, approver)
                )
        except ValidationError, PermissionDenied:
            continue
    left_out = len(DEMO_METHODS) - len(made)
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Method register: {left_out} of {len(DEMO_METHODS)} demonstration methods left out, "
            "as the laboratory's records refuse them."
        )
    ctx.created["methods"] = made


def example_revision(ctx, test, supervisor):
    """Order against the new revision created by approval, in the result example's savepoint.

    Only fresh test records created in the same demonstration run reach this helper.
    Keep the fixture writer usable for upgrades from releases before the register.
    """
    if "methods" in ctx.created:
        approve_example(test, supervisor)
    test.refresh_from_db()
    return test.current_revision.number


def approve_example(test, supervisor):
    """Give a new, synthetic result or paperwork test a method before ordering."""
    approver = User.objects.filter(username=APPROVER).first()
    if approver is None:
        raise ValidationError("The demonstration approver is unavailable.")
    try:
        _add(test, test.name, test.code, "verification", 30, "approve", supervisor, approver)
    except PermissionDenied as error:
        raise ValidationError("The example's method could not be approved.") from error


def _add(test, name, procedure, kind, days_before, next_step, recorder, approver):
    method = record_method(
        actor=recorder,
        test_id=test.pk,
        name=name,
        procedure_ref=procedure,
        summary=f"Demonstration value. {NOTE}",
        reason=REASON,
        is_demo=True,
    )
    record_evidence(
        actor=recorder,
        method_id=method.pk,
        expected_revision=method.revision,
        kind=kind,
        title=f"Demonstration {kind} report for {test.name}",
        report_ref=f"DEMO-RPT-{test.code}-{method.version}",
        completed_on=today() - datetime.timedelta(days=days_before),
        statement=f"Demonstration value. {NOTE}",
        reason=REASON,
    )
    method.refresh_from_db()
    if next_step == "develop":
        return method
    replaced = Method.objects.filter(test=test, status="approved").values_list("pk", flat=True)
    method = approve_method(
        actor=approver,
        method_id=method.pk,
        expected_revision=method.revision,
        replaces_shown=replaced.first(),
        note=REASON,
    )
    if next_step == "retire":
        method.refresh_from_db()
        method = retire_method(
            actor=recorder,
            method_id=method.pk,
            expected_revision=method.revision,
            reason=RETIRE_REASON,
        )
    return method
