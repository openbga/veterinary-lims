"""An organization's type and status, a site's kind, a contact's responsibilities and what an
organization's history says happened, as a translated page names them, in the person's language
(core.language): the staff Client organizations list with its filters, an organization's own page
and form, and the portal home. Pages that are still in English show the model's own labels, and so
does the audit trail. In English the two are the same words."""

from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from core.templatetags.interface_language import frame_code
from core.templatetags.ui import action_label

from .models import ClientSite, OrganizationType, Responsibility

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
SITE_KINDS = {
    ClientSite.Kind.CLINIC: pgettext_lazy("site kind", "Clinic or hospital"),
    ClientSite.Kind.PREMISES: pgettext_lazy("site kind", "Farm, ranch or premises"),
    ClientSite.Kind.OFFICE: pgettext_lazy("site kind", "Office"),
    ClientSite.Kind.FACILITY: pgettext_lazy("site kind", "Facility or department"),
    ClientSite.Kind.COLLECTION_SITE: pgettext_lazy("site kind", "Field or collection site"),
    ClientSite.Kind.OTHER: pgettext_lazy("site kind", "Other"),
}
RESPONSIBILITY_NAMES = {
    Responsibility.ORDERING: pgettext_lazy("contact responsibility", "Ordering and submissions"),
    Responsibility.RESULTS: pgettext_lazy("contact responsibility", "Results and reports"),
    Responsibility.BILLING: pgettext_lazy("contact responsibility", "Billing"),
    Responsibility.LOGISTICS: pgettext_lazy("contact responsibility", "Supplies and shipping"),
    Responsibility.QUALITY: pgettext_lazy("contact responsibility", "Quality"),
    Responsibility.TECHNICAL: pgettext_lazy("contact responsibility", "Technical"),
    Responsibility.GENERAL: pgettext_lazy("contact responsibility", "General"),
}
# What clients.services records of the organization itself.
ACTION_NAMES = {
    "client.created": _("Client created"),
    "client.updated": _("Client updated"),
}


def worded(rows):
    """The organizations `rows`, each with type_name, the name a translated list shows ("" when no
    type is recorded)."""
    for row in rows:
        row.type_name = TYPE_NAMES.get(row.organization_type, "")
    return rows


def worded_sites(rows):
    """The sites `rows`, each with kind_name, the name a translated table shows."""
    for row in rows:
        row.kind_name = SITE_KINDS[row.kind]
    return rows


def worded_contacts(rows):
    """The contacts `rows`, each with responsibility_names, those a translated table lists."""
    for row in rows:
        row.responsibility_names = [
            str(RESPONSIBILITY_NAMES.get(code, code)) for code in row.responsibilities
        ]
    return rows


def worded_history(events):
    """The organization's own change `events`, each with title, what happened. An action without a
    name here keeps its English one and says so."""
    for event in events:
        title = ACTION_NAMES.get(event.action)
        if title is None:
            title = action_label(event.action)
            if frame_code():
                title = format_html('<span lang="en">{}</span>', title)
        event.title = title
    return events
