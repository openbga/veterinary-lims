"""Forms of the method register: recording, changing and correcting a method, adding and withdrawing
its evidence, approving and retiring it, and the register's filter. catalog.methods decides again on
what it locks; these say what is wrong field by field before anything is saved.

Every form that changes an existing method posts the method's revision (`expected_revision`) and
names it in `kept_revision`, so typing given back after a session limit is saved against the method
as it stood when it was typed (accounts.kept)."""

from django import forms

from attachments.forms import AttachmentsField
from core.forms import REASON_HELP, GroupedForm, SearchFilter, StyledForm
from core.ids import whole_number

from .intervals import today
from .method_models import EvidenceKind, Method, MethodEvidence, MethodStatus
from .methods import EVIDENCE_FUTURE

PERSON_HELP = "Do not put a person's details here."
STATUS_CHOICES = [("", "Any status"), *MethodStatus.choices]
# What the approval page posts when it showed no approved method of the test.
SHOWED_NONE = "none"


def _text(model, name, **kwargs):
    field = model._meta.get_field(name)
    kwargs.setdefault("label", field.verbose_name[:1].upper() + field.verbose_name[1:])
    kwargs.setdefault("help_text", field.help_text)
    kwargs.setdefault("max_length", field.max_length)
    return forms.CharField(**kwargs)


def _reason(*, required, label="Reason for change", help_text=REASON_HELP):
    return forms.CharField(
        label=label,
        required=required,
        max_length=1000,
        help_text=f"{help_text} {PERSON_HELP}",
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class RevisionField(forms.IntegerField):
    """A record's revision as the page posts it back: ASCII digits only (core.ids), so another
    script's digits or a number too long for any revision is a form error, never a server
    error."""

    widget = forms.HiddenInput

    def to_python(self, value):
        if value in self.empty_values:
            return None
        number = whole_number(str(value).strip(), max_digits=10)
        if number is None:
            raise forms.ValidationError("Reload the page and make your change again.")
        return number


class _Revisioned(forms.Form):
    """The method's revision the page was drawn from: every save is checked against it."""

    expected_revision = RevisionField(min_value=1)
    kept_revision = "expected_revision"


class MethodForm(GroupedForm, StyledForm, forms.Form):
    """A method's text fields and an optional reason."""

    groups = (
        ("Method", (("name", "col-md-8"), ("procedure_ref", "col-md-8"), ("summary", "col-12"))),
        ("Change record", (("reason", "col-12"),)),
    )

    name = _text(Method, "name")
    procedure_ref = _text(Method, "procedure_ref")
    summary = _text(Method, "summary", required=False, widget=forms.Textarea(attrs={"rows": 4}))
    reason = _reason(
        required=False,
        label="Reason",
        help_text="Optional. Kept with the record's history.",
    )


class MethodCreateForm(MethodForm):
    """Record a method of a test, in development. The reason is optional.

    A form filled in from the test's newest method carries a claim of that method: its id
    (copied_from) and its revision (copied_revision), together. The service compares both under
    lock and saves nothing when the method copied has changed since, or another has taken its
    place. A form drawn filled in (its initial names a source) refuses a post without the claim.
    Typing given back after a session limit keeps the claim it was typed against: the revision as
    kept_revision and the id as kept_claim (accounts.kept), so text copied from one method is never
    saved against another; a copy kept without the id is refused as changed."""

    copied_from = forms.IntegerField(widget=forms.HiddenInput, required=False, min_value=1)
    copied_revision = RevisionField(min_value=1, required=False)
    # The two together as text, for kept typing only (kept_claim): "id:revision".
    copied_claim = forms.CharField(widget=forms.HiddenInput, required=False, max_length=41)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        source, revision = self.initial.get("copied_from"), self.initial.get("copied_revision")
        if (
            source not in (None, "")
            and revision not in (None, "")
            and ("copied_claim" not in self.initial)
        ):
            self.initial["copied_claim"] = f"{source}:{revision}"
        given = self.data.get("copied_from") if self.is_bound else source
        self.kept_revision = "copied_revision" if given not in (None, "") else None
        self.kept_claim = "copied_claim" if self.kept_revision else None

    def restore_kept_claim(self, value, given):
        """Typing given back: the method it was copied from and that method's revision, as the
        copy kept them; a copy without them is drawn with no source, which is refused."""
        source, _sep, revision = (value or "").partition(":")
        source, revision = whole_number(source), whole_number(revision)
        self.initial["copied_from"] = source if source and revision else 0
        self.initial["copied_revision"] = revision if source and revision else None
        self.initial["copied_claim"] = value or ""

    def clean(self):
        cleaned = super().clean()
        source, revision = cleaned.get("copied_from"), cleaned.get("copied_revision")
        prefilled = self.initial.get("copied_from") not in (None, "")
        if (source is None) != (revision is None) or (prefilled and source is None):
            raise forms.ValidationError(
                "This form was filled in from an earlier method of the test. Reload the page and "
                "review it again."
            )
        return cleaned


class MethodEditForm(_Revisioned, MethodForm):
    """Change a method in development: the same fields, with a required reason."""

    reason = _reason(required=True)


class MethodCorrectForm(MethodEditForm):
    """Correct an approved method's description, with a reason: the values before and after are
    kept and the approval stays."""

    reason = _reason(
        required=True,
        label="Reason for correction",
        help_text="Kept with the correction, beside the values before and after.",
    )


class EvidenceForm(_Revisioned, GroupedForm, StyledForm, forms.Form):
    """Add an evidence record (and its files) to a method that is not retired."""

    groups = (
        (
            "Evidence",
            (
                ("kind", "col-md-6"),
                ("completed_on", "col-md-6"),
                ("title", "col-12"),
                ("report_ref", "col-md-8"),
                ("statement", "col-12"),
            ),
        ),
        ("Files", (("files", "col-12"),)),
        ("Change record", (("reason", "col-12"),)),
    )

    kind = forms.ChoiceField(
        label="Kind",
        choices=[("", "Choose what the evidence is"), *EvidenceKind.choices],
        help_text="What the evidence is: a validation, a verification or another documented "
        "demonstration that the method is fit for its intended use.",
    )
    title = _text(MethodEvidence, "title")
    report_ref = _text(MethodEvidence, "report_ref")
    completed_on = forms.DateField(
        label="Completed on",
        help_text="The laboratory's day the report was completed. Not in the future.",
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    statement = _text(MethodEvidence, "statement", widget=forms.Textarea(attrs={"rows": 4}))
    files = AttachmentsField(
        help_text="Optional. Attach the report or its pages. Staff can download these files. "
        "Client portal accounts cannot access them."
    )
    reason = _reason(
        required=False,
        label="Reason",
        help_text="Optional. Kept with the record's history.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].error_messages["required"] = "Choose what the evidence is."

    def clean_completed_on(self):
        day = self.cleaned_data["completed_on"]
        if day > today():
            raise forms.ValidationError(EVIDENCE_FUTURE)
        return day


class EvidenceWithdrawForm(_Revisioned, StyledForm, forms.Form):
    reason = _reason(
        required=True,
        label="Reason for withdrawal",
        help_text="Kept with the evidence record, which stays listed, marked withdrawn.",
    )


class MethodRetireForm(_Revisioned, StyledForm, forms.Form):
    reason = _reason(
        required=True,
        label="Reason for retiring",
        help_text="Kept with the method, which stays in the register with its evidence and files.",
    )


class FileWithdrawForm(StyledForm, forms.Form):
    """Withdraw a file of a method's evidence (attachments.services.withdraw_attachment). A file
    has no revision: a file withdrawn meanwhile is refused by the service, with the reason kept."""

    reason = _reason(
        required=True,
        label="Reason for withdrawal",
        help_text="Kept with the file's history. The file stays listed with its evidence and "
        "stored; only Laboratory supervisors and Administrators can still download it. Portal "
        "accounts never reach a method's evidence files.",
    )


class MethodApproveForm(_Revisioned, StyledForm, forms.Form):
    """Approve a method. `replaces_shown` is the claim of the test's approved method the page
    showed: "id:revision" (its revision moves with every change to what the page showed of it, a
    correction of its name included), or SHOWED_NONE. The service compares it under lock and saves
    nothing when it differs. A post without it is refused: there is no default claim. Typing given
    back after a session limit keeps the whole claim it was typed against: the method's revision
    (kept_revision), the test record and its frozen revision, and the approved method as shown
    (kept_claim)."""

    test_revision_shown = RevisionField(min_value=1)
    frozen_revision_shown = RevisionField(min_value=0)
    replaces_shown = forms.CharField(widget=forms.HiddenInput, max_length=41)
    approval_claim = forms.CharField(widget=forms.HiddenInput, required=False, max_length=64)
    kept_claim = "approval_claim"
    LOST = "lost"  # drawn when a copy comes back without its claim: refused, so it is reviewed
    note = _reason(
        required=False,
        label="Note",
        help_text="Optional. Kept with the approval and with the test revision it writes.",
    )

    def show_decision(self, test, replaces):
        """Keep the test and its prior approval together as the page displays them."""
        values = {
            "test_revision_shown": str(test.revision),
            "frozen_revision_shown": str(test.current_revision_number),
            "replaces_shown": replaces,
            "approval_claim": f"{test.revision}|{test.current_revision_number}|{replaces}",
        }
        self.initial.update(values)
        if self.is_bound:
            self.data = self.data.copy()
            for name, value in values.items():
                self.data[name] = value
            self._bound_fields_cache.clear()

    def restore_kept_claim(self, value, given):
        """A recovered approval note must still refer to the test and predecessor shown."""
        test_revision, _, rest = (value or "").partition("|")
        frozen, _, replaces = rest.partition("|")
        self.initial["test_revision_shown"] = whole_number(test_revision) or 0
        self.initial["frozen_revision_shown"] = whole_number(frozen)
        self.initial["replaces_shown"] = replaces or self.LOST
        self.initial["approval_claim"] = value or ""

    def clean_replaces_shown(self):
        value = self.cleaned_data["replaces_shown"]
        if value == SHOWED_NONE:
            return None
        pk, _sep, revision = value.partition(":")
        pk, revision = whole_number(pk), whole_number(revision)
        if pk is None or revision is None:
            raise forms.ValidationError("Reload the page and review it again.")
        return pk, revision


def replaces_value(method):
    """The approval page's claim for `method`, the test's approved method it shows (or None)."""
    return SHOWED_NONE if method is None else f"{method.pk}:{method.revision}"


class MethodFilter(SearchFilter):
    status = forms.ChoiceField(required=False, choices=STATUS_CHOICES, label="Status")
