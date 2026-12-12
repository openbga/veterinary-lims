"""Narrative controls on the order and the pathologist's own snippet forms."""

from django import forms

from core.forms import GroupedForm, StyledForm

from .models import TEXT_MAX
from .narrative import Narrative, PrintMode


class SectionText(forms.CharField):
    def to_python(self, value):
        return super().to_python(value).replace("\r\n", "\n").replace("\r", "\n")


class SnippetForm(GroupedForm, StyledForm, forms.Form):
    title = forms.CharField(max_length=80, label="Title")
    text = SectionText(
        label="Snippet text",
        max_length=TEXT_MAX,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text="Use reusable wording. Leave out case details and personal information.",
    )
    reason = SectionText(
        label="Reason",
        max_length=TEXT_MAX,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Only you can read the reason in your snippet history.",
    )
    groups = (
        ("Snippet", (("title", "col-12"), ("text", "col-12"))),
        ("Change", (("reason", "col-12"),)),
    )

    def __init__(self, *args, previous=None, retire=False, **kwargs):
        super().__init__(*args, **kwargs)
        if retire:
            del self.fields["title"], self.fields["text"]
        elif previous:
            self.initial.update(title=previous.title, text=previous.text)
        else:
            del self.fields["reason"]


# The diagnoses field uses the base line name, where save_results places a line's errors.
SECTIONS = (
    ("gross", "Gross description"),
    ("microscopic", "Microscopic description"),
    ("diagnoses", "Diagnoses"),
    ("comment", "Narrative comment"),
)


def _field_name(name, section):
    return name if section == "diagnoses" else f"{name}-{section}"


def add_narrative(form, name, result):
    value = result.narrative if result else None
    fields = []
    for section, label in SECTIONS:
        field = _field_name(name, section)
        form.fields[field] = SectionText(
            label=label,
            required=False,
            widget=forms.Textarea(attrs={"rows": 3}),
            help_text="Enter one diagnosis per line." if section == "diagnoses" else "",
            max_length=TEXT_MAX,
        )
        if value:
            form.initial[field] = result.value_text if section == "diagnoses" else value[section]
        fields.append(form[field])
    mode = f"{name}-print"
    form.fields[mode] = forms.ChoiceField(
        label="Report content",
        required=False,
        choices=[("", "Choose report content"), *PrintMode.choices],
        help_text=(
            "Diagnosis only keeps both descriptions and the narrative comment off the report "
            "and its downloads. The separate order comment still prints."
        ),
    )
    if value:
        form.initial[mode] = value["print_mode"]
    return [*fields, form[mode]]


def entry(data, name):
    values = {key: data.get(_field_name(name, key)) or "" for key, _ in SECTIONS}
    mode = data.get(f"{name}-print") or ""
    if not any(values.values()) and not mode:
        return ""
    return Narrative(print_mode=mode, **values)


class InsertSnippetForm(StyledForm, forms.Form):
    """Optional local controls. Only the resulting plain text is submitted as a result."""

    snippet = forms.ChoiceField(label="My snippets", required=False)
    section = forms.ChoiceField(label="Insert into", required=False)

    def __init__(self, name, snippets):
        super().__init__(prefix=f"insert-{name}")
        self.fields["snippet"].choices = [
            ("", "Choose a snippet"),
            *((row.pk, row.title) for row in snippets),
        ]
        self.fields["section"].choices = [
            (_field_name(name, section), label) for section, label in SECTIONS
        ]
