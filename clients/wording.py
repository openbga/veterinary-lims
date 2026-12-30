"""An organization's type and status, a site's kind, a contact's role and responsibilities and what
the history of an organization, a site, a contact or a portal account's access says happened, as a
translated page names them, in the person's language (core.language): the staff Client
organizations list with its filters, an organization's own page, its timeline, its form and those
of its sites, contacts and portal access, and the portal home. Pages that are still in English show
the model's own labels, and so does the audit trail. In English the two are the same words."""

from django.utils.html import format_html
from django.utils.translation import gettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from core.templatetags.interface_language import frame_code, in_order
from core.templatetags.ui import action_label

from .models import ClientSite, OrganizationType, Responsibility
from .services import ORGANIZATION_CHANGED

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
SITE_ACTIVE = pgettext_lazy("client site status", "Active")
SITE_INACTIVE = pgettext_lazy("client site status", "Inactive")
CONTACT_ACTIVE = pgettext_lazy("contact status", "Active")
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
# Suggestions only: the role is free text, stored as the English text of the one chosen or as typed,
# and "Other" takes any wording the laboratory uses.
ROLE_NAMES = {
    "Primary contact": pgettext_lazy("contact role", "Primary contact"),
    "Billing": pgettext_lazy("contact role", "Billing"),
    "Results and reports": pgettext_lazy("contact role", "Results and reports"),
    "Ordering and requisitions": pgettext_lazy("contact role", "Ordering and requisitions"),
    "Technical or quality": pgettext_lazy("contact role", "Technical or quality"),
}
# The premises numbers a site's history names.
NUMBER_NAMES = {
    "premises_number": _("Premises identification number (PIN)"),
    "location_identifier": _("Location identifier (LID)"),
}
# The notice on a site's form, by which of the numbers it shows are the demonstration's.
DEMO_NOTICES = {
    ("premises_number",): _(
        "The premises identification number of this site is invented for the demonstration, not "
        "the number of any real place. Changing a number clears its mark."
    ),
    ("location_identifier",): _(
        "The location identifier of this site is invented for the demonstration, not the number "
        "of any real place. Changing a number clears its mark."
    ),
    ("premises_number", "location_identifier"): _(
        "The premises identification number and location identifier of this site are invented for "
        "the demonstration, not the numbers of any real place. Changing a number clears its mark."
    ),
}
# The kinds of change an organization's timeline is filtered by (clients.timeline.OBJECT_KINDS).
TIMELINE_KINDS = {
    "organization": _("Organization"),
    "sites": _("Sites"),
    "contacts": _("Contacts"),
    "portal": pgettext_lazy("kind of change", "Portal access"),
}
# What clients.services records of the organization itself, its sites, its contacts and what its
# portal accounts see.
ACTION_NAMES = {
    "client.created": _("Client created"),
    "client.updated": _("Client updated"),
    "site.created": _("Site created"),
    "site.updated": _("Site updated"),
    "client_contact.added": _("Client contact added"),
    "client_contact.updated": _("Client contact updated"),
    "portal_access.set": _("Portal access set"),
    "portal_access.reset": _("Portal access reset"),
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
    """The contacts `rows`, each with role_name, the role a translated table shows (one the
    laboratory typed stays as typed, set apart so that it keeps its order right to left), and
    responsibility_names, those it lists."""
    for row in rows:
        row.role_name = ROLE_NAMES.get(row.role) or (row.role and in_order(row.role))
        row.responsibility_names = [
            str(RESPONSIBILITY_NAMES.get(code, code)) for code in row.responsibilities
        ]
    return rows


def worded_history(events):
    """The change `events` of an organization, a site, a contact or a portal account's access, each
    with title, what happened, and said_reason, the reason as typed or, where a reset of access
    recorded it by itself, in the person's language.
    An action without a name here keeps its English one and says so."""
    for event in events:
        title = ACTION_NAMES.get(event.action)
        if title is None:
            title = action_label(event.action)
            if frame_code():
                title = format_html('<span lang="en">{}</span>', title)
        event.title = title
        recorded = event.action == "portal_access.reset" and event.reason == ORGANIZATION_CHANGED
        event.said_reason = gettext(ORGANIZATION_CHANGED) if recorded else event.reason
    return events
