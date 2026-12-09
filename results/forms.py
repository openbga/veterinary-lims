"""Forms of the results pages: entering an order's results, marking it complete, filtering a
section's entry worklist.

The entry form has, for each line of the order's test revision in print order, a value field of
the line's kind (a number with an optional < or >, a choice from the line's list, or text) and a
"not done" reason; then the order's comment and the reason for changing saved values. A saved line
is drawn with its value. It carries the order's revision as drawn (`expected_revision`) and a claim
of what it showed of catalog records (`shown`): the revision of each unit printed beside a number
and of each value offered on a choice line, written "u<id>.<revision>" and "v<id>.<revision>". The
claim is not a secret and needs no signature: the server compares it with the records under lock,
so a forged claim only takes away the person's own protection.
"""

from django import forms

from catalog.models import ResultKind
from core.forms import SearchFilter, StyledForm
from core.ids import whole_number

from .models import PERSON_NOTE, TEXT_MAX
from .services import Line, ShownClaim

NOT_DONE_HELP = f"Fill in only when the line was not done, instead of a value. {PERSON_NOTE}"
REASON_HELP = (
    "Required when a saved value or the comment changes; kept with the change in the order's "
    f"history. {PERSON_NOTE}"
)
COMMENT_HELP = f"Printed with the order's results. {PERSON_NOTE}"


def claim_text(units, values):
    """The `shown` claim of the units and choice values drawn (records with pk and revision)."""
    tokens = [f"u{unit.pk}.{unit.revision}" for unit in units]
    tokens += [f"v{value.pk}.{value.revision}" for value in values]
    return " ".join(tokens)


def parse_claim(text):
    """A ShownClaim from posted text; a malformed token, or a record given two revisions, is left
    out (the service then refuses the line as not saying what it showed)."""
    found = {"u": {}, "v": {}}
    dropped = {"u": set(), "v": set()}
    for token in (text or "").split()[:2000]:
        kind, rest = token[:1], token[1:]
        pk_text, _, revision_text = rest.partition(".")
        pk, revision = whole_number(pk_text), whole_number(revision_text)
        if kind not in found or pk is None or revision is None:
            continue
        if found[kind].get(pk, revision) != revision:
            dropped[kind].add(pk)
        found[kind][pk] = revision
    for kind in found:
        for pk in dropped[kind]:
            found[kind].pop(pk, None)
    return ShownClaim(units=found["u"], values=found["v"])


def places_help(unit_symbol, places):
    """The help under a numeric line: its unit and how many decimal places it reports."""
    if not places:
        reported = "whole number"
    elif places == 1:
        reported = "up to 1 decimal place"
    else:
        reported = f"up to {places} decimal places"
    return f"{unit_symbol}, {reported}" if unit_symbol else reported


class EntryForm(StyledForm, forms.Form):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    shown = forms.CharField(widget=forms.HiddenInput, required=False, max_length=40000)
    comment = forms.CharField(
        label="Comment on the order",
        required=False,
        max_length=TEXT_MAX,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=COMMENT_HELP,
    )
    reason = forms.CharField(
        label="Reason for changing saved values",
        required=False,
        max_length=TEXT_MAX,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=REASON_HELP,
    )
    kept_revision = "expected_revision"

    def __init__(self, *args, lines, offered, comment, **kwargs):
        """`lines`: results.selectors.ResultLine in print order; `offered`: a choice list's id to
        its offered ChoiceValues (catalog.selectors.offered_choice_values); `comment`: the
        OrderComment or None. All read in the page's one reading."""
        super().__init__(*args, **kwargs)
        self.lines = lines
        self.rows = []
        for line in lines:
            component, result = line.component, line.result
            name = f"line-{component.component_id}"
            not_done = f"{name}-not-done"
            qualifier = None
            if component.kind == ResultKind.NUMERIC:
                qualifier = f"{name}-qualifier"
                self.fields[qualifier] = forms.ChoiceField(
                    label="Qualifier",
                    required=False,
                    choices=[("", "="), ("<", "<"), (">", ">")],
                    widget=forms.Select(attrs={"aria-label": f"{component.name}: qualifier"}),
                )
                places = component.decimals or 0
                self.fields[name] = forms.CharField(
                    label=component.name,
                    required=False,
                    max_length=40,
                    help_text=places_help(component.unit_symbol, places),
                    widget=forms.TextInput(
                        attrs={"inputmode": "decimal", "autocomplete": "off", "spellcheck": "false"}
                    ),
                )
            elif component.kind == ResultKind.CHOICE:
                choices = [("", "Not entered")] + [
                    (str(value.pk), value.label)
                    for value in offered.get(component.choice_list_id, [])
                ]
                self.fields[name] = forms.ChoiceField(
                    label=component.name, required=False, choices=choices
                )
            else:
                self.fields[name] = forms.CharField(
                    label=component.name,
                    required=False,
                    max_length=TEXT_MAX,
                    widget=forms.Textarea(attrs={"rows": 2}),
                )
            self.fields[not_done] = forms.CharField(
                label="Not done because",
                required=False,
                max_length=TEXT_MAX,
                help_text=NOT_DONE_HELP,
            )
            if result is not None:
                self.initial.setdefault(not_done, result.not_done_reason)
                if result.choice_id:
                    self.initial.setdefault(name, str(result.choice_id))
                elif qualifier and result.qualifier and not result.not_done_reason:
                    self.initial.setdefault(qualifier, result.qualifier)
                    self.initial.setdefault(name, result.value_text[1:].strip())
                elif not result.not_done_reason:
                    self.initial.setdefault(name, result.value_text)
            self.rows.append(
                {
                    "line": line,
                    "value": self[name],
                    "qualifier": self[qualifier] if qualifier else None,
                    "not_done": self[not_done],
                }
            )
        if comment is not None:
            self.initial.setdefault("comment", comment.text)
        for field in self.fields.values():
            css = "form-select" if isinstance(field.widget, forms.Select) else "form-control"
            field.widget.attrs.setdefault("class", css)

    def service_lines(self):
        """The lines as results.services takes them (call after is_valid). A numeric line's value
        is its qualifier and number as typed; a choice its value's id."""
        lines = {}
        for line in self.lines:
            component = line.component
            name = f"line-{component.component_id}"
            value = self.cleaned_data.get(name) or ""
            if component.kind == ResultKind.NUMERIC:
                qualifier = self.cleaned_data.get(f"{name}-qualifier") or ""
                value = f"{qualifier}{value.strip()}"
            elif component.kind == ResultKind.CHOICE:
                value = whole_number(value) if value else ""
            lines[component.component_id] = Line(
                value=value, not_done=self.cleaned_data.get(f"{name}-not-done") or ""
            )
        return lines

    def values(self):
        return {
            "expected_revision": self.cleaned_data["expected_revision"],
            "lines": self.service_lines(),
            "shown": parse_claim(self.cleaned_data.get("shown")),
            "comment": self.cleaned_data.get("comment") or "",
            "reason": self.cleaned_data.get("reason") or "",
        }


class CompleteForm(StyledForm, forms.Form):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    kept_revision = "expected_revision"


class EntryWorklistFilter(SearchFilter):
    """A section's entry worklist: search by accession, specimen, animal or test; STAT only."""

    priority = forms.ChoiceField(
        label="Priority",
        required=False,
        choices=[("", "Any priority"), ("stat", "STAT"), ("routine", "Routine")],
        widget=forms.Select,
    )
