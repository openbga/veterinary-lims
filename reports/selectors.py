"""Reads of released reports that pages, the dashboards and later items (the client portal) share.

- accession_versions(accession): an accession's versions, oldest first, each with `is_current`
  (the latest: what the accession's report reads now), `replaced_by` (the code of the version
  that replaced it, or ""), and who released it and when as its release details keep them.
  current_version(accession): the latest, or None.
- version_reading(pk): one version with its frozen copy and release details read and parsed.
- version_file(pk): (filename, PDF bytes, its SHA-256) of one version.
- unreleased_accessions(): accessions that are not cancelled with a reviewed order that no
  released version reports as reviewed, each with `oldest_unreleased_review`, the time of the
  earliest accepting review among those orders. unreleased_figures(): their count and that
  oldest time from one aggregate query: the dashboard's Reviewed, not yet released, equal to the
  Accessions list filtered with report=unreleased (unreleased_url).
- with_final(queryset) / without_final(queryset): accessions with or without a final version.
- register_list_filter() / register_specimen_filter(): the Accessions list's filter Report
  (Reviewed, not yet released) and the Specimens list's filter Final report (on an accession
  with a final version or without one), which the dashboard figures open (reports.dashboard).
- reported_status(accession): Preliminary or Final, the status released versions give the
  accession (None before the first), which accessions.orders.follow_orders asks.

These read; they check no role. The caller has checked the reader (reports.permissions).
"""

import json
from typing import NamedTuple
from urllib.parse import urlencode

from django import forms
from django.db.models import Count, Exists, Min, OuterRef, Subquery
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from accessions.models import Accession, Status
from accessions.order_models import OrderedTest, OrderStatus
from results.review_models import Decision, Review

from .display import moment
from .models import Kind, ReportedOrder, ReportVersion

LIST_FILTER = "report"
UNRELEASED = "unreleased"


def _id(record):
    return getattr(record, "pk", record)


def accession_versions(accession, *, versions=None):
    """The versions of `accession` (an Accession or its id), oldest first, without their copy or
    PDF, each with `is_current`, `replaced_by` (see the module), and, from its stored release
    details, `released_by_name` (who released it, as released) and `released_shown` (when, to the
    second with the offset kept, reports.display.moment). One query."""
    if versions is None:
        versions = ReportVersion.objects.all()
    versions = list(
        versions.filter(accession_id=_id(accession))
        .defer(None)
        .defer("content", "pdf")
        .order_by("number")
    )
    for index, version in enumerate(versions):
        later = versions[index + 1] if index + 1 < len(versions) else None
        version.is_current = later is None
        version.replaced_by = later.code if later is not None else ""
        details = json.loads(version.release)
        version.released_by_name = details["released_by"]
        version.released_shown = moment(details["released_at"])
    return versions


def current_version(accession):
    """The latest version of `accession`, or None."""
    return (
        ReportVersion.objects.filter(accession_id=_id(accession))
        .select_related("released_by")
        .order_by("-number")
        .first()
    )


class VersionReading(NamedTuple):
    version: ReportVersion  # with its accession and who released it read along
    content: dict  # the frozen copy (reports.content)
    release: dict  # the release's details: code, number, kind, released_at, released_by, replaces
    replaced_by: str  # the code of the version that replaced it, or "" for the current one


def version_reading(pk):
    """The version with this id, its copy and release details parsed, and the version that
    replaced it; None when there is none. Two queries."""
    version = (
        ReportVersion.objects.filter(pk=_id(pk))
        .defer("pdf")
        .select_related("accession", "released_by")
        .first()
    )
    if version is None:
        return None
    later = (
        ReportVersion.objects.filter(accession_id=version.accession_id, number=version.number + 1)
        .values_list("code", flat=True)
        .first()
    )
    return VersionReading(
        version, json.loads(version.content), json.loads(version.release), later or ""
    )


def version_file(pk):
    """(filename, PDF bytes, SHA-256) of the version with this id, or None."""
    found = (
        ReportVersion.objects.filter(pk=_id(pk)).values_list("code", "pdf", "pdf_sha256").first()
    )
    if found is None:
        return None
    code, data, digest = found
    return f"{code}.pdf", bytes(data), digest


# --- The accession's status ---------------------------------------------------------------------


def _reported(version_id, *states):
    """Whether the order (OuterRef pk) is among those the version reports (in one of `states`,
    when given)."""
    rows = ReportedOrder.objects.filter(order_id=OuterRef("pk"), version_id=version_id)
    if states:
        rows = rows.filter(state__in=states)
    return Exists(rows)


def orders_since(accession, version_id):
    """The orders of `accession` (an Accession or its id) that the version with this id does not
    report: those ordered after it was released."""
    return OrderedTest.objects.filter(accession_id=_id(accession)).exclude(_reported(version_id))


def latest_version(accession):
    """{"pk", "number", "code", "kind"} of the latest version of `accession`, or None."""
    return (
        ReportVersion.objects.filter(accession_id=_id(accession))
        .order_by("-number")
        .values("pk", "number", "code", "kind", "amendment_id")
        .first()
    )


def reported_status(accession):
    """What released versions make of the status of `accession` (an Accession or its id), for the
    accession's one status rule (accessions.orders.follow_orders, which calls it under the
    accession's lock): None while no version is released; Final while the latest version is
    final and every order placed since it was released is cancelled (none, mostly: reviewed
    results never change before an amendment, and orders are never deleted); Preliminary
    otherwise, from an order placed after a final version until a version reports it. Specimens
    do not decide it: a specimen added after a final version takes no report until a test on it
    is reviewed (reports.services.refusals)."""
    latest = latest_version(accession)
    if latest is None:
        return None
    if latest["kind"] == Kind.FINAL:
        if not orders_since(accession, latest["pk"]).exclude(status=OrderStatus.CANCELLED).exists():
            return Status.AMENDED if latest["amendment_id"] else Status.FINAL
    return Status.PRELIMINARY


def register_reported_status(app):
    """Let the accession's status rule ask reported_status (accessions.orders) while `app` (this
    app's name) is installed."""
    from accessions.orders import register_reported_status as register

    register(reported_status, app=app)


# --- Reviewed, not yet released -----------------------------------------------------------------


def unreported_reviews():
    """One acceptance per currently reviewed order, absent from all released versions."""
    later = Review.objects.filter(order_id=OuterRef("order_id"), number__gt=OuterRef("number"))
    reported = ReportedOrder.objects.filter(review_id=OuterRef("pk"))
    return Review.objects.filter(
        ~Exists(later),
        ~Exists(reported),
        decision=Decision.ACCEPTED,
        order__status=OrderStatus.REVIEWED,
    )


def unreported_orders():
    """Orders whose most recent acceptance is not yet reported."""
    return OrderedTest.objects.filter(pk__in=unreported_reviews().values("order_id"))


def _oldest_unreleased_review():
    return Subquery(
        unreported_reviews()
        .filter(order__accession_id=OuterRef("pk"))
        .order_by()
        .values("order__accession_id")
        .annotate(oldest=Min("reviewed_at"))
        .values("oldest")
    )


def only_unreleased(queryset):
    """`queryset` of accessions narrowed to those of unreleased_accessions, each with
    `oldest_unreleased_review`."""
    return (
        queryset.exclude(status=Status.CANCELLED)
        .filter(Exists(unreported_orders().filter(accession_id=OuterRef("pk"))))
        .annotate(oldest_unreleased_review=_oldest_unreleased_review())
    )


def unreleased_accessions():
    """Accessions that are not cancelled with a reviewed order no released version reports, each
    with `oldest_unreleased_review`."""
    return only_unreleased(Accession.objects.all())


class Figure(NamedTuple):
    count: int
    oldest: object  # the earliest accepting review among their unreported orders, or None


def unreleased_figures():
    """Reviewed, not yet released: how many accessions unreleased_accessions gives and the
    earliest of their unreported reviews, from one aggregate query."""
    totals = unreleased_accessions().aggregate(
        count=Count("pk"), oldest=Min("oldest_unreleased_review")
    )
    return Figure(totals["count"], totals["oldest"])


def unreleased_url():
    """The Accessions list's address showing exactly unreleased_accessions()."""
    return f"{reverse('accessions:list')}?{urlencode({LIST_FILTER: UNRELEASED})}"


def _final():
    return Exists(ReportVersion.objects.filter(accession_id=OuterRef("pk"), kind=Kind.FINAL))


def with_final(queryset):
    """`queryset` of accessions narrowed to those with a final version."""
    return queryset.filter(_final())


def without_final(queryset):
    """`queryset` of accessions narrowed to those with no final version."""
    return queryset.exclude(_final())


def _apply(queryset, value):
    if value == UNRELEASED:
        return only_unreleased(queryset)
    return queryset


def register_list_filter(app):
    """Add the filter Report to the Accessions list (accessions.forms.register_list_filter), used
    while `app` (this app's name) is installed."""
    from accessions.forms import register_list_filter as register

    register(
        LIST_FILTER,
        forms.ChoiceField(
            required=False,
            choices=[("", _("Any report")), (UNRELEASED, _("Reviewed, not yet released"))],
            label=_("Report"),
            help_text=_(
                "Reviewed, not yet released: a test whose latest acceptance is still to report."
            ),
        ),
        _apply,
        app=app,
    )


FINAL_FILTER = "final_report"
WITHOUT_FINAL = "no"
WITH_FINAL = "yes"


def _apply_final(queryset, value):
    """`queryset` of specimens narrowed to those on an accession with a final version (yes) or
    without one (no)."""
    final = Exists(
        ReportVersion.objects.filter(accession_id=OuterRef("accession_id"), kind=Kind.FINAL)
    )
    if value == WITH_FINAL:
        return queryset.filter(final)
    if value == WITHOUT_FINAL:
        return queryset.exclude(final)
    return queryset


def register_specimen_filter(app):
    """Add the filter Final report to the Specimens list (accessions.specimen_list.
    register_list_filter), used while `app` (this app's name) is installed."""
    from accessions.specimen_list import register_list_filter as register

    register(
        FINAL_FILTER,
        forms.ChoiceField(
            required=False,
            choices=[
                ("", _("Released or not")),
                (WITHOUT_FINAL, _("No final report")),
                (WITH_FINAL, _("Final report released")),
            ],
            label=_("Final report"),
            help_text=_("Whether the accession has a final report version released."),
        ),
        _apply_final,
        app=app,
    )
