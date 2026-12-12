"""The demonstration seed's results (results.seed), entered through results.services as the
demonstration's staff: a complete chemistry profile with a value changed with a reason, a line not
done and a comment, a complete heartworm antigen, a STAT blood count in progress, a urinalysis with
one value for which no reference interval matches; every value marked as a demonstration value;
nothing added again by a second run; an example with a line whose unit reads otherwise left out
whole and counted; and the run works at any hour (the accessions' ACCESSIONS_TEST_CLOCK applies).
Only the seed's own orders are entered (test_review_integrity), in the unit checked
(test_review_values)."""

import io

import pytest
from django.core.management import call_command

from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.conftest import PASSWORD
from catalog.models import Unit
from core.models import AuditEvent
from results import seed as results_seed
from results.models import Flag, Judgement, OrderComment, Result, ResultRevision

# Ruled (26): the results seed's examples as it left them, before independent review moved the
# chemistry profile to reviewed and the blood count on (results.review_seed).
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("seed_before_review")]


def run_seed(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    out = io.StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    return out.getvalue()


@pytest.fixture
def seeded(db, monkeypatch):
    return run_seed(monkeypatch)


def line(test, code):
    return Result.objects.get(order__test__code=test, component__code=code)


def test_the_seed_enters_the_example_results(seeded):
    assert "example result" not in seeded, seeded
    chem = OrderedTest.objects.get(test__code="CHEM")
    assert chem.status == OrderStatus.COMPLETE
    assert OrderedTest.objects.get(test__code="HW-AG").status == OrderStatus.COMPLETE
    assert OrderedTest.objects.get(test__code="CBC").status == OrderStatus.IN_PROGRESS
    assert OrderedTest.objects.get(test__code="UA").status == OrderStatus.IN_PROGRESS
    supplied = line("DEMO-FIND", "FINDING")
    assert supplied.order.status == OrderStatus.IN_PROGRESS
    assert supplied.value_text == "No growth" and supplied.findings is None
    assert supplied.is_demo and supplied.revisions.get().is_demo
    gravity = line("UA", "USG")  # no reference interval for urine: said so, not flagged
    assert (gravity.value_text, gravity.judgement, gravity.flag) == ("1.025", "no_interval", "")
    assert gravity.interval_id is None
    assert line("CHEM", "K").not_done_reason == results_seed.NOT_DONE
    assert line("CHEM", "ALT").qualifier == "<"
    # Judged against the catalog seed's demonstration intervals (catalog.demo_intervals).
    flags = {
        (test, code): (line(test, code).judgement, line(test, code).flag)
        for test, code in (
            ("CHEM", "GLU"),
            ("CHEM", "CREA"),
            ("CHEM", "TP"),
            ("CHEM", "ALT"),
            ("CBC", "WBC"),
            ("CBC", "HCT"),
        )
    }
    assert flags == {
        ("CHEM", "GLU"): (Judgement.JUDGED, Flag.NONE),
        ("CHEM", "CREA"): (Judgement.JUDGED, Flag.HIGH),
        ("CHEM", "TP"): (Judgement.JUDGED, Flag.LOW),
        ("CHEM", "ALT"): (Judgement.JUDGED, Flag.NONE),  # <10 against "up to 110": not flagged
        ("CBC", "WBC"): (Judgement.JUDGED, Flag.HIGH),
        ("CBC", "HCT"): (Judgement.JUDGED, Flag.LOW),
    }
    assert all(r.interval_is_demo for r in Result.objects.exclude(interval=None))
    assert line("HW-AG", "HW-AG").value_text == "Negative"
    assert OrderComment.objects.get(order=chem).text == results_seed.COMMENT
    assert Accession.objects.filter(status="in_progress").count() == 2


def test_one_value_is_changed_with_its_reason_by_another_person(seeded):
    albumin = line("CHEM", "ALB")
    assert albumin.value_text == "3.1" and albumin.revision == 2
    first, second = ResultRevision.objects.filter(result=albumin).order_by("number")
    assert first.value_text == "31" and first.changed_by.username == "demo_technologist"
    assert second.reason == results_seed.CHANGED and second.changed_by.username == (
        "demo_supervisor"
    )


def test_every_seeded_value_says_it_is_invented(seeded):
    assert not Result.objects.filter(is_demo=False).exists()
    assert not ResultRevision.objects.filter(is_demo=False).exists()
    for text in (results_seed.COMMENT, results_seed.NOT_DONE, results_seed.CHANGED):
        assert text.startswith("Demonstration seed: ")
    assert AuditEvent.objects.filter(action="result.entered").count() == Result.objects.count()


def test_a_second_run_adds_nothing(seeded, monkeypatch):
    before = list(Result.objects.order_by("pk").values_list("pk", "revision"))
    run_seed(monkeypatch)
    assert list(Result.objects.order_by("pk").values_list("pk", "revision")) == before


def test_an_example_with_a_line_whose_unit_reads_otherwise_is_left_out_whole(db, monkeypatch):
    real = results_seed.EXAMPLES
    changed = tuple(
        (test, kind, {**values, "BUN": ("18", "mmol/L")} if test == "CHEM" else values, *rest)
        for test, kind, values, *rest in real
    )
    monkeypatch.setattr(results_seed, "EXAMPLES", changed)
    out = run_seed(monkeypatch)
    assert "Left out 1 example result" in out and "left out whole" in out
    # The chemistry profile stands or falls whole: no line, comment, change or completion of it.
    chem = OrderedTest.objects.get(test__code="CHEM")
    assert chem.status == OrderStatus.ORDERED and not chem.results.exists()
    assert not OrderComment.objects.filter(order=chem).exists()
    # The other examples stand.
    assert OrderedTest.objects.get(test__code="HW-AG").status == OrderStatus.COMPLETE
    assert OrderedTest.objects.get(test__code="CBC").status == OrderStatus.IN_PROGRESS
    assert Unit.objects.filter(symbol="mg/dL").exists()
