"""Result entry for orders placed on derived specimens (aliquots, blocks, slides...): they are on
the section's Result entry list and the accession's Results panel, a number is judged against the
interval for the animal as the accession copied it on the collection day (a derived specimen has
no collection date of its own: the day is the accession's, or the received ancestor's own), an
order is completed as any other, and a demonstration specimen shows its identifier with its
demonstration label on every page that shows the identifier as text."""

import datetime

import pytest
from django.urls import reverse
from django.utils.html import strip_tags

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.models import Accession, Status
from accessions.order_models import OrderedTest, OrderStatus
from accessions.specimen_models import DerivedKind
from accessions.tests.order_fixtures import place
from catalog.intervals import UnitShown, create_interval
from catalog.models import Component, Unit
from results.intervals import age_days_on
from results.models import Flag, Judgement, Result
from results.tests.conftest import complete, enter

pytestmark = pytest.mark.django_db

DAYS_BACK = 800


@pytest.fixture
def derive(cs, serum):
    def make(parent, kind=DerivedKind.ALIQUOT):
        return add_derived_specimen(
            actor=cs,
            parent_id=parent.pk,
            expected_revision=parent.revision,
            kind=kind,
            made_on=laboratory_today(),
            specimen_type=serum,
            type_shown=serum.name,
        )

    return make


@pytest.fixture
def collected():
    """A collection day long before the day the derived specimens are made (today)."""
    return laboratory_today() - datetime.timedelta(days=DAYS_BACK)


@pytest.fixture
def old(receive, rex, collected):
    """An accession of the dog collected long ago: its age then differs from its age today."""
    return receive(animals=[rex], collected_on=collected)


@pytest.fixture
def received(add, old):
    """The accepted specimen of the old accession, on the accession's collection date."""
    return add(accession_id=old.pk, subject=old.subjects.get().pk, decision="accepted")


def derived_chain(derive, received):
    child = derive(received)
    return child, derive(child, DerivedKind.SLIDE)


@pytest.fixture
def intervals(sup, dog, old, collected):
    """Albumin intervals for dogs of the age on `day` (the answer) and, not overlapping it, of
    the age the animal has today (the decoy that judging on the day made would find)."""
    subject = old.subjects.get()

    def make(day):
        albumin = Component.objects.get(code="ALB", test__code="BIOPANEL")
        unit = Unit.objects.get(pk=albumin.unit_id)
        found = {}
        for name, on, (low, high) in (
            ("answer", day, ("25.0", "40.0")),
            ("decoy", laboratory_today(), ("5.0", "10.0")),
        ):
            age = age_days_on(subject, on)
            found[name] = create_interval(
                actor=sup,
                component=albumin.pk,
                species=dog.pk,
                source="Synthetic test interval",
                valid_from=datetime.date(2000, 1, 1),
                unit_shown=UnitShown(unit.pk, unit.revision),
                age_from=str(age - 10),
                age_from_unit="days",
                age_under=str(age + 10),
                age_under_unit="days",
                low=low,
                high=high,
            )
        return found

    return make


def result_of(order, code):
    return Result.objects.get(order=order, component__code=code)


@pytest.mark.parametrize("depth", [1, 2])
@pytest.mark.parametrize(("typed", "flag"), [("30.0", ""), ("24.0", Flag.LOW), ("41.0", Flag.HIGH)])
def test_a_number_is_judged_for_the_animal_on_the_accessions_collection_day(
    tech, derive, received, panel, intervals, collected, depth, typed, flag
):
    found = intervals(collected)
    specimen = received
    for _ in range(depth):
        specimen = derive(specimen)
    (order,) = place(tech, specimen, panel)
    enter(tech, order, {"ALB": typed})
    result = result_of(order, "ALB")
    # Judged on the day collected (the accession's date), not the day the specimen was made.
    assert result.collected_on == collected
    assert result.age_days == age_days_on(received.subject, collected)
    assert result.judgement == Judgement.JUDGED and result.flag == flag
    assert result.interval_revision == found["answer"].revision
    assert (str(result.interval_low), str(result.interval_high)) == ("25.0", "40.0")


def test_a_received_ancestor_with_its_own_collection_date_decides_for_its_descendants(
    tech, add, old, derive, panel, intervals, collected
):
    own = collected + datetime.timedelta(days=100)
    parent = add(
        accession_id=old.pk,
        subject=old.subjects.get().pk,
        decision="accepted",
        collected_on=own,
    )
    assert parent.collection_date == own != old.collected_on
    leaf = derive(derive(parent))
    found = intervals(own)
    (order,) = place(tech, leaf, panel)
    enter(tech, order, {"ALB": "24.0"})
    result = result_of(order, "ALB")
    assert result.collected_on == own
    assert result.interval_revision == found["answer"].revision and result.flag == Flag.LOW


def test_the_entry_page_states_the_collection_day_and_the_age_on_it(
    client, tech, derive, received, panel, collected
):
    (order,) = place(tech, derive(derive(received)), panel)
    client.force_login(tech)
    response = client.get(reverse("results:enter", args=[order.pk]))
    assert response.status_code == 200
    page = response.content.decode()
    assert f"collected {collected:%Y-%m-%d}" in page
    assert response.context["collected_on"] == collected
    assert response.context["age_days"] == age_days_on(received.subject, collected)
    assert order.specimen.code in page


def test_orders_on_derived_specimens_are_on_the_entry_list_and_the_accession_panel(
    client, tech, derive, received, panel, clinpath, old
):
    child, leaf = derived_chain(derive, received)
    orders = {s.code: place(tech, s, panel)[0] for s in (received, child, leaf)}
    client.force_login(tech)
    worklist = client.get(reverse("results:worklist", args=[clinpath.pk]))
    assert {o.specimen.code for o in worklist.context["page_obj"]} == set(orders)
    accession = client.get(reverse("accessions:detail", args=[old.pk])).content.decode()
    assert accession.count('id="results-heading"') == 1
    for code, order in orders.items():
        assert code in worklist.content.decode()
        assert f'href="{reverse("results:order", args=[order.pk])}"' in accession
        assert f'href="{reverse("results:enter", args=[order.pk])}"' in accession


def test_the_entry_list_sorts_derived_specimens_in_print_order(
    client, tech, derive, received, panel, clinpath
):
    children = [derive(received) for _ in range(10)]
    wanted = [children[0], children[8], children[9]]  # -1.1, -1.9, -1.10
    for specimen in reversed(wanted):
        place(tech, specimen, panel)
    client.force_login(tech)
    url = reverse("results:worklist", args=[clinpath.pk])
    for sort, expected in (("specimen", wanted), ("-specimen", wanted[::-1])):
        shown = client.get(url, {"sort": sort}).context["page_obj"]
        assert [o.specimen.code for o in shown] == [s.code for s in expected]


def test_completing_an_order_on_a_derived_specimen(tech, derive, received, chem):
    leaf = derive(derive(received))
    (order,) = place(tech, leaf, chem)
    enter(tech, order, {"NA": "140", "K": "4.1"})
    done = complete(tech, order)
    assert done.status == OrderStatus.COMPLETE
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.COMPLETE
    assert Accession.objects.get(pk=order.accession_id).status == Status.IN_PROGRESS


def test_every_results_page_opens_for_a_derived_specimen(client, tech, derive, received, chem):
    leaf = derive(derive(received))
    (order,) = place(tech, leaf, chem)
    enter(tech, order, {"NA": "140"})
    client.force_login(tech)
    client.raise_request_exception = False
    problems = {}
    for name in ("order", "enter", "comment", "complete"):
        response = client.get(reverse(f"results:{name}", args=[order.pk]))
        if response.status_code != 200:
            problems[name] = response.status_code
    assert not problems
    # Complete it through the page, as a person would.
    enter(tech, order, {"K": "4.1"})
    revision = OrderedTest.objects.get(pk=order.pk).revision
    url = reverse("results:complete", args=[order.pk])
    assert client.post(url, {"expected_revision": revision}).status_code == 302
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.COMPLETE


@pytest.fixture
def demo(add, old):
    """A demonstration received specimen of the old accession (the mark follows its branch)."""
    return add(
        accession_id=old.pk,
        subject=old.subjects.get().pk,
        decision="accepted",
        is_demonstration=True,
    )


def test_a_demonstration_derived_specimen_shows_its_label_on_every_results_page(
    client, tech, derive, demo, chem, clinpath, old
):
    leaf = derive(derive(demo))
    assert leaf.is_demonstration and leaf.display_code == f"{leaf.code} (demonstration)"
    (order,) = place(tech, leaf, chem)
    enter(tech, order, {"NA": "140"})
    client.force_login(tech)
    client.raise_request_exception = False  # say which pages fail, not only the first
    pages = {
        "entry": reverse("results:enter", args=[order.pk]),
        "comment": reverse("results:comment", args=[order.pk]),
        "complete": reverse("results:complete", args=[order.pk]),
        "order": reverse("results:order", args=[order.pk]),
        "worklist": reverse("results:worklist", args=[clinpath.pk]),
        "accession": reverse("accessions:detail", args=[old.pk]),
    }
    problems = {}
    for name, url in pages.items():
        response = client.get(url)
        if response.status_code != 200:
            problems[name] = response.status_code
        elif leaf.display_code not in strip_tags(response.content.decode()):
            problems[name] = "identifier without its demonstration label"
    assert not problems
