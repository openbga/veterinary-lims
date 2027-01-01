"""Form building blocks shared by every app: Bootstrap control classes, sectioned layouts, the
staff picker and the list filter base. Templates: includes/grouped_fields.html renders a
GroupedForm; core/record_form.html is the create and edit page around one."""

from django import forms
from django.contrib.auth import get_user_model
from django.utils import translation
from django.utils.translation import gettext_lazy as _
from django.utils.translation import gettext_noop, ngettext_lazy

from core.lookups import RemoteSelect

# Django's own refusal of a text that is too long, character for character: its catalogues have no
# Hindi, Bengali or Urdu for it. Marked here, it is in locale/, which Django reads first.
TOO_LONG = ngettext_lazy(
    "Ensure this value has at most %(limit_value)d character (it has %(show_value)d).",
    "Ensure this value has at most %(limit_value)d characters (it has %(show_value)d).",
    "limit_value",
)
# Its refusals of a number too long for its field, for the same reason.
TOO_MANY_DIGITS = ngettext_lazy(
    "Ensure that there are no more than %(max)s digit in total.",
    "Ensure that there are no more than %(max)s digits in total.",
    "max",
)
TOO_MANY_PLACES = ngettext_lazy(
    "Ensure that there are no more than %(max)s decimal place.",
    "Ensure that there are no more than %(max)s decimal places.",
    "max",
)
TOO_MANY_WHOLE_DIGITS = ngettext_lazy(
    "Ensure that there are no more than %(max)s digit before the decimal point.",
    "Ensure that there are no more than %(max)s digits before the decimal point.",
    "max",
)
# Django's own refusal, which it has not translated into every language offered here.
NULL_CHARACTERS = gettext_noop("Null characters are not allowed.")
# Worded where the form is translated (core.language); most forms still show it in English.
REASON_HELP = gettext_noop("Kept with the change in the record's history.")


class StyledForm:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxInput):
                css = "form-check-input"
            else:
                css = "form-select" if isinstance(field.widget, forms.Select) else "form-control"
            field.widget.attrs.setdefault("class", css)


def _in_english(choices):
    return [
        (str(value), _in_english(label))
        if isinstance(label, (list, tuple))
        else (value, str(label))
        for value, label in choices
    ]


def in_english(form):
    """Put the words of `form` (its sections, and its fields' labels, help and choices) in English,
    whatever language is active: for a form that is translated, on a page that is not yet and uses
    it too."""
    with translation.override("en"):
        form.groups = tuple((str(legend), layout) for legend, layout in form.groups)
        for field in form.fields.values():
            if field.label is not None:
                field.label = str(field.label)
            field.help_text = str(field.help_text)
            if isinstance(field, forms.ModelChoiceField):
                if field.empty_label is not None:
                    field.empty_label = str(field.empty_label)
            elif isinstance(field, forms.ChoiceField):
                field.choices = _in_english(field.choices)


class GroupedForm:
    """Sections for includes/grouped_fields.html:
    ((legend, ((field name, column class), ...)), ...).

    A field the form does not have is skipped, so create and edit forms share one layout."""

    groups = ()

    def grouped(self):
        out = []
        for legend, layout in self.groups:
            fields = [(self[name], css) for name, css in layout if name in self.fields]
            if fields:
                out.append((legend, fields))
        return out


class Described(str):
    """A choice's label with lines shown under it (`lines`: dicts of text and an optional note),
    drawn by templates/django/forms/widgets/described_option.html: set that as the widget's
    option_template_name on the instance, so the widget keeps its own type (accounts.kept reads
    it)."""

    def __new__(cls, text, lines=()):
        label = super().__new__(cls, text)
        label.lines = list(lines)
        return label


def describe_options(widget):
    """Draw `widget`'s choices with the lines of their Described labels under them, each line
    list naming the input it describes (aria-describedby), on the instance only, so that the
    widget keeps its own type."""
    widget.option_template_name = "django/forms/widgets/described_option.html"
    create = widget.create_option

    def create_option(name, value, label, selected, index, subindex=None, attrs=None):
        option = create(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        if getattr(label, "lines", None) and option["attrs"].get("id"):
            option["attrs"]["aria-describedby"] = f"{option['attrs']['id']}-lines"
        return option

    widget.create_option = create_option


class StaffChoiceField(forms.ModelChoiceField):
    """Active laboratory accounts; a client portal account is never offered."""

    def __init__(self, **kwargs):
        kwargs.setdefault(
            "queryset",
            get_user_model()
            .objects.filter(is_active=True, client__isnull=True)
            .order_by("first_name", "last_name", "username"),
        )
        kwargs.setdefault("empty_label", "Not assigned")
        kwargs.setdefault("widget", RemoteSelect("staff"))
        super().__init__(**kwargs)

    def label_from_instance(self, user):
        return user.get_full_name() or user.get_username()


class SearchFilter(StyledForm, forms.Form):
    """Base of a list page's filter form (core.lists.list_response): free-text search plus the
    page's own fields. A pair of `<prefix>_from` / `<prefix>_to` date fields is checked in order.
    The search's label and the order check's message are the frame's, in the person's language."""

    q = forms.CharField(required=False, max_length=200, label=_("Search"))
    date_ranges = ()  # prefixes of the from/to date pairs this filter has

    def clean(self):
        data = super().clean()
        for prefix in self.date_ranges:
            start, end = data.get(f"{prefix}_from"), data.get(f"{prefix}_to")
            if start and end and start > end:
                self.add_error(f"{prefix}_to", _("End date must be on or after the start date."))
        return data


class ActiveFilter(SearchFilter):
    """Search plus the Active / Inactive status choice list_response understands."""

    active = forms.ChoiceField(
        required=False,
        choices=[("", "All statuses"), ("all", "All"), ("yes", "Active"), ("no", "Inactive")],
        label="Status",
    )
