"""Forms of the results pages: entering an order's results, writing its comment, marking it
complete, filtering a section's entry worklist.

The entry form has, for each line of the order's test revision in print order, a value field of
the line's kind (a number with an optional < or >, a choice from the line's list, or text) and a
"not done" reason; then the reason for changing saved values. A saved line is drawn with its value.
It carries the order's revision as drawn (`expected_revision`) and a claim of what it showed
(`shown`): the revision of each unit printed beside a number and of each value offered on a choice
line, written "u<id>.<revision>" and "v<id>.<revision>" (any other token is ignored). The entry
form never writes the comment: the comment form does (CommentForm), with the comment's own
revision. The claim is not a secret and needs no signature: the server
compares it with the records under lock, so a forged claim only takes away the person's own
protection. Neither the claim nor the form has a limit of its own below what the catalog accepts
(any number of lines and of values in a list): the request's size bounds them, and the number of
fields an order's form may post follows its line count (core.request_limits, posted_fields).

A field named for a line that is not one of the order's refuses the whole form: nothing posted
for another order's component is dropped silently.
"""

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from django.utils.translation import gettext_noop, pgettext_lazy

from accessions.models import Priority
from accessions.order_models import OrderedTest
from accessions.wording import PRIORITY_NAMES
from authorizations.permissions import covered
from catalog.models import SUSCEPTIBILITY_UNITS, ResultKind
from catalog.titres import series_text
from core.forms import SearchFilter, StyledForm
from core.ids import whole_number
from turnaround.forms import DEADLINE_NAMES

from . import findings, narrative_forms, susceptibility
from .case_models import NecropsyCase
from .intervals import is_far_outside
from .models import PERSON_NOTE, TEXT_MAX
from .permissions import can_enter
from .services import CALCULATED, UNKNOWN_LINE, Line, ShownClaim, closure, comment_text
from .values import read_number

# An empty choice line; a run's entry page words it (runs.views.RunColumnForm).
NOT_ENTERED = gettext_noop("Not entered")
NOT_DONE_HELP = f"Fill in only when the line was not done, instead of a value. {PERSON_NOTE}"
REASON_HELP = (
    "Required when a saved value changes; kept with the change in the order's history. "
    f"{PERSON_NOTE}"
)
COMMENT_HELP = f"Printed with the order's results. Empty clears the comment. {PERSON_NOTE}"
COMMENT_REASON_HELP = (
    f"Required to change a saved comment; kept with the earlier text in the order's history. "
    f"{PERSON_NOTE}"
)


# The most fields an entry form posts per line (value, qualifier, not-done reason), and besides its
# lines (the CSRF token, expected_revision, shown, reason, with room to spare).
FIELDS_PER_LINE = 3
FIELDS_BESIDE_LINES = 20


def posted_fields(request, pk):
    """The most fields the entry form of order `pk` posts, from its test revision's line count
    (core.request_limits.FIELD_LIMITS, which caps it), only while entry is open to this caller on
    this order now: the account may enter results (decided first, before the order is read: None
    for an anonymous, portal or roleless caller) and the order takes results (results.services.
    closure: None for an order or accession cancelled, an order reviewed, a specimen that takes
    no tests). None, the default budget, for any other request and an order that does not
    exist."""
    if not can_enter(request.user):
        return None
    order = (
        OrderedTest.objects.select_related("accession", "specimen", "test_revision")
        .filter(covered(request.user, "entry"), pk=pk)
        .first()
    )
    if order is None or closure(order) is not None:
        return None
    lines = order.test_revision.content.get("components") or ()
    count = sum(line["kind"] == ResultKind.CULTURE for line in lines)
    extra = 2 * count * findings.references(order).count() if count else 0
    # Four sections, print choice, not-done reason and up to two local snippet controls.
    extra += (8 - FIELDS_PER_LINE) * sum(line["kind"] == ResultKind.NARRATIVE for line in lines)
    extra += sum(
        susceptibility.drug_count(line)
        for line in lines
        if susceptibility.is_susceptibility(line["kind"])
    )
    return FIELDS_BESIDE_LINES + FIELDS_PER_LINE * len(lines) + extra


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
    for token in (text or "").split():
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


def far_text(far):
    """The far values an entry page asks to confirm, as it posts them back: each line's component
    id and value as typed (EntryForm.far_lines)."""
    return " ".join(f"{component.component_id}={text}" for component, text in far)


class EntryForm(StyledForm, forms.Form):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    shown = forms.CharField(widget=forms.HiddenInput, required=False)
    reason = forms.CharField(
        label="Reason for changing saved values",
        required=False,
        max_length=TEXT_MAX,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=REASON_HELP,
    )
    far_shown = forms.CharField(widget=forms.HiddenInput, required=False)
    confirm_far = forms.BooleanField(
        label="These values are correct as typed",
        required=False,
        help_text="Check each value against the instrument or the request before you save.",
    )
    kept_revision = "expected_revision"

    def __init__(self, *args, lines, offered, references=(), **kwargs):
        """`lines`: results.selectors.ResultLine in print order; `offered`: a choice line's
        component id to the ChoiceValues it offers (catalog.selectors.offered_choice_values, and
        the value just posted for that line). Both read in the page's one reading."""
        super().__init__(*args, **kwargs)
        self.lines = lines
        self.rows = []
        self.references = references
        for line in lines:
            component, result = line.component, line.result
            if component.calculation:
                self.rows.append({"line": line})
                continue
            name = f"line-{component.component_id}"
            not_done = f"{name}-not-done"
            qualifier = None
            findings_rows = []
            drugs = []
            sections = []
            gross = False
            if susceptibility.is_susceptibility(component.kind):
                drugs = self._drug_fields(component, result, offered[component.component_id])
            elif component.kind == ResultKind.NUMERIC:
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
            elif component.kind == ResultKind.NARRATIVE:
                sections = narrative_forms.add_narrative(self, name, result)
            elif component.kind == ResultKind.TITRE:
                series = series_text(component.titre)
                mark = "Demonstration settings. " if component.titre["is_demo"] else ""
                self.fields[name] = forms.CharField(
                    label=component.name,
                    required=False,
                    max_length=16,
                    help_text=(
                        f"{mark}Enter a dilution from the ordered series ({series}). "
                        "Include < or > before the dilution when reported."
                    ),
                    widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}),
                )
            elif component.kind == ResultKind.CULTURE:
                self.fields[name] = forms.ChoiceField(
                    label=component.name,
                    required=False,
                    choices=[
                        ("", "Not entered"),
                        (findings.GROWTH, findings.GROWTH),
                        (findings.NO_GROWTH, findings.NO_GROWTH),
                    ],
                    help_text=(
                        "Copy the supplied finding. For Growth, include each listed reference "
                        "with its amount. A missing identification keeps the report preliminary."
                    ),
                )
                findings_rows = self._finding_fields(name, result, offered[component.component_id])
            elif component.kind == ResultKind.CHOICE:
                choices = [("", NOT_ENTERED)] + [
                    (str(value.pk), value.label)
                    for value in offered.get(component.component_id, [])
                ]
                self.fields[name] = forms.ChoiceField(
                    label=component.name, required=False, choices=choices
                )
            else:
                gross = (
                    len(lines) == 1
                    and result is not None
                    and NecropsyCase.objects.filter(first_finding__result_id=result.pk).exists()
                )
                text_field = narrative_forms.SectionText if gross else forms.CharField
                self.fields[name] = text_field(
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
            if component.kind == ResultKind.TEXT and gross:
                self.fields[not_done].disabled = True
                self.fields[not_done].help_text = "A case requires the supplied gross findings."
            if result is not None:
                self.initial.setdefault(not_done, result.not_done_reason)
                if drugs:
                    pass
                elif result.choice_id:
                    self.initial.setdefault(name, str(result.choice_id))
                elif qualifier and result.qualifier and not result.not_done_reason:
                    self.initial.setdefault(qualifier, result.qualifier)
                    self.initial.setdefault(name, result.value_text[1:].strip())
                elif not result.not_done_reason:
                    self.initial.setdefault(name, result.value_text)
            self.rows.append(
                {
                    "line": line,
                    "value": None
                    if susceptibility.is_susceptibility(component.kind)
                    else self[name],
                    "drugs": drugs,
                    "qualifier": self[qualifier] if qualifier else None,
                    "not_done": self[not_done],
                    "references": findings_rows,
                    "narrative": sections,
                }
            )
        for field in self.fields.values():
            css = "form-select" if isinstance(field.widget, forms.Select) else "form-control"
            field.widget.attrs.setdefault("class", css)

    def _finding_fields(self, name, result, offered):
        rows = []
        previous = findings.saved_rows(result)
        for record in self.references:
            saved = previous.get(record.pk, {})
            row = {"reference": record.display_code}
            for field in findings.FIELDS:
                key = f"{name}-{record.pk}-{field}"
                current = findings.selected(saved, field)
                self.initial[key] = str(current) if current else ""
                posted = whole_number(self.data.get(key))
                empty = "Not listed" if field == "amount" else "Not supplied"
                choices = [("", empty)]
                for choice in offered[field]:
                    if choice.is_active or choice.pk in (current, posted):
                        text = f"{choice.label} ({choice.code})"
                        if choice.pk == current and saved[field]["label"] != choice.label:
                            text = f"{findings.label(saved[field])} · saved"
                        if not choice.is_active:
                            text += " · retired"
                        choices.append((str(choice.pk), text))
                self.fields[key] = forms.ChoiceField(
                    label=field.capitalize(), required=False, choices=choices
                )
                row[field] = self[key]
            rows.append(row)
        return rows

    def _drug_fields(self, component, result, offered):
        """A value box per drug of the panel: the active drugs, and the drugs the line holds."""
        unit = SUSCEPTIBILITY_UNITS[component.kind]
        kept = susceptibility.saved_values(result)
        rows = []
        for drug in offered:
            key = susceptibility.field_name(component.component_id, drug.pk)
            self.fields[key] = forms.CharField(
                label=drug.label if drug.is_active else f"{drug.label} · retired",
                required=False,
                max_length=40,
                help_text=f"{unit}. Leave empty when not tested.",
                widget=forms.TextInput(
                    attrs={"autocomplete": "off", "spellcheck": "false", "inputmode": "decimal"}
                ),
            )
            self.initial.setdefault(key, kept.get(drug.pk, ""))
            rows.append(self[key])
        return rows

    def measurements_for(self, component, data):
        if not susceptibility.is_susceptibility(component.kind):
            return ()
        prefix = f"line-{component.component_id}-drug-"
        rows = []
        for key, text in data.items():
            if key.startswith(prefix) and key in self.fields and (text or "").strip():
                drug = whole_number(key[len(prefix) :])
                if drug is not None:
                    rows.append(susceptibility.Measurement(drug, text.strip()))
        return tuple(sorted(rows))

    def references_for(self, component, data):
        if component.kind != ResultKind.CULTURE:
            return ()
        rows = []
        for record in self.references:
            prefix = f"line-{component.component_id}-{record.pk}"
            amount = whole_number(data.get(f"{prefix}-amount"))
            identification = whole_number(data.get(f"{prefix}-identification"))
            if amount or identification:
                rows.append(findings.Reference(record.pk, amount, identification))
        return tuple(rows)

    def clean(self):
        cleaned = super().clean()
        named = {key for key in self.data if key.startswith("line-") and key not in self.fields}
        if named:
            calculated = {
                str(line.component.component_id)
                for line in self.lines
                if line.component.calculation
            }
            if any(key.split("-", 2)[1] in calculated for key in named):
                raise ValidationError(CALCULATED)
            raise ValidationError(UNKNOWN_LINE)
        for row in self.rows:
            for reference in row.get("references", ()):
                amount, identification = reference["amount"], reference["identification"]
                if amount.name not in self.data or identification.name not in self.data:
                    raise ValidationError(
                        "The numbered references changed. Check the entry and save again."
                    )
                if cleaned.get(identification.name) and not cleaned.get(amount.name):
                    self.add_error(amount.name, findings.AMOUNT_NEEDED)
        return cleaned

    def service_lines(self):
        """The lines as results.services takes them (call after is_valid). A numeric line's value
        is its qualifier and number as typed; a choice its value's id."""
        lines = {}
        for line in self.lines:
            component = line.component
            if component.calculation:
                continue
            name = f"line-{component.component_id}"
            value = self.cleaned_data.get(name) or ""
            if component.kind == ResultKind.NARRATIVE:
                value = narrative_forms.entry(self.cleaned_data, name)
            elif component.kind == ResultKind.NUMERIC:
                qualifier = self.cleaned_data.get(f"{name}-qualifier") or ""
                value = f"{qualifier}{value.strip()}"
            elif component.kind == ResultKind.CHOICE:
                value = whole_number(value) if value else ""
            lines[component.component_id] = Line(
                value=value,
                not_done=self.cleaned_data.get(f"{name}-not-done") or "",
                findings=self.references_for(component, self.cleaned_data),
                susceptibility=self.measurements_for(component, self.cleaned_data),
            )
        return lines

    def raw_values(self):
        """What was posted, as results.services.compare_claims takes it, for a form that did not
        validate: each line's value and reason as sent, the claim and the revision."""
        data, lines = self.data, {}
        for line in self.lines:
            component = line.component
            if component.calculation:
                continue
            name = f"line-{component.component_id}"
            value = data.get(name) or ""
            if component.kind == ResultKind.NARRATIVE:
                value = narrative_forms.entry(data, name)
            elif component.kind == ResultKind.NUMERIC:
                value = f"{data.get(f'{name}-qualifier') or ''}{value.strip()}"
            elif component.kind == ResultKind.CHOICE:
                value = whole_number(value) or ""
            lines[component.component_id] = Line(
                value=value,
                not_done=data.get(f"{name}-not-done") or "",
                findings=self.references_for(component, data),
                susceptibility=self.measurements_for(component, data),
            )
        return {
            "expected_revision": whole_number(data.get("expected_revision") or ""),
            "lines": lines,
            "shown": parse_claim(data.get("shown")),
        }

    def far_lines(self, intervals):
        """The (component, value as typed) of the numeric lines whose number lies far outside the
        interval a save would judge it against (`intervals`: results.intervals.entry_intervals;
        results.intervals.is_far_outside). Call after is_valid. A line not done, a value that does
        not read as a number (the save says why) and a value unchanged from the one saved are
        left out: a saved value is confirmed once."""
        far = []
        for line in self.lines:
            component = line.component
            interval = intervals.get(component.component_id)
            if interval is None:
                continue
            name = f"line-{component.component_id}"
            if self.cleaned_data.get(f"{name}-not-done"):
                continue
            qualifier = self.cleaned_data.get(f"{name}-qualifier") or ""
            text = f"{qualifier}{(self.cleaned_data.get(name) or '').strip()}"
            saved = line.result
            if not text or (
                saved is not None
                and not saved.not_done_reason
                and saved.value_text.replace(" ", "") == text.replace(" ", "")
            ):
                continue
            try:
                reading = read_number(text, decimals=component.decimals or 0)
            except ValidationError:
                continue
            if is_far_outside(reading, interval, component.unit_id):
                far.append((component, text))
        return far

    def far_confirmed(self, far):
        """Whether the tick confirms exactly the far values `far` (far_lines): the page posts the
        values it asked about (`far_shown`, far_text), so a tick given for other values, or kept
        on a page drawn again after another refusal, confirms nothing new."""
        return bool(self.cleaned_data.get("confirm_far")) and (
            self.cleaned_data.get("far_shown") or ""
        ) == far_text(far)

    def values(self):
        return {
            "expected_revision": self.cleaned_data["expected_revision"],
            "lines": self.service_lines(),
            "shown": parse_claim(self.cleaned_data.get("shown")),
            "reason": self.cleaned_data.get("reason") or "",
        }


class CommentText(forms.CharField):
    """The comment's box: its line endings read as LF before its length is checked (a browser
    posts a line break as CR LF and counts it as one character), as the service stores them."""

    def to_python(self, value):
        value = super().to_python(value)
        return comment_text(value) if isinstance(value, str) else value


class CommentForm(StyledForm, forms.Form):
    """The order's comment, written or changed with a reason (results.services.save_comment). It
    carries the comment's own revision as drawn (`expected_revision`; 0 before the first), not the
    order's; a change of the order's results never refuses it, nor it them. The reason is asked
    only once a comment is saved."""

    kept_revision = "expected_revision"  # accounts.kept: a copy is saved against this revision

    expected_revision = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    text = CommentText(
        label="Comment",
        required=False,
        max_length=TEXT_MAX,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=COMMENT_HELP,
    )
    reason = forms.CharField(
        label="Reason for change",
        required=False,
        max_length=TEXT_MAX,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=COMMENT_REASON_HELP,
    )

    def __init__(self, *args, comment, **kwargs):
        """`comment`: the OrderComment, or None before the first, read in the page's reading."""
        super().__init__(*args, **kwargs)
        self.initial.setdefault("expected_revision", comment.revision if comment else 0)
        self.initial.setdefault("text", comment.text if comment else "")
        if comment is None:
            del self.fields["reason"]


class CompleteForm(StyledForm, forms.Form):
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    kept_revision = "expected_revision"


# How far result entry has gone on an order (results.selectors.filter_progress).
PROGRESS_NAMES = {
    "": pgettext_lazy("entry progress", "Any progress"),
    "none": pgettext_lazy("entry progress", "Not started"),
    "some": pgettext_lazy("entry progress", "Partly entered"),
    "ready": pgettext_lazy("entry progress", "Ready to complete"),
}


class EntryWorklistFilter(SearchFilter):
    """A section's entry worklist: search by accession, specimen, animal or test; STAT or routine;
    overdue, due today or without a target (the Turnaround page's deadline filter); how many lines
    are entered. In the person's language, like the page (core.language)."""

    priority = forms.ChoiceField(
        label=_("Priority"),
        required=False,
        choices=[
            ("", _("Any priority")),
            (Priority.STAT, PRIORITY_NAMES[Priority.STAT]),
            (Priority.ROUTINE, PRIORITY_NAMES[Priority.ROUTINE]),
        ],
        widget=forms.Select,
    )
    deadline = forms.ChoiceField(
        label=pgettext_lazy("turnaround", "Deadline"),
        required=False,
        choices=DEADLINE_NAMES,
        widget=forms.Select,
    )
    progress = forms.ChoiceField(
        label=_("Lines entered"),
        required=False,
        choices=list(PROGRESS_NAMES.items()),
        widget=forms.Select,
    )


# --- Independent review -------------------------------------------------------------------------

RETURN_REASON_HELP = (
    "Required to return the order: what the entrant should check or correct. It is kept in the "
    f"order's history. {PERSON_NOTE}"
)


def review_claim_text(order, comment):
    """The `shown` claim of a review page: the revisions of the order's accession and specimen
    (read along with it), of the received specimen that specimen was made from (itself when it
    was received) and of its comment (0 without one), drawn from the page's reading."""
    from .reviews import received_of

    return (
        f"a{order.accession.revision} s{order.specimen.revision} "
        f"r{received_of(order.specimen).revision} "
        f"c{comment.revision if comment is not None else 0}"
    )


def parse_review_claim(text):
    """A results.reviews.ReviewClaim from posted text, or None when it does not say all four
    revisions once each (the service then refuses as not saying what the page showed)."""
    from .reviews import ReviewClaim

    found = {}
    for token in (text or "").split():
        kind, number = token[:1], whole_number(token[1:])
        if kind not in ("a", "s", "r", "c") or number is None or kind in found:
            return None
        found[kind] = number
    if set(found) != {"a", "s", "r", "c"}:
        return None
    return ReviewClaim(
        accession=found["a"], specimen=found["s"], received=found["r"], comment=found["c"]
    )


class ReviewForm(StyledForm, forms.Form):
    """Accept an order's results or return them to the entrant with a reason
    (results.reviews.review_order). It carries the order's revision as drawn and the claim of the
    accession, specimen and comment it showed (`shown`); both are kept with what is typed when a
    session ends by a limit (accounts.kept), so a decision given back is checked against the page
    as it stood when it was typed."""

    kept_revision = "expected_revision"
    kept_claim = "shown"

    decision = forms.ChoiceField(
        label="Decision",
        choices=[
            ("accepted", "Accept the results"),
            ("returned", "Return them to the entrant"),
        ],
        widget=forms.RadioSelect,
        error_messages={"required": "Choose whether to accept the results or return them."},
        help_text="Accepting locks the results: they change only through an amendment.",
    )
    reason = forms.CharField(
        label="Reason for returning",
        required=False,
        max_length=TEXT_MAX,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=RETURN_REASON_HELP,
    )
    expected_revision = forms.IntegerField(widget=forms.HiddenInput)
    shown = forms.CharField(widget=forms.HiddenInput, required=False)

    def restore_kept_claim(self, value, given):
        """A copy given back after a session end carries the claim it was typed against (its
        digest checked by accounts.kept), so its save is compared with the page as it stood; a
        copy without a readable claim carries none, and its save is refused as not saying what
        the page showed."""
        self.initial["shown"] = value if parse_review_claim(value) is not None else ""

    def values(self):
        """The service's arguments (call after is_valid); `shown` None when unreadable."""
        return {
            "expected_revision": self.cleaned_data["expected_revision"],
            "shown": parse_review_claim(self.cleaned_data.get("shown")),
            "decision": self.cleaned_data["decision"],
            "reason": self.cleaned_data.get("reason") or "",
        }


# Of the Priority filter on the two lists below.
PRIORITY_CHOICES = [
    ("", _("Any priority")),
    *((value, PRIORITY_NAMES[value]) for value in (Priority.STAT, Priority.ROUTINE)),
]


class ReviewQueueFilter(SearchFilter):
    """The review queue: search by accession, specimen, animal or test; whose review (yours, the
    default: orders whose values you neither entered nor changed; or any reviewer's); STAT only.
    In the person's language, like the page (core.language)."""

    reviewer = forms.ChoiceField(
        label=pgettext_lazy("review filter", "Waiting for"),
        required=False,
        choices=[
            ("", pgettext_lazy("review filter", "Your review")),
            ("any", pgettext_lazy("review filter", "Any reviewer")),
        ],
        widget=forms.Select,
    )
    priority = forms.ChoiceField(
        label=_("Priority"),
        required=False,
        choices=PRIORITY_CHOICES,
        widget=forms.Select,
    )


class ReturnedFilter(SearchFilter):
    """Orders returned to the entrant: search by accession, specimen, animal or test; whose
    values; STAT only. In the person's language, like the page (core.language)."""

    entrant = forms.ChoiceField(
        label=pgettext_lazy("returned filter", "Returned to"),
        required=False,
        choices=[
            ("", pgettext_lazy("returned filter", "Any entrant")),
            ("me", pgettext_lazy("returned filter", "You")),
        ],
        widget=forms.Select,
    )
    priority = forms.ChoiceField(
        label=_("Priority"),
        required=False,
        choices=PRIORITY_CHOICES,
        widget=forms.Select,
    )
