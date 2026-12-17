"""Open and received synthetic referrals for the shared form and layout checks."""

from accessions.days import laboratory_today
from accounts.models import User
from attachments.inspection import inspect_bytes
from referrals.selectors import current
from referrals.services import order_state, receive_report


def referral_examples():
    rows = current().select_related("order__accession", "order__specimen")
    unshipped = rows.get(shipped_on__isnull=True)
    shipped = rows.get(shipped_on__isnull=False)
    receive_report(
        actor=User.objects.get(username="demo_client_services"),
        order_id=shipped.order_id,
        shown=order_state(shipped.order),
        received_on=laboratory_today(),
        outside_accession="DEMO-OUT-55",
        confirmed=True,
        files=[inspect_bytes("outside.txt", b"Synthetic outside report.")],
    )
    return unshipped.laboratory_id, unshipped.order_id, shipped.order_id
