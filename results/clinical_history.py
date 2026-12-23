"""The clinical history the submitter gave with an accession, as the pages where results are written
and read show it: the history's text and whom it came from (the submitting organization and site,
the client's reference and the day the accession was received).

It is the accession's current text, as the accession's page shows it: a correction made there,
with its reason, is what these pages show next. Nothing here changes it. The pages that show it
have already authorized the reader for the order or case it belongs to; this only reads.
Rendered by results/templates/results/_clinical_history.html.
"""

from dataclasses import dataclass
from datetime import date

from accessions.days import laboratory_date
from accessions.models import Accession


@dataclass(frozen=True)
class ClinicalHistory:
    text: str  # as the submitter gave it, possibly blank
    submitter: str  # the submitting organization's name
    site: str  # the submitting site's name, blank when none was named
    client_reference: str  # the submitter's own number for the submission, blank when not given
    received_on: date  # the laboratory's day the accession was received


def clinical_history(accession):
    """The clinical history of `accession` (an Accession or its id), read in one query in the
    caller's reading (core.concurrency.one_reading), or None when there is no such accession.
    The query reads the names of the submitting organization and site with the accession's own
    fields, so a page needs nothing more read along with its accession."""
    accession_id = getattr(accession, "pk", accession)
    row = (
        Accession.objects.filter(pk=accession_id)
        .values_list(
            "history", "submitter__name", "submitter_site__name", "client_reference", "received_at"
        )
        .first()
    )
    if row is None:
        return None
    text, submitter, site, reference, received_at = row
    return ClinicalHistory(
        text=text,
        submitter=submitter,
        site=site or "",
        client_reference=reference,
        received_on=laboratory_date(received_at),
    )
