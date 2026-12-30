"""An animal's sex, a group's kind and an identifier's scheme as a translated page names them, in
the person's language (core.language): the signalment of a subject (accessions.wording), the
portal's request form (submissions.forms), an organization's page (clients.views) and the group
form, with the notice that a group's name is taken (animals.group_views). Pages that are still in
English show the model's own labels, and so do history and the audit trail. In English
the two are the same words. Names, species and breeds are records and stay as entered."""

from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext, ngettext, pgettext_lazy

from core.templatetags.interface_language import in_order

from .models import GroupKind, IdentifierScheme
from .vocabulary import Sex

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
