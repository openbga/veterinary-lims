"""The case record's four actions. Never repopulate the signing password or code."""

from django import forms

from accessions.forms import DATE
from accounts import confirmation
from core.forms import StyledForm
from core.widgets import ListOrOtherField

from . import signout
from .case_models import DISPOSITION_MAX, DISPOSITIONS
from .case_selectors import opening_claim
from .models import TEXT_MAX
from .narrative_forms import SectionText
from .views import Drawn


class CaseForm(StyledForm, forms.Form):
    def __init__(self, data, *, action, reader, order, page):
        super().__init__(data)
        previous = None
        if action == "open":
            claim = opening_claim(reader, order)
            self.fields["gross"] = _text(
                "Gross findings",
                "Enter the supplied wording. It goes on the report after independent sign-out.",
            )
        else:
            claim = page.claim(reader, action)
            if action == "summary":
                previous = page.summary
                self.fields["text"] = _text(
                    "Case summary", "An independent pathologist signs this text for the report."
                )
                if previous:
                    self.initial["text"] = previous.text
            elif action == "disposition":
                previous = page.disposition
                self.fields["disposition"] = ListOrOtherField(
                    DISPOSITIONS,
                    label="Body disposition",
                    max_length=DISPOSITION_MAX,
                    empty_label="Choose disposition",
                    help_text="Choose Other to describe another disposition on one line. Only "
                    "staff can see the disposition and its history.",
                )
                self.fields["disposition"].widget.attrs["class"] = "form-select"
                self.fields["date"] = forms.DateField(
                    label="Disposition date",
                    widget=DATE,
                    help_text="From receipt through today, in the laboratory’s time zone.",
                )
                if previous:
                    self.initial.update(date=previous.date, disposition=previous.disposition)
            else:
                self.fields[signout.FIELD] = confirmation.password_field()
                # As on the review page: a code too while the account has an authenticator app.
                if confirmation.read(reader).app:
                    self.fields[signout.CODE_FIELD] = confirmation.code_field()
        if previous:
            self.fields["reason"] = _text(
                "Reason", "Staff can read this reason in the case history.", rows=2
            )
        name = "approval" if action == "sign" else "shown"
        self.fields[name] = forms.CharField(widget=Drawn(claim), required=False, strip=False)
        self.initial[name] = claim
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")


def _text(label, help_text, rows=5):
    return SectionText(
        max_length=TEXT_MAX,
        label=label,
        widget=forms.Textarea(attrs={"rows": rows}),
        help_text=help_text,
    )
