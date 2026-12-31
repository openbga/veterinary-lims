"""An animal's sex and age, a group's kind and an identifier's scheme as a translated page names
them, in the person's language (core.language): the signalment of a subject (accessions.wording),
the portal's request form (submissions.forms), an organization's page (clients.views), a group's
page with its history and the group form, with the notice that a group's name is taken
(animals.group_views), an animal's page with its history and the forms of an animal and its
identifiers, with their notices, their comparison of animals and what static/js/animal-form.js says
(animals.forms, animals.animal_views), and the taxonomic groups, statuses and history of the Species
list, a species' page and the forms of a species and its breeds (animals.views). Pages that are
still in English show the model's own labels, and so do their history and the audit trail. In
English the two are the same words. Names, species and breeds are records and stay as entered."""

import re

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.translation import (
    get_language,
    gettext,
    ngettext,
    npgettext,
    pgettext,
    pgettext_lazy,
)

from core.history import changes_basis
from core.models import AuditEvent
from core.templatetags.interface_language import frame_code, in_order

from .group_selectors import worded_premises
from .models import Breed, GroupKind, IdentifierScheme, Species, TaxonomicGroup
from .vocabulary import INTERVAL_BASIS_FIELDS, AgeUnit, Sex, age_parts

# A subject's signalment tags ({% signalment translated=True %}).
SEX_NAMES = {
    Sex.MALE: pgettext_lazy("animal sex", "Male"),
    Sex.FEMALE: pgettext_lazy("animal sex", "Female"),
    Sex.MALE_CASTRATED: pgettext_lazy("animal sex", "Castrated male"),
    Sex.FEMALE_SPAYED: pgettext_lazy("animal sex", "Spayed female"),
    Sex.UNKNOWN: pgettext_lazy("animal sex", "Sex unknown"),
}
GROUP_KIND_NAMES = {
    GroupKind.HERD: pgettext_lazy("animal group", "Herd"),
    GroupKind.FLOCK: pgettext_lazy("animal group", "Flock"),
    GroupKind.PEN: pgettext_lazy("animal group", "Pen"),
    GroupKind.TANK: pgettext_lazy("animal group", "Tank"),
    GroupKind.LOT: pgettext_lazy("animal group", "Lot"),
    GroupKind.OTHER: pgettext_lazy("animal group", "Other"),
}
GROUP_ACTIVE = pgettext_lazy("animal group status", "Active")
GROUP_INACTIVE = pgettext_lazy("animal group status", "Inactive")
ANIMAL_ACTIVE = pgettext_lazy("animal status", "Active")
ANIMAL_INACTIVE = pgettext_lazy("animal status", "Inactive")
IDENTIFIER_ACTIVE = pgettext_lazy("identifier status", "Active")
IDENTIFIER_INACTIVE = pgettext_lazy("identifier status", "Inactive")
# Under a heading that already says Sex.
SEX_COLUMN_NAMES = {**SEX_NAMES, Sex.UNKNOWN: pgettext_lazy("animal sex", "Unknown")}
SCHEME_NAMES = {
    IdentifierScheme.AIN: pgettext_lazy(
        "identifier scheme", "Official animal identification number (AIN)"
    ),
    IdentifierScheme.MICROCHIP: pgettext_lazy("identifier scheme", "Microchip"),
    IdentifierScheme.NUES_TAG: pgettext_lazy("identifier scheme", "NUES ear tag"),
    IdentifierScheme.EAR_TAG: pgettext_lazy("identifier scheme", "Ear tag"),
    IdentifierScheme.TATTOO: pgettext_lazy("identifier scheme", "Tattoo"),
    IdentifierScheme.BRAND: pgettext_lazy("identifier scheme", "Brand"),
    IdentifierScheme.REGISTRATION: pgettext_lazy("identifier scheme", "Registration number"),
    IdentifierScheme.CLIENT_OWN: pgettext_lazy("identifier scheme", "Client's own number"),
    IdentifierScheme.OTHER: pgettext_lazy("identifier scheme", "Other"),
}
AGE_UNIT_NAMES = {
    AgeUnit.DAYS: pgettext_lazy("age unit", "Days"),
    AgeUnit.WEEKS: pgettext_lazy("age unit", "Weeks"),
    AgeUnit.MONTHS: pgettext_lazy("age unit", "Months"),
    AgeUnit.YEARS: pgettext_lazy("age unit", "Years"),
}
SPECIES_ACTIVE = pgettext_lazy("species status", "Active")
SPECIES_RETIRED = pgettext_lazy("species status", "Retired")
BREED_ACTIVE = pgettext_lazy("breed status", "Active")
BREED_RETIRED = pgettext_lazy("breed status", "Retired")
TAXONOMIC_GROUP_NAMES = {
    TaxonomicGroup.CANINE: pgettext_lazy("taxonomic group", "Canine"),
    TaxonomicGroup.FELINE: pgettext_lazy("taxonomic group", "Feline"),
    TaxonomicGroup.EQUINE: pgettext_lazy("taxonomic group", "Equine"),
    TaxonomicGroup.BOVINE: pgettext_lazy("taxonomic group", "Bovine"),
    TaxonomicGroup.OVINE: pgettext_lazy("taxonomic group", "Ovine"),
    TaxonomicGroup.CAPRINE: pgettext_lazy("taxonomic group", "Caprine"),
    TaxonomicGroup.PORCINE: pgettext_lazy("taxonomic group", "Porcine"),
    TaxonomicGroup.CAMELID: pgettext_lazy("taxonomic group", "Camelid"),
    TaxonomicGroup.CERVID: pgettext_lazy("taxonomic group", "Cervid"),
    TaxonomicGroup.AVIAN: pgettext_lazy("taxonomic group", "Avian"),
    TaxonomicGroup.LAGOMORPH: pgettext_lazy("taxonomic group", "Lagomorph"),
    TaxonomicGroup.RODENT: pgettext_lazy("taxonomic group", "Rodent"),
    TaxonomicGroup.MUSTELID: pgettext_lazy("taxonomic group", "Mustelid"),
    TaxonomicGroup.OTHER_MAMMAL: pgettext_lazy("taxonomic group", "Other mammal"),
    TaxonomicGroup.REPTILE: pgettext_lazy("taxonomic group", "Reptile"),
    TaxonomicGroup.AMPHIBIAN: pgettext_lazy("taxonomic group", "Amphibian"),
    TaxonomicGroup.FISH: pgettext_lazy("taxonomic group", "Fish"),
    TaxonomicGroup.INVERTEBRATE: pgettext_lazy("taxonomic group", "Invertebrate"),
    TaxonomicGroup.OTHER: pgettext_lazy("taxonomic group", "Other"),
}
# What animals.services records of an identifier.
IDENTIFIER_ACTIONS = {
    "animal_identifier.added": pgettext_lazy("history", "Animal identifier added"),
    "animal_identifier.updated": pgettext_lazy("history", "Animal identifier updated"),
}


def _counted(count, unit):
    """The active language's words for `count` `unit`s, with %(num)d where the number goes."""
    return {
        AgeUnit.DAYS: npgettext("animal age", "%(num)d day", "%(num)d days", count),
        AgeUnit.WEEKS: npgettext("animal age", "%(num)d week", "%(num)d weeks", count),
        AgeUnit.MONTHS: npgettext("animal age", "%(num)d month", "%(num)d months", count),
        AgeUnit.YEARS: npgettext("animal age", "%(num)d year", "%(num)d years", count),
    }[unit]


def worded_count(count, unit, estimated):
    """An age of `count` `unit`s as animals.vocabulary.Age.describe words it, in the active
    language."""
    text = _counted(count, unit) % {"num": count}
    return pgettext("animal age", "about %(age)s") % {"age": text} if estimated else text


def worded_age(age):
    """An animals.vocabulary.Age as Age.describe words it, in the active language."""
    return worded_count(*age_parts(age.days), age.estimated)


def worded_estimate(animal):
    """The estimated age of `animal` as it was given, with its day, in the active language; "" when
    it has none. A fraction (1.5 years) takes the words of a large number, or of one where the
    language counts it so."""
    if animal.estimated_age_value is None:
        return ""
    value = animal.estimated_age_value.normalize()
    if value == value.to_integral_value():
        count = int(value)
    else:
        singular = value < SINGULAR_FRACTIONS.get(get_language(), 0)
        count = PLURAL_COUNTS["one" if singular else "other"]
    day = animal.estimated_age_given_on.isoformat()
    return format_html(
        pgettext("estimated age", "{age} on {date}"),
        age=_counted(count, animal.estimated_age_unit).replace("%(num)d", f"{value:f}"),
        date=format_html('<time datetime="{}">{}</time>', day, day),
    )


# A count of each of the categories by which a browser tells a language's plural forms apart
# (Intl.PluralRules).
PLURAL_COUNTS = {"zero": 0, "one": 1, "two": 2, "few": 3, "many": 11, "other": 100}
# The languages that say a fraction below this number as they say one (as a browser does).
SINGULAR_FRACTIONS = {"bn": 1, "fr": 2, "hi": 1}


def age_words():
    """What static/js/animal-form.js says as an age is given: its sentences, and for each unit its
    count in each plural form of the active language (those that differ from "other")."""
    units = {}
    for unit in AgeUnit:
        forms = {
            category: _counted(count, unit).replace("%(num)d", "{count}")
            for category, count in PLURAL_COUNTS.items()
        }
        units[unit.value] = {
            category: text
            for category, text in forms.items()
            if category == "other" or text != forms["other"]
        }
    return {
        "born": gettext("{age} old today."),
        "future": gettext("This day has not come yet."),
        "estimated": gettext("About {age}, as given on {date}."),
        "unknown": gettext("No age is recorded."),
        "units": units,
    }


def identifier_words():
    """What static/js/animal-form.js says as the digits of an identifier are typed."""
    return {
        "counted": gettext("{count} of {span} digits."),
        "read": gettext("{count} digits, read as {number}."),
    }


def usual_for(species):
    """The heading of the identifier schemes usual for `species`. Its name is a record: within an
    English phrase it starts with a small letter, in another language it stays as entered."""
    name = species.common_name if frame_code() else species.common_name.lower()
    return gettext("Usual for {species}").format(species=name)


def worded_sex_refusal(refusal):
    """A refusal of animals.vocabulary.check_sex with its sexes named in the active language, and
    the species as entered. It reads the same as before in English."""
    params = refusal.params
    if frame_code():
        refusal.params = {
            **params,
            "species": params["species_name"],
            "sexes": gettext(", ").join(str(SEX_COLUMN_NAMES[sex]) for sex in params["offered"]),
        }
    return refusal


def worded_compared(animals):
    """The `animals` set side by side (animals/_comparison.html), each with sex_name and age_name,
    its age today, the names the translated table shows."""
    today = timezone.localdate()
    for animal in animals:
        age = animal.age_at(today)
        animal.sex_name = SEX_COLUMN_NAMES.get(animal.sex, "")
        animal.age_name = worded_age(age) if age else ""
    return animals


def _link(name, *args, shown):
    return format_html('<a href="{}">{}</a>', reverse(name, args=args), shown)


def held_by(holder):
    """The sentence that names the animals holding an identifier, with a link to each, in the
    active language. `holder`: the identifier's scheme (as the page names it) and value, and its
    animals."""
    links = (
        _link("animal:detail", animal.pk, shown=in_order(animal)) for animal in holder["animals"]
    )
    return format_html(
        gettext("{scheme} {value} is held by {animals}."),
        scheme=holder["scheme"],
        value=format_html('<span class="vr-id">{}</span>', holder["value"]),
        animals=format_html_join(gettext(", "), "{}", ((link,) for link in links)),
    )


def about_animal(animal):
    """The line above the form that changes `animal`: what never changes."""
    return format_html(
        gettext("{number} of {organization}. The number and the organization never change."),
        number=format_html('<span class="vr-id">{}</span>', animal.number),
        organization=_link(
            "clients:client-detail", animal.client_id, shown=in_order(animal.client.name)
        ),
    )


def about_identifier(animal, identifier=None):
    """The line above the form that adds an identifier to `animal`, or changes `identifier`."""
    number = format_html('<span class="vr-id">{}</span>', animal.number)
    shown = in_order(format_html("{} {}", number, animal.name)) if animal.name else number
    link = _link("animal:detail", animal.pk, shown=shown)
    if identifier is None:
        return format_html(pgettext("new identifier", "For {animal}."), animal=link)
    return format_html(
        gettext(
            "{scheme} {value} of {animal}. An identifier's value never changes: deactivate one "
            "written wrongly and add the right one."
        ),
        scheme=SCHEME_NAMES[identifier.scheme],
        value=format_html('<span class="vr-id">{}</span>', identifier.value),
        animal=link,
    )


def worded_identifier_history(events):
    """The change `events` of an identifier, each with title, what happened."""
    for event in events:
        event.title = IDENTIFIER_ACTIONS[event.action]
    return events


def worded_identifiers(rows):
    """The identifiers `rows`, each with scheme_name, the name a translated table shows."""
    for row in rows:
        row.scheme_name = SCHEME_NAMES[row.scheme]
    return rows


def _record_names(events):
    """Species and breed names by id, for the ids the `events` of an animal name."""
    ids = {"species": set(), "breed": set()}
    for event in events:
        for state in (event.before or {}, event.after or {}):
            for name in ids:
                if state.get(name) is not None:
                    ids[name].add(state[name])
    return {
        "species": dict(
            Species.objects.filter(pk__in=ids["species"]).values_list("pk", "common_name")
        ),
        "breed": dict(Breed.objects.filter(pk__in=ids["breed"]).values_list("pk", "name")),
    }


def _animal_value(field, value, names):
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return gettext("Yes") if value else gettext("No")
    known = {**names, "sex": SEX_COLUMN_NAMES, "estimated_age_unit": AGE_UNIT_NAMES}
    return known.get(field, {}).get(value, value)


def _animal_changes(before, after, names):
    """What a change moved an animal from and to, field by field. The owner's name is a person's:
    the audit trail keeps only that it changed."""
    fields = {
        "name": gettext("Animal name"),
        "species": pgettext("one animal", "Species"),
        "breed": gettext("Breed"),
        "breed_text": gettext("Breed as written"),
        "sex": gettext("Sex"),
        "birth_date": gettext("Date of birth"),
        "estimated_age_value": gettext("Estimated age"),
        "estimated_age_unit": gettext("Age unit"),
        "estimated_age_given_on": gettext("Age given on"),
        "markings": gettext("Colour and markings"),
        "is_active": ANIMAL_ACTIVE,
    }
    changes = [
        (
            label,
            _animal_value(field, before.get(field), names),
            _animal_value(field, after.get(field), names),
        )
        for field, label in fields.items()
        if field in after and before.get(field) != after.get(field)
    ]
    if after.get("owner_name_changed"):
        changes.append(
            (gettext("Owner's name"), gettext("Not shown"), pgettext("owner's name", "Changed"))
        )
    return changes


def _animal_title(event):
    """What an `event` of an animal or one of its identifiers did."""
    if event.action == "animal.created":
        return gettext("Animal recorded")
    if event.action == "animal.updated":
        return gettext("Animal changed")
    after = event.after
    if event.action == "animal_identifier.added":
        title = gettext("Identifier added: {identifier}")
    elif after["is_active"]:
        title = gettext("Identifier reactivated: {identifier}")
    else:
        title = gettext("Identifier deactivated: {identifier}")
    named = format_html("{} {}", SCHEME_NAMES[after["scheme"]], in_order(after["value"]))
    return format_html(title, identifier=named)


def animal_history(animal, identifiers):
    """The entries of the History panel of `animal`, oldest first: its changes and those of its
    `identifiers`, in the person's language. Names, species, breeds, identifiers, markings and
    reasons stay as recorded."""
    events = list(
        AuditEvent.objects.filter(
            Q(object_type="animals.animal", object_id=str(animal.pk))
            | Q(
                object_type="animals.animalidentifier",
                object_id__in=[str(identifier.pk) for identifier in identifiers],
            )
        )
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    names = _record_names(events)
    entries = []
    for event in events:
        before, after = event.before or {}, event.after or {}
        updated = event.action == "animal.updated"
        detail = None
        if after.get("confirmed_duplicate_of"):
            detail = format_html(
                gettext(
                    "Confirmed as a different animal from {animals}, which holds the same "
                    "identifier."
                ),
                animals=format_html_join(
                    gettext(", "),
                    "{}",
                    ((in_order(number),) for number in after["confirmed_duplicate_of"]),
                ),
            )
        entries.append(
            {
                "title": _animal_title(event),
                "action": event.action,
                "at": event.occurred_at,
                "actor": event.actor,
                "reason": event.reason,
                "changes": _animal_changes(before, after, names) if updated else [],
                "detail": detail,
                "interval_basis": updated and changes_basis(before, after, INTERVAL_BASIS_FIELDS),
            }
        )
    return entries


def worded_animals(rows):
    """The animals `rows` (animals.selectors.with_identifiers), each with sex_name, and each active
    identifier with scheme_name, the names a translated table shows. The official number is AIN
    there in every language (AnimalIdentifier.scheme_short)."""
    for row in rows:
        row.sex_name = SEX_COLUMN_NAMES[row.sex]
        for identifier in row.active_identifiers:
            official = identifier.scheme == IdentifierScheme.AIN
            identifier.scheme_name = (
                identifier.scheme_short if official else SCHEME_NAMES[identifier.scheme]
            )
    return rows


def worded_groups(rows):
    """The groups `rows`, each with kind_name, the name a translated table shows."""
    for row in rows:
        row.kind_name = GROUP_KIND_NAMES[row.kind]
    return rows


# What an audit event's premises_label (ClientSite.premises_label) adds in English to the name and
# the numbers. Only a premises with a number has invented ones.
RECORDED_PREMISES = re.compile(
    r"(?P<numbered>.*?)(?P<demo>(?<=\S) \(demonstration values\))?(?P<inactive>, inactive)?",
    re.DOTALL,
)


def _recorded_premises(state, chosen_as):
    """The premises an audit event's `state` of a group names, as it was then, in the person's
    language. `chosen_as` is its label when the group was put there: a site has to be active to
    be chosen, so a label that is still the same ends in the site's own name."""
    label = state["premises_label"]
    parts = RECORDED_PREMISES.fullmatch(label)
    numbered, demo, inactive = parts["numbered"], parts["demo"], parts["inactive"]
    if inactive and label == chosen_as:
        numbered, demo, inactive = label, None, None
    if demo and not re.search(r" · (PIN|LID) ", numbered):
        numbered, demo = f"{numbered}{demo}", None
    return worded_premises(
        numbered,
        state["premises_code"],
        state["premises"],
        demonstration=bool(demo),
        active=not inactive,
    )


def _group_changes(before, after, chosen_as):
    """What a change moved a group from and to, field by field, in the person's language.
    `chosen_as`: the label its earlier premises had when the group was put there."""
    yes_no = {True: gettext("Yes"), False: gettext("No")}
    fields = (
        ("name", gettext("Group name"), lambda state: state["name"]),
        ("kind", gettext("Group kind"), lambda state: GROUP_KIND_NAMES[state["kind"]]),
        (
            "premises",
            gettext("Premises"),
            lambda state: _recorded_premises(
                state, chosen_as if state is before else after["premises_label"]
            ),
        ),
        ("species", pgettext("one animal", "Species"), lambda state: state["species_name"]),
        ("production_class", gettext("Production class"), lambda state: state["production_class"]),
        ("is_active", GROUP_ACTIVE, lambda state: yes_no[state["is_active"]]),
    )
    return [
        (label, shown(before) or "—", shown(after) or "—")
        for field, label, shown in fields
        if before[field] != after[field]
    ]


def group_history(group):
    """The entries of `group`'s History panel, oldest first, in the person's language: names,
    codes, numbers, species, production classes and reasons stay as recorded."""
    events = (
        AuditEvent.objects.filter(object_type=group._meta.label_lower, object_id=str(group.pk))
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    entries, chosen_as = [], None
    for event in events:
        before, after = event.before, event.after
        updated = event.action == "animal_group.updated"
        detail = None
        if after.get("confirmed_duplicate_of"):
            detail = format_html(
                gettext(
                    "Confirmed as a different group from {groups}, which had the same name at the "
                    "same premises."
                ),
                groups=format_html_join(
                    gettext(", "),
                    "{}",
                    ((in_order(number),) for number in after["confirmed_duplicate_of"]),
                ),
            )
        entries.append(
            {
                "title": gettext("Group changed") if updated else gettext("Group created"),
                "action": event.action,
                "at": event.occurred_at,
                "actor": event.actor,
                "reason": event.reason,
                "changes": _group_changes(before, after, chosen_as) if updated else [],
                "detail": detail,
                "interval_basis": updated and changes_basis(before, after, INTERVAL_BASIS_FIELDS),
            }
        )
        if not updated or before["premises"] != after["premises"]:
            chosen_as = after["premises_label"]
    return entries


def same_named(holders):
    """What the group form says when other active groups have the name at the premises: `found`,
    the sentence that names `holders` with a link to each, and `advice`, what to do."""
    if not holders:
        return None
    links = (
        in_order(
            format_html(
                '<a href="{}">{} {}</a>',
                reverse("animal:group-detail", args=[holder.pk]),
                holder.number,
                holder.name,
            )
        )
        for holder in holders
    )
    return {
        "found": format_html(
            ngettext(
                "This organization already has an active group with this name at this premises: "
                "{groups}.",
                "This organization already has active groups with this name at this premises: "
                "{groups}.",
                len(holders),
            ),
            groups=format_html_join(gettext(", "), "{}", ((link,) for link in links)),
        ),
        "advice": ngettext(
            "Use that group on submissions. If this is a different group, tick the box at the end "
            "of the form and save again.",
            "Use one of those groups on submissions. If this is a different group, tick the box "
            "at the end of the form and save again.",
            len(holders),
        ),
    }


def worded_species(rows):
    """The species `rows`, each with group_name, the name a translated table shows."""
    for row in rows:
        row.group_name = TAXONOMIC_GROUP_NAMES[row.group]
    return rows


def linked_tests(tests):
    """The names of `tests` of the catalog in one line, each a link to its page."""
    links = ((_link("catalog:test-detail", test.pk, shown=in_order(test.name)),) for test in tests)
    return format_html_join(gettext(", "), "{}", links)


def _species_title(event):
    """What an `event` of a species or one of its breeds did."""
    if event.action == "species.created":
        return gettext("Species created")
    if event.action == "species.updated":
        return gettext("Species changed")
    added = event.action == "breed.created"
    title = gettext("Breed added: {breed}") if added else gettext("Breed changed: {breed}")
    return format_html(title, breed=in_order(event.after["name"]))


def _species_value(field, value):
    if isinstance(value, bool):
        return gettext("Yes") if value else gettext("No")
    return TAXONOMIC_GROUP_NAMES.get(value, value) if field == "group" else value


def _species_changes(event):
    """What a change moved a species or a breed from and to, field by field."""
    of_breed = event.action == "breed.updated"
    fields = {
        "common_name": gettext("Common name"),
        "scientific_name": gettext("Scientific name"),
        "group": gettext("Taxonomic group"),
        "neutered_sex_values": gettext("Uses castrated and spayed"),
        "is_active": BREED_ACTIVE if of_breed else SPECIES_ACTIVE,
        "name": gettext("Breed name"),
        "code": pgettext("animal species", "Code"),
    }
    before, after = event.before, event.after
    return [
        (label, _species_value(field, before.get(field)), _species_value(field, after.get(field)))
        for field, label in fields.items()
        if field in after and before.get(field) != after.get(field)
    ]


def species_history(species=None, breeds=()):
    """The entries of a History panel, oldest first, in the person's language: the changes of
    `species`, when given, and of `breeds`, which have no page of their own. Names, codes and
    reasons stay as recorded."""
    recorded = Q(object_type="animals.breed", object_id__in=[str(breed.pk) for breed in breeds])
    if species is not None:
        recorded |= Q(object_type="animals.species", object_id=str(species.pk))
    events = (
        AuditEvent.objects.filter(recorded).select_related("actor").order_by("occurred_at", "pk")
    )
    return [
        {
            "title": _species_title(event),
            "action": event.action,
            "at": event.occurred_at,
            "actor": event.actor,
            "reason": event.reason,
            "changes": _species_changes(event) if event.action.endswith(".updated") else [],
        }
        for event in events
    ]
