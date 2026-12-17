"""A new add-on is reported as ordinary work, separately from an amendment."""

from accessions.add_ons import ReportState
from accessions.order_models import OrderedTest, OrderStatus, RequestedBy

from .models import Kind, ReportedOrder, ReportedState
from .selectors import latest_version

FINAL_REQUIRED = (
    "The add-on requires a final report replacing {code}. Review or cancel every remaining "
    "order and decide every specimen first."
)


def report_state(accession_id):
    """For the signed order form and its locked recheck. A detail-only amendment counts."""
    from .amendments import open_instruction

    latest = latest_version(accession_id)
    if latest is None:
        return None
    instruction = open_instruction(accession_id)
    return ReportState(
        latest["pk"],
        latest["code"],
        latest["kind"] == Kind.FINAL,
        instruction.pk if instruction else None,
    )


def new_add_ons(version):
    """A preliminary listing as pending does not release an add-on's results."""
    published = ReportedOrder.objects.filter(version=version, state=ReportedState.REVIEWED).values(
        "order_id"
    )
    return (
        OrderedTest.objects.filter(
            accession_id=version.accession_id, requested_by=RequestedBy.ADD_ON
        )
        .exclude(status=OrderStatus.CANCELLED)
        .exclude(pk__in=published)
        .exists()
    )
