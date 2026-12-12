"""Reads of ordered tests that pages and later items share.

Result entry and review read through these: section_worklist (a section's open orders, the most
urgent first), accession_orders and specimen_orders (every order of an accession or a specimen,
cancelled ones too), and order_for_entry (one order with the components its frozen test revision
lists, in print order). offered_tests says which tests an order form offers for a specimen: those
the catalog offers for the animal's species and the specimen's type (catalog.selectors
.orderable_tests, the one question), and the other active tests, which need a reason.

These read; they check no role. The caller has checked the reader (accounts.roles.require_staff
on staff pages). No portal page reads orders in this item.
"""

from typing import NamedTuple

from django.db.models import (
    Case,
    Count,
    DateField,
    Exists,
    F,
    Func,
    IntegerField,
    OuterRef,
    Q,
    TextField,
    Value,
    When,
)
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import TruncDate

from catalog.models import Component, Section, Test
from catalog.revisions import revision_components
from catalog.selectors import orderable_tests

from .days import laboratory_date, laboratory_today, laboratory_zone
from .models import Priority, Status
from .order_models import OPEN_STATUSES, OrderedTest, OrderStatus
from .specimen_selectors import lineage_places


class Row(Func):
    """A PostgreSQL row value, compared field by field: sorting by it sorts by its first field,
    then its second."""

    function = "ROW"
    output_field = TextField()


def _id(record):
    return getattr(record, "pk", record)


def with_order_details(queryset):
    """`queryset` of orders with their accession, specimen (its type, animal and copied species),
    test (and section), frozen revision, the panel revision it came from and the accounts that
    ordered and cancelled them read along."""
    return queryset.select_related(
        "accession",
        "specimen__specimen_type",
        "specimen__subject__animal",
        "specimen__subject__species",
        "test__section",
        "test_revision",
        "panel_revision",
        "ordered_by",
        "cancelled_by",
    )


def specimen_print_order():
    """Sort orders by printed prefix and year, accession sequence, then numeric lineage path."""
    series = Func(F("specimen__code"), Value("-"), Value(1), function="split_part")
    return Row(series, F("accession__sequence"), lineage_places("specimen__code"))


def accession_orders(accession):
    """Every order of `accession` (an Accession or its id), cancelled ones too, by specimen and
    then in the order they were placed."""
    return with_order_details(OrderedTest.objects.filter(accession_id=_id(accession))).order_by(
        specimen_print_order(), "pk"
    )


def specimen_orders(specimen):
    """Every order of `specimen` (a Specimen or its id), cancelled ones too, as placed."""
    return with_order_details(OrderedTest.objects.filter(specimen_id=_id(specimen))).order_by("pk")


class DaysBetween(Func):
    """The whole days from the second date to the first (PostgreSQL's date minus date)."""

    arg_joiner = " - "
    template = "(%(expressions)s)"
    output_field = IntegerField()


def with_frozen_test(queryset):
    """`queryset` of orders with the aliases `frozen_name` and `frozen_code` (the test's name and
    code in the revision ordered, as the pages show them) and `frozen_test`, a key sorting by that
    name and then code."""
    return queryset.alias(
        frozen_name=KeyTextTransform("name", KeyTransform("test", "test_revision__content")),
        frozen_code=KeyTextTransform("code", KeyTransform("test", "test_revision__content")),
    ).alias(frozen_test=Row(F("frozen_name"), F("frozen_code")))


def open_orders(today=None):
    """Orders a section still has to work (ordered or in progress) on accessions that are not
    cancelled, each with `days_waiting`, the whole days from the laboratory's day of receipt to
    `today` (the laboratory's today by default), both in the laboratory's zone (accessions.days).
    The alias `queue` sorts STAT before routine, then by receipt, oldest first, whatever the
    receipt dates; with_frozen_test's aliases are there too."""
    today = today or laboratory_today()
    received_day = TruncDate("accession__received_at", tzinfo=laboratory_zone())
    queryset = with_order_details(
        OrderedTest.objects.filter(status__in=OPEN_STATUSES).exclude(
            accession__status=Status.CANCELLED
        )
    )
    return (
        with_frozen_test(queryset)
        .select_related("specimen__subject__pool")
        .alias(
            specimen_order=specimen_print_order(),
            urgency=Case(When(priority=Priority.STAT, then=Value(0)), default=Value(1)),
        )
        .alias(queue=Row(F("urgency"), F("accession__received_at")))
        .annotate(days_waiting=DaysBetween(Value(today, output_field=DateField()), received_day))
    )


def section_worklist(section, today=None):
    """The open orders of `section` (a Section or its id): those of its tests (the section the
    test belongs to now), most urgent first (STAT, then the oldest received), each with
    `days_waiting` (open_orders)."""
    return open_orders(today).filter(test__section_id=_id(section)).order_by("queue", "pk")


def worklist_sections():
    """Active sections, and retired ones that still have open orders, each with `open_count` and
    `stat_count`, by name."""
    counts = {
        row["test__section_id"]: row
        for row in OrderedTest.objects.filter(status__in=OPEN_STATUSES)
        .exclude(accession__status=Status.CANCELLED)
        .values("test__section_id")
        .annotate(open_count=Count("pk"), stat_count=Count("pk", filter=Q(priority=Priority.STAT)))
    }
    sections = list(
        Section.objects.filter(Q(is_active=True) | Q(pk__in=list(counts))).order_by("name", "pk")
    )
    for section in sections:
        row = counts.get(section.pk, {})
        section.open_count = row.get("open_count", 0)
        section.stat_count = row.get("stat_count", 0)
    return sections


def days_since_receipt(accession, today=None):
    """Whole days from the laboratory's day of receipt to `today` (the laboratory's today by
    default), both in the laboratory's zone (accessions.days)."""
    today = today or laboratory_today()
    return (today - laboratory_date(accession.received_at)).days


class OrderForEntry(NamedTuple):
    order: OrderedTest
    components: list  # catalog.revisions.RevisionComponent, in print order


def order_for_entry(order):
    """`order` (an OrderedTest or its id) with its details, and the components its frozen test
    revision lists, in print order: the lines a result is entered against. None when there is no
    such order."""
    found = with_order_details(OrderedTest.objects.filter(pk=_id(order))).first()
    if found is None:
        return None
    return OrderForEntry(found, revision_components(found.test_revision))


def _reporting():
    return Exists(Component.objects.filter(test_id=OuterRef("pk"), is_active=True))


def offered_tests(specimen):
    """The tests an order form offers for `specimen` (with its subject read along): (those the
    catalog offers for the animal's species as copied on the accession and that accept the
    specimen's type, the other active tests that report something, which are ordered only with a
    reason). A test of a retired section takes no new order and is in neither (it is moved to an
    active section first). Each queryset is by name, with the section and current revision read
    along."""
    inside = (
        orderable_tests(
            species=specimen.subject.species_id, specimen_type=specimen.specimen_type_id
        )
        .filter(section__is_active=True)
        .order_by("name", "pk")
    )
    outside = (
        Test.objects.filter(
            _reporting(), is_active=True, current_revision__isnull=False, section__is_active=True
        )
        .exclude(pk__in=inside.values("pk"))
        .select_related("section", "current_revision")
        .order_by("name", "pk")
    )
    if specimen.subject.is_pool:
        count = specimen.subject.pool.revisions.latest("number").member_count
        eligible = Q(current_revision__content__test__pool_member_limit__gte=count)
        inside, outside = inside.filter(eligible), outside.filter(eligible)
    return inside, outside


def active_test_ids(specimen):
    """Ids of the tests ordered on `specimen` and not cancelled."""
    return set(
        OrderedTest.objects.filter(specimen_id=_id(specimen))
        .exclude(status=OrderStatus.CANCELLED)
        .values_list("test_id", flat=True)
    )
