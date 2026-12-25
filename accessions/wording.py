"""An accession's status, purpose and priority as a translated page names them, in the person's
language (core.language): the staff Accessions list, and the status in the client portal
(reports.portal). Pages that are still in English show the model's own labels, and so do history
and the audit trail. In English the two are the same words."""

from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from .models import Priority, Purpose, Status

STATUS_NAMES = {
    Status.RECEIVED: pgettext_lazy("accession status", "Received"),
    Status.IN_PROGRESS: pgettext_lazy("accession status", "In progress"),
    Status.PRELIMINARY: pgettext_lazy("accession status", "Preliminary"),
    Status.FINAL: pgettext_lazy("accession status", "Final"),
    Status.AMENDED: pgettext_lazy("accession status", "Amended"),
    Status.CANCELLED: pgettext_lazy("accession status", "Cancelled"),
}
PURPOSE_NAMES = {
    Purpose.DIAGNOSTIC: pgettext_lazy("purpose of testing", "Diagnostic"),
    Purpose.REGULATORY: pgettext_lazy("purpose of testing", "Regulatory"),
    Purpose.SURVEILLANCE: pgettext_lazy("purpose of testing", "Surveillance"),
    Purpose.RESEARCH: pgettext_lazy("purpose of testing", "Research"),
    Purpose.EXPORT: pgettext_lazy("purpose of testing", "Export"),
    Purpose.OTHER: pgettext_lazy("purpose of testing", "Other"),
}
PRIORITY_NAMES = {
    Priority.ROUTINE: pgettext_lazy("priority", "Routine"),
    Priority.STAT: _("STAT"),
}


def worded(rows):
    """The accessions `rows`, each with the names a translated list shows: status_name,
    purpose_name and priority_name."""
    for row in rows:
        row.status_name = STATUS_NAMES[row.status]
        row.purpose_name = PURPOSE_NAMES[row.purpose]
        row.priority_name = PRIORITY_NAMES[row.priority]
    return rows
