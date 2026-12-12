"""Read-only coverage check for the cutover to personal authorization."""

from collections import Counter, defaultdict

from django.core.management.base import BaseCommand, CommandError

from accessions.models import Status
from accessions.order_models import OrderedTest, OrderStatus
from authorizations.models import Action
from authorizations.permissions import current, with_prerequisites
from catalog.models import Test
from core.concurrency import one_reading
from results.models import ResultRevision
from results.selectors import entry_progress


def _staff():
    """Eligible people by scope and action, all from the transaction's snapshot."""
    rights = defaultdict(set)
    for row in with_prerequisites(current()).filter(staff_role=True):
        scope = (row.test_id, row.section_id)
        if row.action in (Action.ENTRY, Action.BOTH) and row.entry_role:
            rights[scope, Action.ENTRY].add(row.user_id)
        if row.action in (Action.REVIEW, Action.BOTH) and row.review_capability:
            rights[scope, Action.REVIEW].add(row.user_id)
        if row.action == Action.CERTIFICATION:
            rights[scope, Action.CERTIFICATION].add(row.user_id)
    return rights


def _gaps(rights, revision, *, authors=(), complete=False, ready=False):
    if revision is None:
        return "missing catalog revision"
    test = (revision.test_id, None)
    section = (None, revision.content["test"]["section"]["id"])
    entrants = rights[test, Action.ENTRY] | rights[section, Action.ENTRY]
    reviewers = rights[test, Action.REVIEW] | rights[section, Action.REVIEW]
    if revision.official_form is not None:
        entrants &= rights[test, Action.CERTIFICATION]
        reviewers &= rights[test, Action.CERTIFICATION]
    reviewers.difference_update(authors)
    if not complete and not entrants:
        return "missing entry coverage"
    # Completion requires entry authority, but completing existing lines does not make
    # someone a value author. Only work still needing values needs two distinct people.
    needs_values = not (ready or complete)
    if not reviewers or (needs_values and len(entrants | reviewers) < 2):
        return "missing independent review coverage"
    return ""


def coverage():
    """Counts only. Keep account details and accession and specimen identifiers out of output."""
    rights = _staff()
    tests = Test.objects.filter(is_active=True).select_related("current_revision")
    orders = entry_progress(
        OrderedTest.objects.exclude(status__in=(OrderStatus.CANCELLED, OrderStatus.REVIEWED))
        .exclude(accession__status=Status.CANCELLED)
        .select_related("test_revision")
    )
    authors = defaultdict(set)
    for order_id, user_id in (
        ResultRevision.objects.filter(result__order__in=orders)
        .order_by()
        .values_list("result__order_id", "changed_by_id")
        .distinct()
    ):
        authors[order_id].add(user_id)
    missing = Counter()
    for test in tests:
        if gap := _gaps(rights, test.current_revision):
            missing[test.code, gap] += 1
    for order in orders:
        gap = _gaps(
            rights,
            order.test_revision,
            authors=authors[order.pk],
            complete=order.status == OrderStatus.COMPLETE,
            ready=order.is_ready,
        )
        if gap:
            missing[order.test_code, f"outstanding order with {gap}"] += 1
    return len(tests), len(orders), missing


class Command(BaseCommand):
    help = "Check current entry and independent review coverage for tests and outstanding orders."

    def handle(self, *args, **options):
        with one_reading():
            tests, orders, missing = coverage()
        self.stdout.write(f"Checked {tests} active tests and {orders} outstanding orders.")
        for (code, gap), total in sorted(missing.items()):
            self.stdout.write(f"{code} · {gap} ({total})")
        if missing:
            raise CommandError(
                "Incomplete staff coverage. Check roles, review capability, personal grants "
                "and official test certifications."
            )
        self.stdout.write("No gaps found.")
