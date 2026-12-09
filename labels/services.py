"""Printing specimen labels and setting the label size. Each change holds the acting account,
checks its role on that reading, refuses an isolation stricter than READ COMMITTED, and records an
attributed audit event in the same transaction.

Lock order: the acting account (accounts.acting.holding), then the label size row (FOR SHARE when
printing, FOR UPDATE when setting it). Nothing else is locked: a print reads the accession and its
specimens through accessions.specimen_selectors in one statement, without a lock, and its rows name
them without a foreign key constraint (labels.models), so a print never waits for, and never holds
up, a change to a specimen or an accession, and no service of another app waits for anything a
print holds. The specimen services' own order (accessions.specimens) is untouched.

What a print decides from the specimens (that each is on the accession, is not rejected, and its
accession is not cancelled; what its label says) is read in that one statement, at READ
COMMITTED, as the specimens stand when it runs. A cancellation or a rejection committed a moment
later does not undo a print already made; the print record keeps when it was made.

A print page carries a signed claim (`shown`, django.core.signing) of what it showed: the
accession, the label size's revision and each specimen's revision. The claim is required, and a
print whose claim differs from what it reads (the size changed, a specimen was decided or
corrected) is refused, with no label drawn and nothing saved: the person reviews the page again.

Arguments are typed at this boundary: a revision and a number of copies are whole numbers, a size
a Decimal, an accession or a specimen its whole-number id or the record, and the specimens are an
iterable read once.

Decision on rejected specimens and cancelled accessions: no label is printed for a rejected
specimen or for any specimen of a cancelled accession, first print or reprint. A label puts a
specimen into the laboratory's work; these take no tests. The scan page still opens them, and
their pages say why they took none.
"""

from decimal import Decimal, InvalidOperation

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from accessions.models import Accession, Status
from accessions.specimen_models import Decision, Specimen
from accessions.specimen_selectors import accession_specimens
from accounts.acting import holding
from core.audit import record_event
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from . import render
from .content import content
from .layout import LabelTooSmall, Stock, check_stock
from .models import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    HEIGHT_RANGE,
    MAX_COPIES,
    MAX_LABELS,
    SETTINGS_ID,
    WIDTH_RANGE,
    LabelPrint,
    LabelSettings,
    PrintedSpecimen,
)
from .permissions import require_label_printer, require_label_size_keeper

ISOLATION = (
    "Labels are printed and the label size is set only at READ COMMITTED isolation: at a "
    "stricter level the reading could come from before the change it waited for."
)
CLAIM_SALT = "labels.print"
SHOWN_MISSING = "Reload the page: it did not say what it showed. Nothing was printed."
SIZE_CHANGED = (
    "The label size changed to {size} since this page was drawn. Review the labels and print "
    "again; nothing was printed."
)
SPECIMENS_CHANGED = (
    "A specimen changed since this page was drawn ({codes}). Review the labels and print again; "
    "nothing was printed."
)
NO_ACCESSION = "This accession is not available."
NONE_CHOSEN = "Choose at least one specimen."
NOT_ON_ACCESSION = "Choose specimens of this accession."
CANCELLED = (
    "This accession is cancelled: no label is printed for its specimens. The scan page still "
    "opens them."
)
REJECTED = "{codes}: rejected, so no label is printed. The scan page still opens it."
COPIES = f"Print from 1 to {MAX_COPIES} copies of each label."
TOO_MANY = f"Print at most {MAX_LABELS} labels at a time: choose fewer specimens or copies."
SIZE_NUMBER = "Give the size in millimetres, for example 50.8."
SIZE_RANGE = (
    f"A label is from {WIDTH_RANGE[0]} to {WIDTH_RANGE[1]} mm wide and from {HEIGHT_RANGE[0]} to "
    f"{HEIGHT_RANGE[1]} mm high."
)
SIZE_PLACES = "Give the size to a tenth of a millimetre at most."
LANDSCAPE = "A label is landscape: no higher than it is wide."
SIZE_REVISION = "The label size changed. Reload and review the current size."
NO_CHANGE = "Change at least one detail before saving."


# --- Typed arguments ----------------------------------------------------------------------------


def _whole(value, name):
    if type(value) is not int:
        raise ValidationError({name: "Give a whole number."})
    return value


def _key(value, name, model):
    """The id of `value`: an instance of `model` (not of another kind) or its whole-number id."""
    if isinstance(value, model):
        value = value.pk
    if type(value) is not int:
        raise ValidationError({name: "Choose a record from the list."})
    return value


def _reason(reason):
    if reason is not None and not isinstance(reason, str):
        raise ValidationError({"reason": "Write the reason as text."})
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required."})
    return reason


def normal_size(value, name):
    """A size in millimetres as it is validated, compared, stored and audited: a Decimal of one
    place, so 50.8, 50.80 and Decimal("50.80") are one value and -0 is 0. Not a finite number,
    out of range or more precise than a tenth: an ordinary validation error. Nothing is a float."""
    if isinstance(value, bool) or not isinstance(value, Decimal | int | str):
        raise ValidationError({name: SIZE_NUMBER})
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except InvalidOperation:
        raise ValidationError({name: SIZE_NUMBER}) from None
    if not number.is_finite():
        raise ValidationError({name: SIZE_NUMBER})
    if number.is_zero():
        number = Decimal(0)
    limits = WIDTH_RANGE if name == "width_mm" else HEIGHT_RANGE
    if not limits[0] <= number <= limits[1]:
        raise ValidationError({name: SIZE_RANGE})
    if number != number.quantize(Decimal("0.1")):
        raise ValidationError({name: SIZE_PLACES})
    return number.quantize(Decimal("0.1"))


def _specimen_ids(values):
    """The chosen specimens, read once: whole-number ids or Specimen records, each kept once in the
    order given."""
    if isinstance(values, str | bytes) or values is None:
        raise ValidationError({"specimens": NONE_CHOSEN})
    chosen = []
    for value in values:
        key = _key(value, "specimens", Specimen)
        if key not in chosen:
            chosen.append(key)
    if not chosen:
        raise ValidationError({"specimens": NONE_CHOSEN})
    return chosen


def _require_read_committed():
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError(ISOLATION)


def _held(current, require):
    if current is None:
        raise PermissionDenied("Your role does not permit this action.")
    require(current)
    return current


# --- The label size -----------------------------------------------------------------------------


def label_settings():
    """The label size as it stands: the saved row, or the default of 2 x 1 inches never saved
    (revision 0)."""
    return LabelSettings.objects.filter(pk=SETTINGS_ID).first() or _default_settings()


def _default_settings():
    return LabelSettings(
        pk=SETTINGS_ID, width_mm=DEFAULT_WIDTH, height_mm=DEFAULT_HEIGHT, revision=0
    )


def stock_of(row):
    return Stock(row.width_mm, row.height_mm)


def _shared_settings():
    """The label size held FOR SHARE and read under that lock, or the default never saved."""
    share_lock(LabelSettings, [SETTINGS_ID])
    return label_settings()


def _ensure_settings_row():
    """Make the label size row (the default, revision 0, as it reads when never saved) when there
    is none, so that the first two saves lock the same row: the second waits for the first's key
    and makes nothing, then reads the first's size and is refused as stale."""
    table = connection.ops.quote_name(LabelSettings._meta.db_table)
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {table} (id, width_mm, height_mm, revision) VALUES (%s, %s, %s, 0) "
            "ON CONFLICT (id) DO NOTHING",
            [SETTINGS_ID, DEFAULT_WIDTH, DEFAULT_HEIGHT],
        )


def _size_state(row):
    return {"width_mm": f"{row.width_mm:f}", "height_mm": f"{row.height_mm:f}"}


@transaction.atomic
def update_label_size(*, actor, expected_revision, width_mm, height_mm, reason):
    """Set the laboratory's label size (millimetres, landscape, large enough for the codes and the
    identifier of a long specimen identifier). `expected_revision` is the revision the form showed
    (0 for the default never saved). A reason is required; a change that changes nothing is
    refused. Labels already printed keep the size they were printed at."""
    require_label_size_keeper(actor)  # who asks, before anything else
    expected_revision = _whole(expected_revision, "expected_revision")
    errors, sizes = {}, {}
    for name, value in (("width_mm", width_mm), ("height_mm", height_mm)):
        try:
            sizes[name] = normal_size(value, name)
        except ValidationError as exc:
            errors.update(exc.message_dict)
    try:
        reason = _reason(reason)
    except ValidationError as exc:
        errors.update(exc.message_dict)
    if errors:
        raise ValidationError(errors)
    width, height = sizes["width_mm"], sizes["height_mm"]
    with holding(actor) as current:
        current = _held(current, require_label_size_keeper)
        _require_read_committed()
        _ensure_settings_row()
        row = LabelSettings.objects.select_for_update().get(pk=SETTINGS_ID)
        if row.revision != expected_revision:
            raise ValidationError(SIZE_REVISION)
        if (width, height) == (row.width_mm, row.height_mm):
            raise ValidationError(NO_CHANGE)
        if height > width:
            raise ValidationError({"height_mm": LANDSCAPE})
        try:
            check_stock(Stock(width, height))
        except LabelTooSmall as exc:
            raise ValidationError(str(exc)) from None
        before = _size_state(row)  # the default when never saved
        row.width_mm, row.height_mm = width, height
        row.revision += 1
        row.save(update_fields=["width_mm", "height_mm", "revision"])
        record_event(
            actor=current,
            action="labels.size_set",
            obj=row,
            before=before,
            after=_size_state(row),
            reason=reason,
        )
        return row


# --- Printing -----------------------------------------------------------------------------------


def printable_problem(specimen):
    """Why `specimen` (read with its accession) takes no label, or None."""
    if specimen.accession.status == Status.CANCELLED:
        return CANCELLED
    if specimen.decision == Decision.REJECTED:
        return REJECTED.format(codes=specimen.code)
    return None


def print_claim(accession, specimens, settings_row):
    """The signed claim a print page carries: the accession, the label size's revision and the
    revision of each specimen it showed."""
    return signing.dumps(
        {
            "accession": accession.pk,
            "size": settings_row.revision,
            "specimens": {str(specimen.pk): specimen.revision for specimen in specimens},
        },
        salt=CLAIM_SALT,
        compress=True,
    )


def _claim(shown, accession_id):
    if not isinstance(shown, str) or not shown:
        raise ValidationError(SHOWN_MISSING)
    try:
        claim = signing.loads(shown, salt=CLAIM_SALT)
    except signing.BadSignature:
        raise ValidationError(SHOWN_MISSING) from None
    if not isinstance(claim, dict) or claim.get("accession") != accession_id:
        raise ValidationError(SHOWN_MISSING)
    if not isinstance(claim.get("specimens"), dict) or type(claim.get("size")) is not int:
        raise ValidationError(SHOWN_MISSING)
    return claim


def _audited(label_print, items, accession):
    """What the history keeps of a print: the accession and the identifiers printed, the copies of
    each, the number of labels, the size and the moment. No animal name and nothing of a person."""
    return {
        "accession": accession.number,
        "specimens": [item.code for item in items],
        "copies": label_print.copies,
        "labels": len(items) * label_print.copies,
        "width_mm": f"{label_print.width_mm:f}",
        "height_mm": f"{label_print.height_mm:f}",
        "printed_at": label_print.printed_at.isoformat(),
    }


@transaction.atomic
def print_labels(*, actor, accession_id, specimens, copies, shown):
    """Print labels for `specimens` (ids or records) of the accession `accession_id`, `copies` of
    each, at the laboratory's label size, as the print page `shown` (its signed claim) showed
    them. Records the print and its audit event, and returns (LabelPrint, the PDF's bytes). A
    rejected specimen or a specimen of a cancelled accession takes no label; a specimen whose
    label does not fit the size is refused with the reason, and nothing is recorded."""
    require_label_printer(actor)  # who asks, before anything else
    accession_id = _key(accession_id, "accession", Accession)
    chosen = _specimen_ids(specimens)
    copies = _whole(copies, "copies")
    if not 1 <= copies <= MAX_COPIES:
        raise ValidationError({"copies": COPIES})
    if len(chosen) * copies > MAX_LABELS:
        raise ValidationError(TOO_MANY)
    claim = _claim(shown, accession_id)
    with holding(actor) as current:
        current = _held(current, require_label_printer)
        _require_read_committed()
        settings_row = _shared_settings()
        if settings_row.revision != claim["size"]:
            raise ValidationError(SIZE_CHANGED.format(size=stock_of(settings_row).text))
        # One statement: the accession and the chosen specimens as they stand, unlocked.
        found = {
            specimen.pk: specimen
            for specimen in accession_specimens(accession_id).filter(pk__in=chosen)
        }
        if not found and not Accession.objects.filter(pk=accession_id).exists():
            raise ValidationError(NO_ACCESSION)
        if len(found) != len(chosen):
            raise ValidationError({"specimens": NOT_ON_ACCESSION})
        ordered = sorted(found.values(), key=lambda specimen: specimen.sequence)
        changed = [
            specimen.code
            for specimen in ordered
            if claim["specimens"].get(str(specimen.pk)) != specimen.revision
        ]
        if changed:
            raise ValidationError(SPECIMENS_CHANGED.format(codes=", ".join(changed)))
        accession = ordered[0].accession
        if accession.status == Status.CANCELLED:
            raise ValidationError(CANCELLED)
        rejected = [specimen.code for specimen in ordered if specimen.decision == Decision.REJECTED]
        if rejected:
            raise ValidationError({"specimens": REJECTED.format(codes=", ".join(rejected))})
        stock = stock_of(settings_row)
        labels = [content(specimen) for specimen in ordered]
        try:
            document = render.pdf(
                labels, stock, copies=copies, title=f"Specimen labels {accession.number}"
            )
        except LabelTooSmall as exc:
            raise ValidationError(str(exc)) from None
        label_print = LabelPrint.objects.create(
            accession_id=accession.pk,
            printed_by=current,
            printed_at=timezone.now(),
            copies=copies,
            width_mm=stock.width,
            height_mm=stock.height,
        )
        items = PrintedSpecimen.objects.bulk_create(
            [
                PrintedSpecimen(
                    label_print=label_print,
                    position=position,
                    specimen_id=specimen.pk,
                    code=specimen.code,
                )
                for position, specimen in enumerate(ordered, start=1)
            ]
        )
        record_event(
            actor=current,
            action="labels.printed",
            obj=label_print,
            after=_audited(label_print, items, accession),
        )
        return label_print, document
