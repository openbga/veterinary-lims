"""The public case projection and the private links that protect its approvals."""

from django.core.exceptions import ValidationError
from django.db.models import Exists, OuterRef

from results.case_models import CaseApproval, CaseSummary
from results.case_selectors import approved_cases

from .models import ReportedOrder


def signed_cases(accession_id):
    """Read each case once. Only a current signature can contribute summary text."""
    from .content import instant

    cases = list(
        approved_cases().filter(order__accession_id=accession_id).select_related("first_finding")
    )
    approvals = (
        CaseApproval.objects.filter(pk__in=[case.current_approval for case in cases])
        .select_related("summary", "sign_off")
        .in_bulk()
    )
    data = {}
    for case in cases:
        approval = approvals.get(case.current_approval)
        data[case.order_id] = {
            "first_recorded_at": instant(case.first_recorded_at),
            "summary": {
                "approval": approval.pk,
                "id": approval.summary_id,
                "text": approval.summary.text,
                "signed_by": approval.sign_off.signer_name,
                "signed_at": instant(approval.sign_off.signed_at),
            }
            if approval
            else None,
        }
    return data


def approval_ids(content):
    """Bind ReportedOrder to the exact signature in the version."""
    return {
        test["order"]: summary["approval"]
        for specimen in content["specimens"]
        for test in specimen["tests"]
        if (summary := test.get("case", {}).get("summary"))
    }


def _reported():
    return (
        ReportedOrder.objects.filter(case_approval__isnull=False)
        .order_by("order_id", "-version__number")
        .distinct("order_id")
    )


def summary_policy(order):
    """Even if a later preliminary omits a summary, changing printed wording needs authority."""
    released = (
        _reported().filter(order=order).values_list("case_approval__summary_id", flat=True).first()
    )
    if not released:
        return False, None
    from .amendments import _current

    instruction = _current(order.accession_id).first()
    if instruction and released in instruction.case_summaries:
        return False, instruction.pk
    return True, None


def candidates(accession_id):
    """The last wording disclosed for each case, always in this accession."""
    return {
        row.case_approval.summary_id: row.case_approval.summary
        for row in _reported()
        .filter(order__accession_id=accession_id)
        .select_related(
            "case_approval__summary__case__order__specimen",
            "case_approval__summary__case__order__test_revision",
        )
    }


def selected(page, ids):
    if (
        not isinstance(ids, (list, tuple, set))
        or any(type(key) is not int for key in ids)
        or set(ids) - page.case_summaries.keys()
    ):
        raise ValidationError("Choose only a released summary from this accession.")
    return sorted(set(ids))


def summaries_corrected(instruction):
    """Whether a summary `instruction` names has a later entry on its case: a correction made
    under it, which only a release closes."""
    if not instruction.case_summaries:
        return False
    later = CaseSummary.objects.filter(case_id=OuterRef("case_id"), number__gt=OuterRef("number"))
    return (
        CaseSummary.objects.filter(pk__in=instruction.case_summaries).filter(Exists(later)).exists()
    )


def summary_changes(instruction):
    """A correction needs different text and a current independent approval."""
    if not instruction.case_summaries:
        return [], True
    changes = []
    previous = CaseSummary.objects.filter(pk__in=instruction.case_summaries).select_related(
        "case__order__specimen", "case__order__test_revision"
    )
    current = signed_cases(instruction.base.accession_id)
    for original in previous:
        order = original.case.order
        summary = current.get(order.pk, {}).get("summary")
        if summary and summary["text"] != original.text:
            changes.append(f"{order.specimen.display_code} — {order.test_code} / Case summary")
    return changes, len(changes) == len(instruction.case_summaries)
