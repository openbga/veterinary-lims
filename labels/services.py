"""Printing specimen labels and setting the label size. Each change holds the acting account,
checks its role on that reading, refuses an isolation stricter than READ COMMITTED, and records an
attributed audit event in the same transaction.

Lock order of a print, after the accessions app's own (accessions.specimens: the acting account, the
accession, its specimens, then the reference records they name):

1. the acting account (accounts.acting.holding);
2. the label size's lock (SIZE_LOCK) shared, then its row FOR SHARE when one was saved: setting
   the size takes the lock exclusive, so a save, the first included, waits for a print under way
   and a print for a save, without a print ever writing the size row;
3. the accession FOR SHARE: a cancellation or a correction of it, and every specimen change,
   takes it FOR UPDATE first, so none runs while a print decides, and two prints go ahead together;
4. the chosen specimens FOR SHARE, in id order;
5. their animals FOR SHARE (a rename takes the animal FOR UPDATE and nothing of accessions or
   labels);
6. their specimen types FOR SHARE (the catalog's last step, as a specimen change takes it).

Under those locks the print reads the accession and the chosen specimens with their animals and
types again, in one statement (accessions.specimen_selectors), and decides from that reading: each
is on the accession, is not rejected, its accession is not cancelled, and its label says what the
page showed. The PDF is drawn from that reading inside the same transaction, before the print and
its audit event are recorded, so a rejection, a cancellation, a rename or a size committed first
means no label and no record, and one that commits later waits for the print and comes after it in
the history. A setting of the label size takes the acting account, the size's lock exclusive, the
size row FOR UPDATE (made at the default when there is none), then the accession numbering's
settings row FOR SHARE (the prefix the size must hold).

A print page carries a signed claim (`shown`, django.core.signing) of what it showed: the
accession, the label size's revision, each specimen's revision and a digest of what the page shows
for it (the identifier, the animal and the specimen type as drawn, whether a name was left out, and
the animal's name and number and the type's name and code as recorded). The claim is required, and
a print whose claim differs from what it reads under its locks (the size changed, a specimen was
decided or corrected, an animal or a type renamed) is refused, with no label drawn and nothing
saved: the person reviews the page again.

Arguments are typed at this boundary: a revision and a number of copies are whole numbers, a size
a Decimal, an accession or a specimen its whole-number id or the record, and the specimens are an
iterable read once.

Decision on rejected specimens and cancelled accessions: no label is printed for a rejected
specimen or for any specimen of a cancelled accession, first print or reprint. A label puts a
specimen into the laboratory's work; these take no tests. The scan page still opens them, and
their pages say why they took none.
"""

import hashlib
from decimal import Decimal, InvalidOperation

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from accessions.models import Accession, Status
from accessions.numbering import held_prefix
from accessions.specimen_models import Decision, Specimen
from accessions.specimen_selectors import accession_specimens
from accounts.acting import holding
from animals.models import Animal
from catalog.models import SpecimenType
from core.audit import record_event
from core.blank_text import is_blank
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
# The label size's advisory lock (PostgreSQL's two-key form; accounts.acting, core.demo and the
# others use 19554 to 19561).
SIZE_LOCK = (19562, 0)
SHOWN_MISSING = "Reload the page: it did not say what it showed. Nothing was printed."
SIZE_CHANGED = (
    "The label size changed to {size} since this page was drawn. Review the labels and print "
    "again; nothing was printed."
)
TEXT_CHANGED = (
    "What a label says changed since this page was drawn ({codes}): an animal or a specimen type "
    "was renamed. Review the labels and print again; nothing was printed."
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
    if reason is None or is_blank(reason):
        raise ValidationError({"reason": "A reason is required."})
    return reason.strip()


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
    """The chosen specimens, given as a list, tuple or set (anything else chooses none):
    whole-number ids or Specimen records, each kept once in the order given."""
    if not isinstance(values, list | tuple | set):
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
    """The label size as it stands: its row (labels.0001 makes it with the default of 2 x 1 inches
    at revision 1), or that same default when the row is not there (a table emptied with
    TRUNCATE: reset_demo, the test runner's flush)."""
    return LabelSettings.objects.filter(pk=SETTINGS_ID).first() or _default_settings()


def _default_settings():
    return LabelSettings(
        pk=SETTINGS_ID, width_mm=DEFAULT_WIDTH, height_mm=DEFAULT_HEIGHT, revision=1
    )


def stock_of(row):
    return Stock(row.width_mm, row.height_mm)


def _hold_size(*, shared):
    """Take the label size's lock (SIZE_LOCK) until the transaction ends: shared to print,
    exclusive to set the size. It stands for the size whether or not its row was ever saved, so a
    first save waits for a print under way, and a print for a save."""
    function = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT {function}(%s, %s)", list(SIZE_LOCK))


def _shared_settings():
    """The label size, read under its lock held shared (and its row, when saved, FOR SHARE), or
    the default never saved."""
    _hold_size(shared=True)
    share_lock(LabelSettings, [SETTINGS_ID])
    return label_settings()


def _ensure_settings_row():
    """Make the label size row as labels.0001 makes it (the default, revision 1) when a TRUNCATE
    took it, so that two saves lock the same row: the second waits for the first's key and makes
    nothing, then reads the first's size and is refused as stale."""
    table = connection.ops.quote_name(LabelSettings._meta.db_table)
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO {table} (id, width_mm, height_mm, revision) VALUES (%s, %s, %s, 1) "
            "ON CONFLICT (id) DO NOTHING",
            [SETTINGS_ID, DEFAULT_WIDTH, DEFAULT_HEIGHT],
        )


def _size_state(row):
    return {"width_mm": f"{row.width_mm:f}", "height_mm": f"{row.height_mm:f}"}


@transaction.atomic
def update_label_size(*, actor, expected_revision, width_mm, height_mm, reason):
    """Set the laboratory's label size (millimetres, landscape, large enough for both codes and the
    identifier's line of an identifier of the usual shape with the laboratory's prefix now:
    labels.layout.check_stock). `expected_revision` is the revision the form showed, as stored
    (1 for the default never saved). A reason is required; a change that changes nothing is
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
        _hold_size(shared=False)
        _ensure_settings_row()
        row = LabelSettings.objects.select_for_update().get(pk=SETTINGS_ID)
        if row.revision != expected_revision:
            raise ValidationError(SIZE_REVISION)
        if (width, height) == (row.width_mm, row.height_mm):
            raise ValidationError(NO_CHANGE)
        if height > width:
            raise ValidationError({"height_mm": LANDSCAPE})
        try:
            # An identifier of the usual shape with the laboratory's prefix as it stands (read
            # FOR SHARE after the size row: accessions.numbering.held_prefix).
            check_stock(Stock(width, height), held_prefix())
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
        return REJECTED.format(codes=specimen.display_code)
    return None


def text_digest(specimen, label):
    """A digest of what the page shows for `specimen` and its label (`label`, its LabelContent):
    the label as the PDF draws it, and the names it is drawn from as recorded (the animal's name
    and number, the type's name and code), so a rename shows the preview again even when the
    printed text stays the same (a name the font cannot draw, renamed to another)."""
    subject = specimen.subject
    animal = subject.animal
    parts = (
        label.code,
        label.animal,
        label.specimen_type,
        "name left out" if label.name_left_out else "",
        "type left out" if label.type_left_out else "",
        animal.name if animal is not None else "",
        animal.number if animal is not None else f"Animal {subject.sequence}",
        specimen.specimen_type.name,
        specimen.specimen_type.code,
    )
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:32]


def print_claim(accession, specimens, settings_row):
    """The signed claim a print page carries: the accession, the label size's revision, and the
    revision of each specimen it showed with a digest of what the page shows for it (text_digest),
    computed from the very objects the page draws."""
    specimens = list(specimens)
    return signing.dumps(
        {
            "accession": accession.pk,
            "size": settings_row.revision,
            "specimens": {str(specimen.pk): specimen.revision for specimen in specimens},
            "text": {
                str(specimen.pk): text_digest(specimen, content(specimen)) for specimen in specimens
            },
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
    if not isinstance(claim.get("text"), dict):
        raise ValidationError(SHOWN_MISSING)
    return claim


def _held_specimens(accession_id, chosen):
    """The chosen specimens of the accession, read with their accession, animals and types after
    taking locks 3 to 6 of the print's order (see the module), in their order on the accession."""
    if not share_lock(Accession, [accession_id]):
        raise ValidationError(NO_ACCESSION)
    # A specimen never moves to another accession (accessions' rules): which of the chosen are
    # this accession's is read before their locks.
    mine = Specimen.objects.filter(pk__in=chosen, accession_id=accession_id)
    if len(share_lock(Specimen, mine.values_list("pk", flat=True))) != len(chosen):
        raise ValidationError({"specimens": NOT_ON_ACCESSION})
    # Read with the specimens held: a correction of a specimen's type waits for the print.
    held = list(mine.values_list("subject__animal_id", "specimen_type_id"))
    animals, types = {animal for animal, _ in held}, {kind for _, kind in held}
    share_lock(Animal, animals)
    share_lock(SpecimenType, types)
    # Read once more under every lock: what the print decides from and draws.
    return list(accession_specimens(accession_id).filter(pk__in=chosen))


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
        ordered = _held_specimens(accession_id, chosen)
        changed = [
            specimen.display_code
            for specimen in ordered
            if claim["specimens"].get(str(specimen.pk)) != specimen.revision
        ]
        if changed:
            raise ValidationError(SPECIMENS_CHANGED.format(codes=", ".join(changed)))
        accession = ordered[0].accession
        if accession.status == Status.CANCELLED:
            raise ValidationError(CANCELLED)
        rejected = [
            specimen.display_code for specimen in ordered if specimen.decision == Decision.REJECTED
        ]
        if rejected:
            raise ValidationError({"specimens": REJECTED.format(codes=", ".join(rejected))})
        labels = [content(specimen) for specimen in ordered]
        renamed = [
            specimen.display_code
            for specimen, label in zip(ordered, labels, strict=True)
            if claim["text"].get(str(specimen.pk)) != text_digest(specimen, label)
        ]
        if renamed:
            raise ValidationError(TEXT_CHANGED.format(codes=", ".join(renamed)))
        stock = stock_of(settings_row)
        # Drawn under the locks, from the reading decided on, before anything is recorded: a label
        # that does not fit records nothing.
        try:
            document = render.pdf(
                labels, stock, copies=copies, title=f"Specimen labels {accession.number}"
            )
        except LabelTooSmall as exc:
            # Named as the page shows the specimen: a demonstration one with its label.
            shown = {specimen.code: specimen.display_code for specimen in ordered}
            raise ValidationError(exc.naming(shown.get(exc.identifier, exc.identifier))) from None
        label_print = LabelPrint.objects.create(
            accession_id=accession.pk,
            printed_by=current,
            printed_at=timezone.now(),
            copies=copies,
            specimen_count=len(labels),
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
