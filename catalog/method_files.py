"""Files attached to a method's evidence, through the attachments app (attachments.owners).

Who may read them is who may read the method register: every staff role, as for the rest of the
catalog; a client portal account reaches none (the download answers as not found). Files are added
only with the evidence record they belong to, by a supervisor, in the transaction that records it
(catalog.methods.record_evidence; `attachable` refuses any other call). A supervisor withdraws
one with a reason, at any status of the method, and the file stays listed and stored. Nothing
here stores or inspects a file: that is the attachments app's.
"""

import contextlib

from django.db import transaction
from django.urls import reverse

from accounts.roles import ROLES, has_role

from .permissions import can_keep_catalog

LABEL = "catalog.methodevidence"


def readable(user):
    """The evidence records whose files `user` may download: all of them for staff, none for
    anyone else."""
    from .method_models import MethodEvidence

    if not has_role(user, *ROLES):
        return MethodEvidence.objects.none()
    return MethodEvidence.objects.all()


# The evidence records whose recording transaction is attaching their files now: the only time a
# file is added to one (catalog.methods.record_evidence opens it around its attach call).
_RECORDING = "_catalog_evidence_recording"


@contextlib.contextmanager
def recording(evidence):
    """Within the transaction that records `evidence`, around the attach call of its files."""
    conn = transaction.get_connection()
    open_now = getattr(conn, _RECORDING, set())
    setattr(conn, _RECORDING, open_now | {evidence.pk})
    try:
        yield
    finally:
        setattr(conn, _RECORDING, open_now)


def attachable(user, evidence):
    """Files come only with the evidence record they belong to, in the transaction that records
    it (catalog.methods.record_evidence, which holds the method and checks it under lock first),
    from a supervisor as the account reads now: never to an evidence record already saved,
    withdrawn, or of a retired method."""
    if evidence.pk not in getattr(transaction.get_connection(), _RECORDING, set()):
        return False
    return can_keep_catalog(user)


def page_url(evidence, user):
    return reverse("catalog:method-detail", args=[evidence.method_id])


def register():
    from attachments import owners

    owners.register(
        LABEL, readable=readable, attachable=attachable, page_url=page_url, staff_only=True
    )
