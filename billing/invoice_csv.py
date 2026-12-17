"""Accounting rows from the issued documents, with their original signs and references."""

import csv
import io
import unicodedata
from dataclasses import dataclass

from .models import InvoiceLine
from .selectors import invoices

# Keep the public column names and their corresponding issued fields together.
COLUMNS = (
    ("document_number", "document__code"),
    ("document_type", "document__kind"),
    ("issue_date", "document__issued_on"),
    ("payer_id", "document__payer_id"),
    ("payer_name", "document__payer_name"),
    ("payer_account_code", "document__payer_account"),
    ("currency", "document__currency"),
    ("original_invoice_number", "document__original__code"),
    ("line_position", "position"),
    ("original_line_position", "original__position"),
    ("charge_id", "charge_id"),
    ("accession_number", "accession_number"),
    ("charge_date", "charged_on"),
    ("ready_date", "ready_on"),
    ("charge_type", "kind"),
    ("description", "description"),
    ("line_amount", "amount"),
)
FORMULA_PREFIXES = ("=", "+", "-", "@", "＝", "＋", "－", "＠")


def _spreadsheet_cell(value):
    # Leave actual numeric cells as numbers, including negative credits.
    if isinstance(value, str):
        leading = value.lstrip()
        if leading.startswith(FORMULA_PREFIXES) or any(
            unicodedata.category(char) in {"Cc", "Cf"}
            for char in value[: len(value) - len(leading) + 1]
        ):
            return "'" + value
    return value


def issued_documents(actor, issued_from, issued_to):
    """Issue dates are frozen in the laboratory zone in use when each document was issued."""
    return invoices(actor).filter(issued_on__range=(issued_from, issued_to))


@dataclass(frozen=True)
class AccountingCSV:
    data: bytes
    document_ids: frozenset[int]
    line_count: int


def export(actor, issued_from, issued_to):
    documents = issued_documents(actor, issued_from, issued_to)
    headers, fields = zip(*COLUMNS, strict=True)
    lines = (
        InvoiceLine.objects.filter(document__in=documents)
        .order_by("document__issued_on", "document__issued_at", "document_id", "position")
        .values_list("document_id", *fields)
    )
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(headers)
    document_ids = set()
    line_count = 0
    for document_id, *row in lines.iterator():
        writer.writerow(map(_spreadsheet_cell, row))
        document_ids.add(document_id)
        line_count += 1
    return AccountingCSV(output.getvalue().encode("utf-8-sig"), frozenset(document_ids), line_count)
