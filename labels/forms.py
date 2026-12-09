"""Forms of the label pages: printing an accession's labels, setting the label size, and the scan
box. The services check everything again (labels.services); these turn typed text into values."""

from decimal import Decimal, InvalidOperation

from django import forms

from core.forms import REASON_HELP, GroupedForm, StyledForm

from .models import MAX_COPIES, LabelSettings

SIZE_REASON = (
    f"{REASON_HELP} Do not repeat a person's name or contact details here; it is kept in the "
    "record's history."
)


class PrintForm(StyledForm, forms.Form):
    """Which of the accession's specimens to print, and how many copies of each label.

    Typing kept when a session limit ends the session (accounts.kept) keeps the copies only: the
    specimens ticked are never kept (never_kept_fields), since the claim they were ticked against
    (`shown`, a hidden value) cannot be kept with them. The page given back ticks none and says
    why (labels.views.accession_labels)."""

    never_kept_fields = ("specimens",)

    specimens = forms.TypedMultipleChoiceField(
        label="Specimens",
        coerce=int,
        widget=forms.CheckboxSelectMultiple,
        error_messages={
            "required": "Choose at least one specimen.",
            "invalid_choice": "Choose specimens of this accession that take a label.",
        },
    )
    copies = forms.IntegerField(
        label="Copies of each label",
        min_value=1,
        max_value=MAX_COPIES,
        initial=1,
        help_text=f"From 1 to {MAX_COPIES}: one label for each container, or spares.",
        error_messages={
            "required": f"Give a number of copies from 1 to {MAX_COPIES}.",
            "invalid": f"Give a number of copies from 1 to {MAX_COPIES}.",
            "min_value": f"Give a number of copies from 1 to {MAX_COPIES}.",
            "max_value": f"Give a number of copies from 1 to {MAX_COPIES}.",
        },
    )
    shown = forms.CharField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, printable=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["specimens"].choices = [(specimen.pk, specimen.code) for specimen in printable]
        self.fields["copies"].widget.attrs.update(inputmode="numeric", min=1, max=MAX_COPIES)

    def chosen(self):
        """The ids ticked in what was sent, whether or not the form is valid: a refused print
        keeps the ticks."""
        if not self.is_bound:
            return None
        return {str(value) for value in self.data.getlist(self.add_prefix("specimens"))}


class TenthsField(forms.DecimalField):
    """Millimetres to a tenth: 57.20 is 57.2, as labels.services.normal_size reads it; a value more
    precise than a tenth stays as typed and is refused there."""

    def to_python(self, value):
        number = super().to_python(value)
        if number is None or not number.is_finite():
            return number
        try:
            tenths = number.quantize(Decimal("0.1"))
        except InvalidOperation:
            return number
        return tenths if tenths == number else number


class LabelSizeForm(GroupedForm, StyledForm, forms.ModelForm):
    """The label size. Typing kept when a session limit ends the session is given back with the
    revision it was typed against (accounts.kept, kept_revision), so its save is checked against
    the size as it stood then.

    The hidden expected_revision is the size's version as the form draws it: its revision counted
    from 1 (VERSION_START), so the default never saved is 1, a version the kept-typing store treats
    as known (0 there means a copy kept without one). The form reads a version back as the
    revision (version - 1); 0, the default's revision as the service numbers it, is read as the
    default too."""

    VERSION_START = 1
    kept_revision = "expected_revision"
    expected_revision = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    reason = forms.CharField(
        label="Reason for change", help_text=SIZE_REASON, widget=forms.Textarea(attrs={"rows": 2})
    )

    groups = (
        ("Label size", (("width_mm", "col-md-6"), ("height_mm", "col-md-6"))),
        ("Change record", (("reason", "col-12"),)),
    )

    class Meta:
        model = LabelSettings
        fields = ["width_mm", "height_mm"]
        field_classes = {"width_mm": TenthsField, "height_mm": TenthsField}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("width_mm", "height_mm"):
            self.fields[name].widget.attrs.update(inputmode="decimal", step="0.1")
        if self.instance is not None and "expected_revision" not in self.initial:
            self.initial["expected_revision"] = self.instance.revision + self.VERSION_START

    def clean_expected_revision(self):
        """The size's revision the form was drawn with (labels.services.update_label_size)."""
        return max(self.cleaned_data["expected_revision"] - self.VERSION_START, 0)

    def _post_clean(self):
        pass  # labels.services.update_label_size checks the size under its lock


class ScanForm(StyledForm, forms.Form):
    code = forms.CharField(
        label="Specimen identifier",
        required=False,
        strip=True,
        help_text="Scan the label's barcode or QR code, or type the identifier, then press Enter.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["code"].widget.attrs.update(
            autocomplete="off",
            autocapitalize="characters",
            spellcheck="false",
            autofocus=True,
            enterkeyhint="go",
        )
