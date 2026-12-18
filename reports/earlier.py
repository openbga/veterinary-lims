"""Earlier results from this laboratory's current releases.

The caller has checked staff access and reads in the page snapshot or under the
release locks. Use relational facts for eligibility, including 'not done' and
the effective review. Read the actual values only from the chosen frozen copies.
"""

import json
from collections import defaultdict
from datetime import date

from django.db.models import Exists, F, Func, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce

from accessions.models import Status, SubjectKind
from accessions.order_models import OrderStatus
from accessions.specimen_selectors import received_specimens
from results import sources
from results.models import Result
from results.review_models import Decision, Review

from .content import FORMAT_WITH_EARLIER
from .models import Amendment, ReportedState, ReportVersion

LIMIT = 3
RECIPIENTS = (
    "Earlier results cannot be included with additional recipients. "
    "Their access covers this version alone."
)
CHANGED = (
    "The report or its earlier results changed. Check the new preview before releasing again. "
    "Nothing was released."
)


def eligible():
    """One row per released line, never a fallback to a replaced version.

    An accession under an open amendment (neither released nor withdrawn,
    reports.amendments) is left out. The amended successor, once issued,
    qualifies in its own right; a withdrawn amendment leaves its base current.
    """
    latest = ReportVersion.objects.filter(accession_id=OuterRef("order__accession_id"))
    reviews = Review.objects.filter(order_id=OuterRef("order_id"))
    under_amendment = Amendment.objects.filter(
        base__accession_id=OuterRef("order__accession_id"),
        successor__isnull=True,
        withdrawal__isnull=True,
    )
    rows = (
        Result.objects.filter(
            not_done_reason="",
            order__status=OrderStatus.REVIEWED,
            order__specimen__subject__kind=SubjectKind.ANIMAL,
            order__specimen__subject__animal_id__isnull=False,
            order__reported_in__state=ReportedState.REVIEWED,
            order__reported_in__version_id=Subquery(latest.order_by("-number").values("pk")[:1]),
            order__reported_in__review__decision=Decision.ACCEPTED,
            order__reported_in__review_id=Subquery(reviews.order_by("-number").values("pk")[:1]),
        )
        .exclude(order__accession__status=Status.CANCELLED)
        .exclude(Exists(under_amendment))
        .annotate(
            animal_id=F("order__specimen__subject__animal_id"),
            accession_id=F("order__accession_id"),
            version_id=F("order__reported_in__version_id"),
            review_id=F("order__reported_in__review_id"),
        )
    )
    # Use the same registered attribution as read_accession. The review id
    # belongs to the outer Result query, outside the provider's source query.
    review_ids = Review.objects.filter(pk=OuterRef(OuterRef("review_id"))).values("pk")
    for provider in sources.PROVIDERS.values():
        rows = rows.filter(~Exists(provider.names(review_ids)))
    return rows


def _candidates(rows):
    # The immutable identifier before the first dot is the received specimen,
    # even for a descendant several generations down (accessions.numbering).
    root = Func(OuterRef("order__specimen__code"), Value("."), Value(1), function="split_part")
    received = received_specimens().filter(code=root).order_by()
    return (
        rows.annotate(
            day=Coalesce(
                Subquery(received.values("collected_on")[:1]), "order__accession__collected_on"
            ),
            component_code=F("component__code"),
            choice_list_id=F("choice__choice_list_id"),
            animal_number=F("order__specimen__subject__animal__number"),
            demo_specimen=F("order__specimen__is_demonstration"),
        )
        .order_by(
            "-day",
            "-order__accession__received_at",
            "-order__reported_in__version__released_at",
            "-pk",
        )
        .values_list(
            "pk",
            "accession_id",
            "animal_id",
            "animal_number",
            "demo_specimen",
            "version_id",
            "review_id",
            "order_id",
            "component_id",
            "component_code",
            "day",
            "kind",
            "unit_id",
            "unit_symbol",
            "choice_list_id",
            named=True,
        )
    )


def _frozen_lines(rows):
    """Yield qualifying rows and their original values in each report's print order."""
    requested = {(row.version_id, row.order_id, row.component_code): row for row in rows}
    versions = (
        ReportVersion.objects.filter(pk__in={row.version_id for row in requested.values()})
        .defer(None)
        .defer("pdf")
    )
    for version in versions:
        content = json.loads(version.content)
        released_on = json.loads(version.release)["released_at"][:10]
        animals = {animal["place"]: animal["number"] for animal in content.get("animals", ())}
        for specimen in content.get("specimens", ()):
            for test in specimen["tests"]:
                if test["state"] != ReportedState.REVIEWED or test.get("performing_laboratory"):
                    continue
                for line in test["lines"]:
                    row = requested.get((version.pk, test["order"], line["code"]))
                    if (
                        not row
                        or animals.get(specimen.get("animal")) != row.animal_number
                        or specimen["collected_on"] != row.day.isoformat()
                        or line.get("unit", "") != row.unit_symbol
                    ):
                        continue
                    # Copy only the original test line, never a comparison recursively.
                    value = {
                        "report": version.code,
                        "kind": version.kind_label,
                        "released_on": released_on,
                        "version_id": version.pk,
                        "content_sha256": version.content_sha256,
                        "review_id": row.review_id,
                        "order_id": row.order_id,
                        "component_id": row.component_id,
                        "collected_on": specimen["collected_on"],
                        "specimen": specimen["code"],
                        "statement": specimen.get("received_statement")
                        or specimen.get("statement", ""),
                        "test": test["code"],
                        "line": line["code"],
                        "value": line["value"],
                        "unit": line.get("unit", ""),
                        "demo": row.demo_specimen or line.get("demo", False),
                    }
                    yield row, value


def animal_values(rows):
    """Keep each frozen report's specimen, test and line order, even when filtered."""
    grouped = defaultdict(list)
    for row, value in _frozen_lines(_candidates(rows).order_by()):
        grouped[row.accession_id].append(value)
    return grouped


def _winners(accession, targets):
    """Up to LIMIT earlier values per target. A target is (order, lines, collection day).

    Different specimens of an accession can have different dates or units.
    Stream metadata in collection order and load only the winning reports.
    """
    wanted = defaultdict(list)
    for order, lines, day in targets:
        subject = order.specimen.subject
        if not subject.animal_id or subject.kind != SubjectKind.ANIMAL:
            continue
        for component, result in lines:
            if result and result.is_not_done:
                continue
            symbol = result.unit_symbol if result else component.unit_symbol
            key = (
                subject.animal_id,
                component.component_id,
                component.kind,
                component.unit_id,
                symbol,
                component.choice_list_id,
            )
            wanted[key].append((day, (order.pk, component.code)))
    if not wanted:
        return {}
    rows = (
        eligible()
        .filter(
            animal_id__in={key[0] for key in wanted},
            component_id__in={key[1] for key in wanted},
            order__accession__submitter_id=accession.submitter_id,
            order__accession__submitter_site_id=accession.submitter_site_id,
        )
        .exclude(accession_id=accession.pk)
    )
    winners = defaultdict(list)
    remaining = sum(map(len, wanted.values()))
    for row in _candidates(rows).iterator():
        key = (
            row.animal_id,
            row.component_id,
            row.kind,
            row.unit_id,
            row.unit_symbol,
            row.choice_list_id,
        )
        for day, target in wanted.get(key, ()):
            if row.day < day and len(winners[target]) < LIMIT:
                winners[target].append(row)
                if len(winners[target]) == LIMIT:
                    remaining -= 1
        if remaining == 0:
            break
    return winners


def recent(accession, targets):
    winners = _winners(accession, targets)
    selected = {row.pk: row for group in winners.values() for row in group}
    values = {row.pk: value for row, value in _frozen_lines(selected.values())}
    earlier = {
        target: [values[row.pk] for row in group if row.pk in values]
        for target, group in winners.items()
    }
    sources_used = {
        row.accession_id: row.version_id for row in selected.values() if row.pk in values
    }
    return earlier, sources_used


def _targets(reading):
    days = {
        test["order"]: date.fromisoformat(specimen["collected_on"])
        for specimen in reading.content["specimens"]
        for test in specimen["tests"]
    }
    return (
        (order, [line for line in lines if line.result], days[order.pk])
        for order, lines in reading.comparison_orders
    )


def available(reading):
    """Decide whether to offer a preview without reading the source copies."""
    return bool(_winners(reading.accession, _targets(reading)))


def attach(reading):
    """Add comparisons to an expressly requested preview or release. Return
    {source accession id: version id} for locking and audit.
    """
    selected, used = recent(reading.accession, _targets(reading))
    if used:
        reading.content["format"] = FORMAT_WITH_EARLIER
        for specimen in reading.content["specimens"]:
            for test in specimen["tests"]:
                for line in test.get("lines", ()):
                    if values := selected.get((test["order"], line["code"])):
                        line["earlier"] = values
    return used
