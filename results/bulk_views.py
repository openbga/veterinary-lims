"""An entry grid using the value controls of the standard result form."""

from copy import deepcopy

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_noop
from django.views.decorators.http import require_http_methods

from accessions.models import Accession
from accessions.specimens import is_conflict
from catalog.models import ChoiceValue, ResultKind
from core.concurrency import one_reading, reading_account
from core.ids import whole_number

from . import bulk, display
from .forms import EntryForm
from .permissions import require_entrant
from .selectors import ResultLine


def _retired_choices(page, data):
    """Only a chosen value of this line's list may be drawn again after retirement."""
    component = page.component
    if not data or component.kind != ResultKind.CHOICE:
        return {}
    selected = {
        whole_number(data.get(f"result-{cell.order.pk}-{component.component_id}") or "")
        for cell in page.cells
    }
    missing = selected - {None, *(value.pk for value in page.offered)}
    return {
        str(pk): label
        for pk, label in ChoiceValue.objects.filter(
            pk__in=missing, choice_list_id=component.choice_list_id, is_active=False
        ).values_list("pk", "label")
    }


RETIRED = gettext_noop("(retired)")
CHOICE_RETIRED = gettext_noop(
    "This choice was retired. Choose an active value or leave the cell blank."
)
CHOICE_UNAVAILABLE = gettext_noop("Choice unavailable")


class ColumnForm(forms.Form):
    """One line down the rows of a page (bulk.Column, or a run's column in runs.entry): its
    fingerprint signed with `salt` and read back with `read_claim`. Its words are in English; the
    form of a translated page gives its own (`word` and the methods after it)."""

    shown = forms.CharField(widget=forms.HiddenInput, required=False)
    kept_claim = "shown"
    salt = bulk.SALT
    read_claim = staticmethod(bulk.read_claim)
    word = staticmethod(str)

    def hint_text(self, help_text):
        """The help over the column, from the help of the line's own field."""
        if self.component.kind != ResultKind.NUMERIC:
            return help_text
        return f"{help_text}. Include a minus sign, < or > when shown on the reading."

    def spoken_name(self, cell):
        return f"{self.component.name} for {cell.reference}, {cell.order.specimen.display_code}"

    def saved_text(self, cell):
        """What a cell that takes no value says, or the value entered again below its box."""
        return cell.withdrawn or (display.value_label(cell.result) if cell.result else "")

    def __init__(self, data, actor, page):
        super().__init__(data)
        self.expected = page.fingerprint(actor)
        self.initial["shown"] = signing.dumps(self.expected, salt=self.salt)
        self.component = page.component
        key = self.component.component_id
        prototype = EntryForm(
            lines=[ResultLine(self.component, None)], offered={key: page.offered}
        ).fields[f"line-{key}"]
        self.hint = self.hint_text(prototype.help_text)
        if self.component.kind == ResultKind.NUMERIC:
            # This single field takes the sign and qualifier as well as the digits.
            # Decimal keyboards on phones can omit all three characters.
            prototype.widget.attrs.pop("inputmode", None)
        elif self.component.kind == ResultKind.CHOICE:
            prototype.choices = [
                (value, label if value else self.word(label)) for value, label in prototype.choices
            ]
        self.names = {}
        self.rows = []
        retired = _retired_choices(page, data)
        labels = {str(item.pk): item.label for item in page.offered} | retired
        for cell in page.cells:
            order = cell.order
            name = f"result-{order.pk}-{key}"
            posted = self.data.get(name, "")
            if cell.withdrawn and not posted:
                continue
            if cell.editable:
                self.names[name] = order.pk
                field = self.fields[name] = deepcopy(prototype)
                field.label = field.help_text = ""
                field.widget.attrs["aria-label"] = self.spoken_name(cell)
                if posted in retired:
                    # Only the drawing of this control includes the retired value. The
                    # ChoiceField and the service still accept only active choices.
                    field.widget.choices = [
                        *field.widget.choices,
                        (posted, f"{retired[posted]} {self.word(RETIRED)}"),
                    ]
                    field.error_messages["invalid_choice"] = self.word(CHOICE_RETIRED)
            elif posted and self.component.kind == ResultKind.CHOICE:
                posted = labels.get(posted, self.word(CHOICE_UNAVAILABLE))
            self.rows.append(
                {
                    "cell": cell,
                    "field": self[name] if cell.editable else None,
                    "saved": self.saved_text(cell),
                    "posted": posted if not cell.editable else "",
                }
            )
        if self.is_bound:
            self.data = self.data.copy()
            tokens = self.data.getlist("shown")
            self.posted_token = tokens[0] if len(tokens) == 1 else ""
            self.data["shown"] = self.initial["shown"]

    def restore_kept_claim(self, value, given):
        self.initial["shown"] = value

    def clean(self):
        data = super().clean()
        # Even a malformed cell must not silently refresh an outdated unit or animal.
        # The service compares this claim again while holding the live records.
        try:
            shown = self.read_claim(self.posted_token)
        except ValidationError:  # not a claim of this page
            shown = None
        if shown != self.expected:
            raise ValidationError(self.word(bulk.STALE))
        for key in self.data:
            if key.startswith("result-") and (
                key not in self.names or len(self.data.getlist(key)) != 1
            ):
                raise ValidationError(self.word(bulk.STALE))
        if not self.errors and not any(data.get(name) for name in self.names):
            raise ValidationError(self.word(bulk.NOTHING_ENTERED))
        return data

    def values(self):
        return {
            pk: whole_number(value) if self.component.kind == ResultKind.CHOICE else value
            for name, pk in self.names.items()
            if (value := self.cleaned_data[name])
        }


def _page(request, pk, revision, component):
    actor = reading_account(request)
    require_entrant(actor)
    accession = get_object_or_404(Accession, pk=pk)
    page = bulk.column(actor, accession, revision, component, redisplay=request.method == "POST")
    if page is None:
        raise Http404
    return page, ColumnForm(request.POST if request.method == "POST" else None, actor, page)


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def enter(request, pk, revision, component):
    back = reverse("accessions:detail", args=[pk], fragment="results-heading")
    error = None
    if request.method == "POST":
        with one_reading():
            page, form = _page(request, pk, revision, component)
            valid = form.is_valid()
        if valid:
            try:
                count = bulk.save_column(
                    actor=request.user,
                    accession_id=pk,
                    revision_id=revision,
                    component_id=component,
                    token=form.posted_token,
                    values=form.values(),
                )
            except ValidationError as exc:
                error = exc
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                error = ValidationError(bulk.STALE)
            else:
                messages.success(request, f"Saved {count} result{'s' if count != 1 else ''}.")
                # A hash-only redirect leaves an overlaid dialog open on stale values.
                return redirect("accessions:detail", pk=pk)
    with one_reading():
        page, form = _page(request, pk, revision, component)
        if error is not None:
            form.is_valid()
            if hasattr(error, "message_dict"):
                for name, problems in error.message_dict.items():
                    form.add_error(name if name in form.fields else None, problems)
            else:
                form.add_error(None, error)
        title = "Enter results by column"
        return render(
            request,
            "results/bulk_entry.html",
            {
                "page_title": title,
                "form": form,
                "column": page,
                "cancel_url": back,
                "not_editable": not form.names,
                "keep": f"animal-column-{pk}-{revision}-{component}",
                "crumbs": [
                    ("Accessions", reverse("accessions:list")),
                    (page.accession.number, back),
                    (title, None),
                ],
            },
        )
