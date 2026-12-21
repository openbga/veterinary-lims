"""Staff pages for specimen labels: an accession's labels (choose specimens and copies, print the
PDF, see earlier prints), the laboratory's label size, and the Scan page.

The staff who record specimens print labels (labels.permissions.PRINT_ROLES), a supervisor sets
the label size (SIZE_ROLES), and every staff role scans. labels.services checks again, on the
account as it holds it. A client portal account, an account with no role and an anonymous visitor
get nothing here.

The Scan page takes what a scanner types or a camera reads as untrusted text: it trims the spaces
around it and looks the specimen identifier up exactly. It stays on the page and shows the specimen
as a card with its next steps (labels.scan_cards), each a link built from record ids whose page
checks access again. A code that is an animal's identifier or number names the animal; one that
another system's record carries points to Find by identifier. Anything else (an unknown
identifier, a malformed or over-long text, an address) gets one answer: no specimen has this
identifier. The page lets the browser use the camera (Permissions-Policy camera=(self)) and loads
only the application's own scripts: the camera one uses the browser's own barcode detection where
it exists, and the recent scans one asks this page for each card.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.cache import add_never_cache_headers
from django.utils.crypto import get_random_string

from accessions.models import Accession
from accessions.specimen_selectors import accession_specimens
from accessions.specimens import CONFLICT, is_conflict
from accounts import kept
from accounts.roles import require_staff
from core.concurrency import one_reading, reading_account
from core.ids import whole_number
from core.lab_profile_views import menu_reading
from core.security_headers import DEFAULT_PERMISSIONS_POLICY

from . import scan_cards
from .content import content
from .forms import LabelSizeForm, PrintForm, ScanForm
from .models import MAX_COPIES, MAX_LABELS
from .permissions import (
    PRINT_ROLES,
    SIZE_ROLES,
    require_label_printer,
    require_label_size_keeper,
)
from .selectors import accession_prints, print_counts, size_was_saved
from .services import (
    label_settings,
    print_claim,
    print_labels,
    printable_problem,
    stock_of,
    update_label_size,
)

NOT_FOUND = "No specimen has this identifier. Check the label and scan or type it again."
SCAN_PERMISSIONS = DEFAULT_PERMISSIONS_POLICY.replace("camera=()", "camera=(self)")
PRINTS_SHOWN = 20


def _errors(form, exc):
    if hasattr(exc, "message_dict"):
        for name, errors in exc.message_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def _accession_url(accession):
    return reverse("accessions:detail", kwargs={"pk": accession.pk}) + "#specimens-heading"


# --- An accession's labels ----------------------------------------------------------------------


def _rows(specimens, counts):
    rows = []
    for specimen in specimens:
        problem = printable_problem(specimen)
        rows.append(
            {
                "specimen": specimen,
                "label": None if problem else content(specimen),
                "problem": problem,
                "printed": counts.get(specimen.pk),
            }
        )
    return rows


def _page(request, accession, form, *, settings_row, specimens):
    """The context of an accession's labels page, from the reading the caller holds."""
    counts = print_counts(specimen.pk for specimen in specimens)
    rows = _rows(specimens, counts)
    # Nothing is ticked when the page is drawn, also after sign-in: a person ticks what is printed.
    # A refused print is drawn again with the ticks it sent. The specimen a link came from
    # (?specimen=) is marked, not ticked.
    chosen = form.chosen() or set()
    for row in rows:
        row["checked"] = not row["problem"] and str(row["specimen"].pk) in chosen
        row["from_link"] = row["specimen"].pk == form.initial_choice
    return {
        "page_title": f"Labels for {accession.number}",
        "accession": accession,
        "accession_url": _accession_url(accession),
        "form": form,
        "rows": rows,
        "printable": [row for row in rows if not row["problem"]],
        "left_out": [row for row in rows if row["label"] and row["label"].name_left_out],
        "type_left_out": [row for row in rows if row["label"] and row["label"].type_left_out],
        "stock": stock_of(settings_row),
        "size_saved": size_was_saved(),
        "prints": accession_prints(accession.pk, limit=PRINTS_SHOWN),
        "max_copies": MAX_COPIES,
        "max_labels": MAX_LABELS,
        "print_roles": PRINT_ROLES,
        "crumbs": [
            ("Accessions", reverse("accessions:list")),
            (accession.number, _accession_url(accession)),
            ("Labels", None),
        ],
    }


def _kept(request, form, accession):
    """The print form's part in keeping typing after a session limit (accounts.kept): the copies
    only (PrintForm.never_kept_fields); the page ticks nothing when drawn, so nothing is ticked
    after sign-in either, and the page says ticks are not kept."""
    return {"kept": kept.prepare(request, form, f"labels-print-{accession.pk}")}


def _reading(accession_pk):
    accession = get_object_or_404(Accession, pk=accession_pk)
    specimens = list(accession_specimens(accession))
    return accession, specimens, label_settings()


def _pdf(document, accession, label_print):
    response = HttpResponse(document, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'inline; filename="labels-{accession.number}-{label_print.pk}.pdf"'
    )
    add_never_cache_headers(response)
    return response


@transaction.non_atomic_requests  # one_reading and the service open their own transactions
@login_required
def accession_labels(request, pk):
    require_label_printer(request.user)
    if request.method == "POST":
        accession = get_object_or_404(Accession, pk=pk)
        posted = PrintForm(
            request.POST,
            printable=[
                specimen
                for specimen in accession_specimens(accession)
                if printable_problem(specimen) is None
            ],
        )
        if posted.is_valid():
            try:
                label_print, document = print_labels(
                    actor=request.user,
                    accession_id=accession.pk,
                    specimens=posted.cleaned_data["specimens"],
                    copies=posted.cleaned_data["copies"],
                    shown=posted.cleaned_data["shown"],
                )
            except ValidationError as exc:
                failure = exc
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                failure = ValidationError(CONFLICT)
            else:
                return _pdf(document, accession, label_print)
        else:
            failure = None
        # Refused: the page as it stands now, with the ticks and copies sent and a fresh claim, so
        # the person reviews what changed and prints again.
        with one_reading():
            reader = reading_account(request)
            require_label_printer(reader)
            roles = menu_reading(request, reader)
            accession, specimens, settings_row = _reading(pk)
            data = request.POST.copy()
            data["shown"] = print_claim(accession, specimens, settings_row)
            form = PrintForm(
                data,
                printable=[s for s in specimens if printable_problem(s) is None],
                initial={"copies": 1},
            )
            form.initial_choice = None
            form.is_valid()
            if failure is not None:
                _errors(form, failure)
            context = {
                **_page(request, accession, form, settings_row=settings_row, specimens=specimens),
                **_kept(request, form, accession),
                **roles,
            }
        return render(request, "labels/accession_labels.html", context, status=200)
    with one_reading():
        reader = reading_account(request)
        require_label_printer(reader)
        roles = menu_reading(request, reader)
        accession, specimens, settings_row = _reading(pk)
        initial_choice = whole_number(request.GET.get("specimen"))
        printable = [s for s in specimens if printable_problem(s) is None]
        if initial_choice is not None and initial_choice not in {s.pk for s in printable}:
            initial_choice = None
        form = PrintForm(
            printable=printable,
            initial={"copies": 1, "shown": print_claim(accession, specimens, settings_row)},
        )
        form.initial_choice = initial_choice
        given = _kept(request, form, accession)  # the copies, before the form is drawn
        context = {
            **_page(request, accession, form, settings_row=settings_row, specimens=specimens),
            **given,
            **roles,
        }
    return render(request, "labels/accession_labels.html", context)


# --- The label size -----------------------------------------------------------------------------


@transaction.non_atomic_requests  # one_reading and the service open their own transactions
@login_required
def label_size(request):
    require_label_size_keeper(request.user)
    form = None
    if request.method == "POST":
        # The service saves at READ COMMITTED, outside any reading.
        form = LabelSizeForm(request.POST, instance=label_settings())
        if form.is_valid():
            try:
                update_label_size(
                    actor=request.user,
                    expected_revision=form.cleaned_data["expected_revision"],
                    width_mm=form.cleaned_data["width_mm"],
                    height_mm=form.cleaned_data["height_mm"],
                    reason=form.cleaned_data["reason"],
                )
            except ValidationError as exc:
                _errors(form, exc)
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                form.add_error(None, CONFLICT)
            else:
                saved = label_settings()
                messages.success(request, f"Label size saved: {stock_of(saved).text}.")
                # Away from the form, as the other settings forms do: the dialog closes.
                return redirect("dashboard")
    # One reading (rule 30): the size, its revision and the history that decides "the default"
    # caption, drawn together with taking back typing kept when a session limit ended the session
    # (accounts.kept, `keep`). A first drawing's form posts the revision of the row it shows; a
    # refused form keeps the revision it was typed against.
    with one_reading():
        row = label_settings()
        size_saved = size_was_saved()
        if form is None:
            form = LabelSizeForm(instance=row)
        return render(
            request,
            "labels/size_form.html",
            {
                "page_title": "Label size",
                "submit_label": "Save label size",
                "form": form,
                "stock": stock_of(row),
                "size_saved": size_saved,
                "roles": SIZE_ROLES,
                "crumbs": [("Label size", None)],
                "cancel_url": reverse("dashboard"),
                "keep": "labels-size",
            },
        )


# --- Scan -----------------------------------------------------------------------------------------


def _card_key():
    """A part of the ids of one scan's card, unique on the page however often a code is scanned."""
    return get_random_string(10, allowed_chars="abcdefghijklmnopqrstuvwxyz0123456789")


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def scan(request):
    """A scan stays on this page: the specimen the code names is shown as a card with its next
    steps (labels.scan_cards), and the box is ready for the next code. With `part=card` only the
    card is sent, for static/js/scan_cards.js to add on top of the page's recent scans. Nothing in
    the code is followed as an address, and each step's page checks access again."""
    raw = request.GET.get("code")
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        found = scan_cards.answer(reader, raw)
        if request.GET.get("part") == "card":
            response = render(
                request,
                "labels/_scan_card.html",
                {"answer": found, "card_key": _card_key(), "not_found": NOT_FOUND},
            )
            add_never_cache_headers(response)
            return response
        # A specimen found empties the box for the next code; any other answer keeps the text,
        # escaped, for correcting it.
        kept_text = raw if found is not None and found.kind != "specimen" else None
        form = ScanForm({"code": kept_text} if kept_text is not None else None)
        response = render(
            request,
            "labels/scan.html",
            {
                "page_title": "Scan a specimen",
                "form": form,
                "answer": found,
                "card_key": _card_key(),
                "not_found": NOT_FOUND if found is not None and found.kind == "not_found" else None,
                "crumbs": [("Scan a specimen", None)],
            },
        )
    response["Permissions-Policy"] = SCAN_PERMISSIONS
    return response
