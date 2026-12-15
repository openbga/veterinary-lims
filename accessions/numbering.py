"""The accession number's format, in one place (the roadmap's open decision 1).

A number is the prefix the administrator sets (none, or up to four capital letters), the year's
last two digits, a hyphen and the year's sequence in at least six digits: `26-000123`, or
`VD26-000123` with the prefix VD. The sequence starts again at 1 each calendar year in the
laboratory's time zone (settings.TIME_ZONE), counted from the moment the accession was received.

The sequence comes from AccessionCounter (core.numbering), whose row for the year is taken under
lock in the transaction that saves the accession: two receipts never get the same number, a
receipt that rolls back gives its number back, so numbers have no gaps from failed saves, and a
committed number is never given again (the database refuses lowering or deleting a counter, and
two accessions of one year with the same sequence). A cancelled accession keeps its number. A
prefix change applies to numbers given after it.

Received specimens extend the number (`26-000123-1`), and subdivisions extend their parent
(`26-000123-1.2`). Report versions will extend the accession number (`26-000123-R2`).
"""

from django.db import connection

PREFIX_PATTERN = r"^[A-Z]{0,4}$"
NUMBER_PATTERN = r"^[A-Z]{0,4}[0-9]{2}-[0-9]{6,}$"
SETTINGS_ID = 1


def format_number(prefix, year, sequence):
    """The printed number of `sequence` in `year` (a four-digit year) with `prefix`."""
    return f"{prefix}{year % 100:02d}-{sequence:06d}"


def numbering_year(received_at):
    """The calendar year, in the laboratory's time zone (accessions.days, whatever zone the
    thread has active), whose series numbers an accession received at `received_at`."""
    from .days import laboratory_date

    return laboratory_date(received_at).year


def held_prefix():
    """The prefix new numbers take now, read with the settings row held FOR SHARE until the
    transaction ends, so a prefix change waits for the receipt that read the old one. "" when
    the administrator has set none."""
    from jobs.locks import share_lock

    from .models import AccessionSettings

    if not connection.in_atomic_block:
        raise RuntimeError("The prefix is read in the transaction that saves its accession.")
    ensure_settings_row()
    share_lock(AccessionSettings, [SETTINGS_ID])
    row = AccessionSettings.objects.filter(pk=SETTINGS_ID).only("number_prefix").first()
    return row.number_prefix if row is not None else ""


def ensure_settings_row():
    """Make the numbering settings row (no prefix) when there is none yet, so that every receipt
    and every prefix change, the first included, lock the same row. Two transactions making it at
    once take turns on its key; the second makes nothing."""
    from .models import AccessionSettings

    table = connection.ops.quote_name(AccessionSettings._meta.db_table)
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {table} (id, number_prefix, revision) VALUES (%s, '', 1) "
            "ON CONFLICT (id) DO NOTHING",
            [SETTINGS_ID],
        )


def take_number(received_at):
    """(year, sequence, number) for an accession received at `received_at`: the next sequence of
    that year's series and the prefix in force. Call it in the accession's transaction, after
    every other lock the receipt takes: the counter row stays locked until the transaction
    ends."""
    from core.numbering import next_number

    from .models import AccessionCounter

    prefix = held_prefix()
    year = numbering_year(received_at)
    sequence = next_number(AccessionCounter, str(year))
    return year, sequence, format_number(prefix, year, sequence)


def format_specimen_code(accession_number, sequence):
    """A specimen's identifier: its accession's number, a hyphen and its place on the accession
    (`26-000123-1`)."""
    return f"{accession_number}-{sequence}"


def format_derived_code(parent_code, sequence):
    """The identifier of a subdivision, using its place among this parent's children."""
    return f"{parent_code}.{sequence}"
