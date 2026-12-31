"""Signed release preview and the staff animal history filter.

The release claim binds the accession, copy, version count, recipients and any
selected earlier accessions. The service rechecks it under the release locks.
"""

from django import forms
from django.core import signing
from django.utils.translation import gettext, pgettext_lazy

from core.forms import StyledForm

from .services import ReleaseClaim

SALT = "reports.release.shown"


def claim_text(accession_id, claim):
    """The signed text of `claim` (a ReleaseClaim) for the accession with this id."""
    return signing.dumps(
        {
            "accession": accession_id,
            "content": claim.content_sha256,
            "versions": claim.versions,
            "recipients": claim.recipients,
            "earlier": claim.earlier_accessions,
        },
        salt=SALT,
    )


def parse_claim(text, accession_id):
    """The ReleaseClaim signed in `text` for the accession with this id, or None."""
    if not isinstance(text, str) or not text:
        return None
    try:
        found = signing.loads(text, salt=SALT)
    except signing.BadSignature:
        return None
    if not isinstance(found, dict) or found.get("accession") != accession_id:
        return None
    content, versions = found.get("content"), found.get("versions")
    recipients = found.get("recipients", "")
    earlier = found.get("earlier", [])
    if not isinstance(earlier, list) or any(type(key) is not int for key in earlier):
        return None
    if type(content) is not str or type(versions) is not int or type(recipients) is not str:
        return None
    return ReleaseClaim(content, versions, recipients, tuple(earlier))


class ReleaseForm(StyledForm, forms.Form):
    shown = forms.CharField(widget=forms.HiddenInput, required=False)


class AnimalResultFilter(StyledForm, forms.Form):
    """One of the components present in this animal's released history, in the person's language
    like the animal's page (core.language); the codes stay as entered."""

    component = forms.TypedChoiceField(
        label=pgettext_lazy("test line", "Component"), coerce=int, required=False
    )

    def __init__(self, *args, components, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["component"].choices = [
            ("", gettext("All components")),
            *((pk, f"{test} / {line}") for pk, test, line in components),
        ]
