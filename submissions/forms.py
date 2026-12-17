"""A declaration, or the actual receipt next to it. The same controls work without scripts.

The signed page names its author, organization, optional request and stable child rows.
Only the server adds or removes rows. Each choice also carries its own revision digest.
"""

from uuid import uuid4

from django import forms
from django.core import signing
from django.core.exceptions import PermissionDenied, SuspiciousOperation, ValidationError

from accessions.forms import quiet
from accessions.models import Purpose, Route
from accessions.specimen_models import MAX_CONTAINERS, ContainerProblem, CoolantState
from animals.models import IdentifierScheme
from core.forms import StyledForm

from .choices import SITE_REQUIRED, STALE, Choices, label, offered_label, token
from .declarations import MAX_ANIMALS, MAX_SPECIMENS, AnimalLine, Declaration, SpecimenLine

SALT = "submissions.rows"


def _state(owner, original, claim):
    if claim is not None:
        try:
            state = signing.loads(claim, salt=SALT)
        except signing.BadSignature as exc:
            raise SuspiciousOperation("Invalid request form.") from exc
        if state["owner"] != owner:
            raise PermissionDenied("This form belongs to another account, organization or request.")
        return state
    rows = {"a1": ["s1"]}
    if original:
        rows = {
            row["key"]: [item["key"] for item in row["specimens"]]
            for row in original.declaration["animals"]
        }
    return {
        "owner": owner,
        "token": uuid4().hex,
        "rows": rows,
        "last_animal": max(int(key[1:]) for key in rows),
        "last_specimen": max(int(item[1:]) for items in rows.values() for item in items),
    }


def _change(state, action, data):
    rows = state["rows"]
    if action == "animal" or action.startswith("specimen:"):
        if sum(map(len, rows.values())) >= MAX_SPECIMENS:
            raise ValidationError(f"A request can have up to {MAX_SPECIMENS} specimens.")
        if action == "animal":
            if len(rows) >= MAX_ANIMALS:
                raise ValidationError(f"A request can have up to {MAX_ANIMALS} animals.")
            state["last_animal"] += 1
            key = f"a{state['last_animal']}"
            rows[key] = []
        else:
            key = action.split(":")[1]
            if key not in rows:
                raise SuspiciousOperation
        state["last_specimen"] += 1
        new = f"s{state['last_specimen']}"
        rows[key].append(new)
        data[f"{new}_containers"] = 1
        return f"{key}_name" if action == "animal" else f"{new}_type"
    verb, _, key = action.partition(":")
    if verb == "remove":
        if key in rows and len(rows) > 1:
            del rows[key]
            return f"{next(reversed(rows))}_name"
        for items in rows.values():
            if key in items and len(items) > 1:
                items.remove(key)
                return f"{items[-1]}_type"
    if verb == "find" and key in rows:
        return f"{key}_match"
    if verb == "offer" and any(key in items for items in rows.values()):
        return f"{key}_requested"
    raise SuspiciousOperation("Unknown request row action.")


def _defaults(original):
    if not original:
        return {}
    copy = original.declaration
    values = {
        "reference": copy["reference"],
        "site": token(copy["site"]),
        "collected_on": copy["collected_on"],
    }
    for animal in copy["animals"]:
        key = animal["key"]
        values[f"{key}_species"] = token(animal["species"])
        for name in ("name", "scheme", "identifier"):
            values[f"{key}_{name}"] = animal[name]
        values[f"{key}_search"] = animal["identifier"] or animal["name"]
        for item in animal["specimens"]:
            key = item["key"]
            values[f"{key}_type"] = token(item["type"])
            values[f"{key}_containers"] = item["containers"]
            values[f"{key}_requested"] = [token(row) for row in item["requested"]]
    return values


def _choice(title, rows, empty="Choose one", **kwargs):
    return forms.ChoiceField(
        label=title,
        choices=[("", empty), *((key, label(row)) for key, row in rows.items())],
        error_messages={"invalid_choice": STALE},
        **kwargs,
    )


def _animal_label(row):
    identifiers = [item["value"] for item in row["identifiers"]]
    return " · ".join(part for part in [row["number"], row["name"], *identifiers] if part)


class RequestForm(StyledForm, forms.Form):
    kept_claim = "claim"
    claim = forms.CharField(widget=forms.HiddenInput)
    reference = forms.CharField(label="Reference", required=False, max_length=60)
    collected_on = forms.DateField(
        label="Collection date", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )

    def __init__(self, *, user, original=None, data=None, taken=None):
        self.choices = Choices(user, original)
        self.receiving = original is not None
        self.refresh = data.get("change", "") if data is not None else ""
        owner = [user.pk, self.choices.client_id, original.pk if original else None]
        initial = _defaults(original)
        values = taken.values if taken else initial
        claim = data.get("claim", "") if data is not None else values.get("claim")
        self.state = _state(owner, original, claim)
        focus, problem = None, None
        if data is not None:
            data = data.copy()
            if self.refresh:
                try:
                    focus = _change(self.state, self.refresh, data)
                except ValidationError as exc:
                    problem = exc
            values = data
        initial["claim"] = signing.dumps(self.state, salt=SALT, compress=True)
        if data is not None:
            data["claim"] = initial["claim"]
        super().__init__(data=data, initial=initial)
        # A site-limited portal account is never offered No site (submit_request refuses it).
        open_site = self.choices.allows_no_site
        self.fields["site"] = _choice(
            "Submitting site",
            self.choices.sites,
            empty="No site" if open_site else "Choose one",
            required=not open_site,
            help_text="Access to the resulting accession depends on the site recorded at receipt.",
        )
        if not open_site:
            self.fields["site"].error_messages["required"] = SITE_REQUIRED
        if self.receiving:
            self.fields["route"] = forms.ChoiceField(
                label="How it came", choices=[("", "Choose one"), *Route.choices]
            )
            self.fields["purpose"] = forms.ChoiceField(
                label="Purpose of testing", choices=[("", "Choose one"), *Purpose.choices]
            )
            self.fields["reason"] = forms.CharField(
                label="Reason for differences",
                required=False,
                max_length=1000,
                widget=forms.Textarea(attrs={"rows": 2}),
                help_text="Explain changes. Keep personal details out of history.",
            )
        self.animals = [
            self._animal(key, items, values) for key, items in self.state["rows"].items()
        ]
        self.changed_choices = False
        for name, field in self.fields.items():
            select = isinstance(field.widget, forms.Select)
            field.widget.attrs.setdefault("class", "form-select" if select else "form-control")
            if isinstance(field, forms.ChoiceField) and values.get(name):
                try:
                    field.clean(self[name].value() if data is not None else values[name])
                except ValidationError:
                    self.changed_choices = True
        if self.refresh:
            quiet(self)
            if problem:
                self.add_error(None, problem)
            elif focus in self.fields:
                self.fields[focus].widget.attrs["autofocus"] = True

    def restore_kept_claim(self, claim, given):
        # The signed layout has already been checked before creating any dynamic fields.
        if not claim:
            given.clear()

    def _add(self, key, name, field):
        full = f"{key}_{name}"
        self.fields[full] = field
        return self[full]

    def _animal(self, key, items, values):
        species = values.get(f"{key}_species", "")
        row = {
            "key": key,
            "name": self._add(
                key,
                "name",
                forms.CharField(
                    label="Animal name",
                    required=False,
                    max_length=80,
                    help_text="Give a name, an identifier or both.",
                ),
            ),
            "species": self._add(key, "species", _choice("Species", self.choices.species)),
            "scheme": self._add(
                key,
                "scheme",
                forms.ChoiceField(
                    label="Identifier scheme",
                    required=False,
                    choices=[("", "No identifier"), *IdentifierScheme.choices],
                ),
            ),
            "identifier": self._add(
                key,
                "identifier",
                forms.CharField(label="Identifier", required=False, max_length=60),
            ),
            "specimens": [self._specimen(item, species, values) for item in items],
        }
        if self.receiving:
            text = values.get(f"{key}_search", "")
            chosen = values.get(f"{key}_match", "")
            matches = self.choices.matches(species, text, "" if chosen == "new" else chosen)
            row["search"] = self._add(
                key,
                "search",
                forms.CharField(
                    label="Find by animal name, number or identifier",
                    required=False,
                    max_length=100,
                ),
            )
            row["match"] = self._add(
                key,
                "match",
                forms.ChoiceField(
                    label="Animal record",
                    choices=[
                        ("", "Choose a record"),
                        ("new", "Record a new animal"),
                        *((k, _animal_label(v)) for k, v in matches.items()),
                    ],
                    help_text="Up to 20 matches. Existing records stay unchanged.",
                    error_messages={"invalid_choice": STALE},
                ),
            )
        return row

    def _specimen(self, key, species, values):
        kind = values.get(f"{key}_type", "")
        offered = self.choices.offer(species, kind)
        row = {
            "key": key,
            "type": self._add(key, "type", _choice("Specimen type", self.choices.types)),
            "containers": self._add(
                key,
                "containers",
                forms.IntegerField(
                    label="Containers",
                    min_value=1,
                    max_value=MAX_CONTAINERS,
                    initial=1,
                    widget=forms.TextInput(attrs={"inputmode": "numeric", "maxlength": 2}),
                ),
            ),
            "requested": self._add(
                key,
                "requested",
                forms.MultipleChoiceField(
                    label="Tests and panels",
                    choices=[(k, offered_label(v)) for k, v in offered.items()],
                    help_text="Choose each test once, including panel members.",
                    error_messages={
                        "invalid_choice": STALE,
                        "required": "Show the tests and panels, then choose at least one.",
                    },
                ),
            ),
            "ready": species in self.choices.species and kind in self.choices.types,
            "offered": bool(offered),
        }
        if self.receiving:
            row["coolant"] = self._add(
                key,
                "coolant",
                forms.ChoiceField(
                    label="Coolant on arrival", choices=[("", "Choose one"), *CoolantState.choices]
                ),
            )
            row["problems"] = self._add(
                key,
                "problems",
                forms.MultipleChoiceField(
                    label="Container problems", choices=ContainerProblem.choices, required=False
                ),
            )
        return row

    def declaration(self):
        values = self.cleaned_data
        animals = []
        for key, items in self.state["rows"].items():
            match = values.get(f"{key}_match", "")
            animals.append(
                AnimalLine(
                    key=key,
                    name=values[f"{key}_name"],
                    species=values[f"{key}_species"],
                    scheme=values[f"{key}_scheme"],
                    identifier=values[f"{key}_identifier"],
                    match="" if match == "new" else match,
                    specimens=tuple(
                        SpecimenLine(
                            key=item,
                            specimen_type=values[f"{item}_type"],
                            containers=values[f"{item}_containers"],
                            requested=tuple(values[f"{item}_requested"]),
                            coolant=values.get(f"{item}_coolant", ""),
                            problems=tuple(values.get(f"{item}_problems", ())),
                        )
                        for item in items
                    ),
                )
            )
        return Declaration(
            values["reference"], values["site"], values["collected_on"], tuple(animals)
        )
