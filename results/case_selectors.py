"""Read an order's case, under the accession lock or in one staff page snapshot.

Specimen lineage and the catalog revision ordered, not today's catalog, determine which
section results this summary covers. No client-supplied list of links is accepted.
"""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db.models import BigIntegerField, Exists, F, Func, OuterRef, Subquery

from accessions.days import laboratory_date
from accessions.order_models import OrderStatus
from accessions.specimen_selectors import specimens_with_lineage
from catalog.models import ResultKind
from catalog.revisions import revision_components
from core import signoffs

from . import order_images, signout
from .case_models import CaseApproval, CaseDisposition, CaseSummary, NecropsyCase
from .models import OrderComment, OrderFileRevision, ResultRevision
from .review_selectors import reviewed_by
from .selectors import accession_results

BODY_CODE = "BODY"
UNAVAILABLE = (
    "Open a case before entering any results on a received BODY order with one text component."
)
STALE = "This case changed. Check the current record and try again."
WAITING = "Wait for independent approval of the findings and all linked section results."
AUTHOR = (
    "Someone who did not enter or change these findings, section results or summaries must sign."
)
LOCKED = "Ask a supervisor to select the released summary in an amendment before changing it."
SIGNED = "The current summary and section results have already been signed."


def can_open(order):
    """BODY is the laboratory's stable specimen type code. Labels may change."""
    if (
        order.status != OrderStatus.ORDERED
        or order.accession.is_cancelled
        or order.specimen.parent_id
        or not order.specimen.is_testable
        or order.specimen.specimen_type.code != BODY_CODE
    ):
        return False
    components = revision_components(order.test_revision)
    return len(components) == 1 and components[0].kind == ResultKind.TEXT


def identity(order):
    return {
        "order": order.pk,
        "order_revision": order.revision,
        "test_revision": order.test_revision_id,
        "specimen": order.specimen_id,
        "specimen_revision": order.specimen.revision,
        "subject": order.specimen.subject_id,
        "animal": order.specimen.subject.animal_label,
        "accession": order.accession_id,
        "accession_revision": order.accession.revision,
    }


def check_receipt(proposed, locked):
    """A correction cannot move receipt after a case's latest disposition."""
    current = CaseDisposition.objects.filter(case_id=OuterRef("pk")).order_by("-number")
    if (
        NecropsyCase.objects.filter(order__accession=locked)
        .alias(disposition_day=Subquery(current.values("date")[:1]))
        .filter(disposition_day__lt=laboratory_date(proposed.received_at))
        .exists()
    ):
        raise ValidationError({"received_at": "Receipt cannot follow a recorded disposition date."})


def opening_claim(actor, order):
    return signout.claim(actor, order, {"open_case": identity(order)})


def approved_cases():
    """One shared PostgreSQL rule for display, queues, sign-out and report release."""
    return NecropsyCase.objects.annotate(
        current_approval=Func(
            F("pk"), function="results_case_approval", output_field=BigIntegerField()
        )
    )


def awaiting_summary():
    """An OrderedTest expression. A gross review alone does not close a case."""
    return Exists(approved_cases().filter(order_id=OuterRef("pk"), current_approval__isnull=True))


def _section(order):
    return order.test_revision.content["test"]["section"]


@dataclass(frozen=True)
class CaseReading:
    case: NecropsyCase
    summary: CaseSummary | None
    disposition: CaseDisposition | None
    approval: CaseApproval | None
    sections: list
    specimens: list
    evidence: list
    authors: set
    locked: bool
    amendment: int | None

    @property
    def order(self):
        return self.case.order

    @property
    def signed(self):
        return self.case.current_approval is not None

    def display_sections(self):
        """Render the reviewed copies. The signed facts keep their exact manifest, never bytes."""
        pictured = [row["order"] for row in self.sections if row["images"]]
        if not pictured:
            return self.sections
        copies = order_images.approved_images(reviewed_by(pictured))
        return [{**row, "pictures": copies.get(row["order"], [])} for row in self.sections]

    def refusal(self, actor):
        if self.signed:
            return SIGNED
        if not self.summary:
            return "Record a summary before sign-out."
        if not self.evidence:
            return WAITING
        if actor.pk in self.authors:
            return AUTHOR
        return None

    def facts(self):
        return {
            **identity(self.order),
            "case": self.case.pk,
            "first_finding": self.case.first_finding_id,
            "summary": self.summary.pk if self.summary else None,
            "text": self.summary.text if self.summary else "",
            "author": self.summary.recorded_by_id if self.summary else None,
            "previous_approval": self.approval.pk if self.approval else None,
            "amendment": self.amendment,
            "reviews": self.evidence,
            "sections": self.sections,
        }

    def claim(self, actor, action):
        if action == "disposition":
            facts = {
                **identity(self.order),
                "case": self.case.pk,
                "previous": self.disposition.pk if self.disposition else None,
            }
        else:
            facts = self.facts()
        return signout.claim(actor, self.order, {action: facts})


def _sections(order, specimens):
    """The exact reviewed records which can inform this sign-out, in order of order ID."""
    from reports.content import printed_result

    orders = sorted(
        (
            (item, lines)
            for item, lines in accession_results(order.accession_id)
            if item.pk == order.pk
            or (
                item.specimen_id in specimens
                and item.status != OrderStatus.CANCELLED
                and _section(item)["id"] != _section(order)["id"]
            )
        ),
        key=lambda pair: pair[0].pk,
    )
    ids = [item.pk for item, _ in orders]
    reviews = reviewed_by(ids)
    comments = dict(OrderComment.objects.filter(order_id__in=ids).values_list("order_id", "text"))
    authors = set(
        ResultRevision.objects.filter(result__order_id__in=ids).values_list(
            "changed_by_id", flat=True
        )
    )
    authors.update(
        OrderFileRevision.objects.filter(
            file__order_id__in=ids, file__rendition__isnull=False
        ).values_list("changed_by_id", flat=True)
    )
    rows, evidence = [], []
    ready = True
    for item, lines in orders:
        review = reviews.get(item.pk)
        values = []
        if review:
            for line in lines:
                result = line.result
                if not result:
                    ready = False
                    continue
                printed = printed_result(result)
                if printed.get("identification_pending"):
                    ready = False
                values.append(
                    {
                        "id": result.pk,
                        "revision": result.revision,
                        "name": line.component.name,
                        **printed,
                    }
                )
            if item.pk == order.pk and not review.sign_off_id:
                ready = False
            evidence.append(
                [item.pk, item.specimen_id, item.test_revision_id, _section(item)["id"], review.pk]
            )
        else:
            ready = False
        rows.append(
            {
                "order": item.pk,
                "specimen": item.specimen.display_code,
                "section": _section(item)["name"],
                "test": item.test_name,
                "code": item.test_code,
                "review": review.pk if review else None,
                "images": (review.image_manifest or []) if review else [],
                "comment": comments.get(item.pk, "") if review else "",
                "lines": values,
            }
        )
    return rows, evidence if ready else [], authors


def case_reading(order):
    """The caller has checked staff access. Read the current draft and approvals separately."""
    from reports.case_records import summary_policy

    case = approved_cases().filter(order=order).select_related("first_finding__changed_by").first()
    if not case:
        return None
    case.order = order
    specimens = {
        row.specimen.pk: row.specimen
        for row in specimens_with_lineage(order.accession_id)
        if row.parent
        and row.received.pk == order.specimen_id
        and row.specimen.subject_id == order.specimen.subject_id
    }
    rows, evidence, authors = _sections(order, specimens)
    summaries = CaseSummary.objects.filter(case=case)
    authors.update(summaries.values_list("recorded_by_id", flat=True))
    latest = summaries.select_related("recorded_by").order_by("-number").first()
    approval = (
        CaseApproval.objects.filter(summary__case=case)
        .select_related("sign_off", "summary")
        .order_by("-pk")
        .first()
    )
    if approval and not signoffs.intact(approval.sign_off):
        raise ValueError("The saved case sign-off does not match its checksum.")
    disposition = (
        CaseDisposition.objects.filter(case=case)
        .select_related("recorded_by")
        .order_by("-number")
        .first()
    )
    locked, amendment = summary_policy(order)
    return CaseReading(
        case,
        latest,
        disposition,
        approval,
        rows,
        list(specimens.values()),
        evidence,
        authors,
        locked,
        amendment,
    )
