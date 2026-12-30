"""Form controls for controlled vocabularies that still accept a value outside the list.

`ListOrOtherField` stores plain text: a listed label, or whatever the user typed after choosing
"Other". The model column stays a CharField, so values recorded before a list existed remain
valid and display unchanged. `SuggestInput` is a text box with a suggestion list.
"""

from django import forms
from django.utils.translation import gettext_lazy, gettext_noop

OTHER = "__other__"
# What a list with "Other" says of itself (ListOrOtherField), in English unless its form is
# translated; the refusal is worded by the form that shows it.
OTHER_LABEL = gettext_noop("Other…")
OTHER_HINT = gettext_noop("Describe")
OTHER_NAME = gettext_noop("Other value")
NOT_RECORDED = gettext_noop("Not recorded")
UNDESCRIBED = gettext_noop('Describe the value after choosing "Other".')


class ListOrOtherWidget(forms.Select):
    """A select whose last option, "Other", reveals a text input (pure CSS, no script).

    The select keeps the field's own name, so a plain `name=value` submission is accepted as
    the value; `name=__other__` reads the text from `<name>_other` instead.
    """

    template_name = "django/forms/widgets/list_or_other.html"
    other_maxlength = None
    other_hint, other_name = OTHER_HINT, OTHER_NAME

    def value_from_datadict(self, data, files, name):
        value = data.get(name)
        if value == OTHER:
            return (data.get(f"{name}_other") or "").strip() or OTHER
        return value

    def get_context(self, name, value, attrs):
        listed = {str(choice) for choice, _ in self.choices}
        other = ""
        if value and str(value) not in listed:
            other, value = str(value), OTHER
        context = super().get_context(name, value, attrs)
        widget = context["widget"]
        widget["other"] = {
            "name": f"{name}_other",
            "id": f"{widget['attrs'].get('id', name)}_other",
            "value": other,
            "maxlength": self.other_maxlength,
            "hint": self.other_hint,
            "label": self.other_name,
        }
        return context


class ListOrOtherField(forms.CharField):
    """Text field entered from a list, with "Other" for a value the list does not have. `options`
    are the values, or a dict of each value and the name shown for it; the value is what is
    stored. `translated`: the field's own words follow the person's language, for a form that is
    translated (core.language)."""

    widget = ListOrOtherWidget

    def __init__(self, options, *, empty_label=None, translated=False, **kwargs):
        super().__init__(**kwargs)
        word = gettext_lazy if translated else str
        if empty_label is None:
            empty_label = "Select…" if self.required else word(NOT_RECORDED)
        self.widget.choices = [
            ("", empty_label),
            *(options.items() if isinstance(options, dict) else zip(options, options, strict=True)),
            (OTHER, word(OTHER_LABEL)),
        ]
        self.widget.other_maxlength = self.max_length
        self.widget.other_hint, self.widget.other_name = word(OTHER_HINT), word(OTHER_NAME)

    def widget_attrs(self, widget):
        attrs = super().widget_attrs(widget)
        attrs.pop("maxlength", None)  # belongs to the "Other" text input, not the select
        return attrs

    def clean(self, value):
        if value == OTHER:
            raise forms.ValidationError(UNDESCRIBED)
        return super().clean(value)


class SuggestInput(forms.TextInput):
    """Free text with suggestions. `suggestions` is a list or a callable evaluated at render.

    Each suggestion is a value, or a (value, label) pair whose label describes the value in the
    menu (a qualifier code and its meaning); choosing it still enters only the value.
    """

    template_name = "django/forms/widgets/suggest_input.html"

    def __init__(self, attrs=None, suggestions=()):
        super().__init__({"autocomplete": "off", **(attrs or {})})
        self.suggestions = suggestions

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        widget = context["widget"]
        values = self.suggestions() if callable(self.suggestions) else self.suggestions
        suggestions = {}
        for item in values:
            value, label = item if isinstance(item, (tuple, list)) else (item, "")
            if value:
                suggestions.setdefault(value, label)  # the first label of a repeated value
        widget["suggestions"] = list(suggestions.items())
        if widget["suggestions"]:
            widget["attrs"]["list"] = f"{widget['attrs'].get('id', name)}_list"
        return context


class TelInput(forms.TextInput):
    """A telephone number: phones open the dial pad (docs/ui-standards.md section 13)."""

    input_type = "tel"

    def __init__(self, attrs=None):
        super().__init__({"autocomplete": "tel", **(attrs or {})})


class ChoiceButtons(forms.RadioSelect):
    """A short radio list drawn as large buttons for bench and phone use (choice_buttons.html).
    Each option stays a radio input with its label: the keyboard, the post and the page without
    JavaScript behave as for any radio list."""

    template_name = "django/forms/widgets/choice_buttons.html"


class ChoiceButtonsMultiple(forms.CheckboxSelectMultiple):
    """A short checkbox list drawn as large buttons, as ChoiceButtons."""

    template_name = "django/forms/widgets/choice_buttons.html"
