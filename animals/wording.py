"""An animal's sex and age, a group's kind and an identifier's scheme as a translated page names
them, in the person's language (core.language): the signalment of a subject (accessions.wording),
the portal's request form (submissions.forms), an organization's page (clients.views), a group's
page with its history and the group form, with the notice that a group's name is taken
(animals.group_views), and the forms of an animal and its identifiers, with their notices, their
comparison of animals and what static/js/animal-form.js says (animals.forms,
animals.animal_views). Pages that are still in English show the model's own labels, and so do
their history and the audit trail. In English the two are the same words. Names, species and
breeds are records and stay as entered."""

import re

from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext, ngettext, npgettext, pgettext, pgettext_lazy

from core.history import changes_basis
from core.models import AuditEvent
from core.templatetags.interface_language import frame_code, in_order

from .group_selectors import worded_premises
from .models import GroupKind, IdentifierScheme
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


# A count of each of the categories by which a browser tells a language's plural forms apart
# (Intl.PluralRules).
PLURAL_COUNTS = {"zero": 0, "one": 1, "two": 2, "few": 3, "many": 11, "other": 100}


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
