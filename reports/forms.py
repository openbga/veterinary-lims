"""The release form: nothing to type, only the claim of what the page showed.

The claim (the copy's SHA-256 and how many versions the accession had, reports.services.
ReleaseClaim) is signed with the accession's id (django.core.signing), so a claim drawn for one
accession is never taken for another, and is read back only as the server drew it. The service
compares it with the copy it reads under the accession's lock."""

from django import forms
from django.core import signing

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
    if type(content) is not str or type(versions) is not int or type(recipients) is not str:
        return None
    return ReleaseClaim(content, versions, recipients)


class ReleaseForm(StyledForm, forms.Form):
    shown = forms.CharField(widget=forms.HiddenInput, required=False)
