"""An organization's type and status as a translated page names them, in the person's language
(core.language): the staff Client organizations list and its filters. Pages that are still in
English show the model's own labels, and so do history and the audit trail. In English the two are
the same words."""

from django.utils.translation import pgettext_lazy

from .models import OrganizationType

TYPE_NAMES = {
    OrganizationType.COMPANION_PRACTICE: pgettext_lazy(
        "organization type", "Companion-animal practice"
    ),
    OrganizationType.MIXED_PRACTICE: pgettext_lazy(
        "organization type", "Mixed or large-animal practice"
    ),
    OrganizationType.EQUINE_PRACTICE: pgettext_lazy("organization type", "Equine practice"),
    OrganizationType.SPECIALTY_HOSPITAL: pgettext_lazy(
        "organization type", "Specialty or referral hospital"
    ),
    OrganizationType.PRODUCER: pgettext_lazy("organization type", "Producer, farm or ranch"),
    OrganizationType.ANIMAL_OWNER: pgettext_lazy("organization type", "Animal owner"),
    OrganizationType.AGENCY: pgettext_lazy("organization type", "Government agency"),
    OrganizationType.SHELTER: pgettext_lazy("organization type", "Shelter or rescue"),
    OrganizationType.ZOO_WILDLIFE: pgettext_lazy(
        "organization type", "Zoo, aquarium or wildlife organization"
    ),
    OrganizationType.RESEARCH: pgettext_lazy("organization type", "Research institution"),
    OrganizationType.REFERRING_LAB: pgettext_lazy("organization type", "Referring laboratory"),
    OrganizationType.INTERNAL: pgettext_lazy("organization type", "Internal department"),
    OrganizationType.OTHER: pgettext_lazy("organization type", "Other"),
}
ACTIVE = pgettext_lazy("organization status", "Active")
INACTIVE = pgettext_lazy("organization status", "Inactive")


def worded(rows):
    """The organizations `rows`, each with type_name, the name a translated list shows ("" when no
    type is recorded)."""
    for row in rows:
        row.type_name = TYPE_NAMES.get(row.organization_type, "")
    return rows
