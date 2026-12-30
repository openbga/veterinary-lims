"""Client organizations the laboratory serves, and the people the laboratory deals with there.

A client portal account is an accounts.User whose `client` points here (clients.portal scopes
everything such an account reads). Staff management pages are in clients.views; changes go
through clients.services so each one is audited.
"""

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import F
from django.db.models.functions import Upper
from django.utils.translation import gettext_noop

from core.vocabulary import US_STATES

# Refusals a person can meet are worded in their language where a form shows them
# (clients.forms.WordedRefusals); the database and other pages keep the English.
REACHABLE = gettext_noop("Give an email address or a phone number.")


class OrganizationType(models.TextChoices):
    """What kind of client an organization is. General categories of a veterinary diagnostic
    laboratory's clients; the animals and species they send for are feature work."""

    COMPANION_PRACTICE = "companion_practice", "Companion-animal practice"
    MIXED_PRACTICE = "mixed_practice", "Mixed or large-animal practice"
    EQUINE_PRACTICE = "equine_practice", "Equine practice"
    SPECIALTY_HOSPITAL = "specialty_hospital", "Specialty or referral hospital"
    PRODUCER = "producer", "Producer, farm or ranch"
    ANIMAL_OWNER = "animal_owner", "Animal owner"
    AGENCY = "agency", "Government agency"
    SHELTER = "shelter", "Shelter or rescue"
    ZOO_WILDLIFE = "zoo_wildlife", "Zoo, aquarium or wildlife organization"
    RESEARCH = "research", "Research institution"
    REFERRING_LAB = "referring_lab", "Referring laboratory"
    INTERNAL = "internal", "Internal department"
    OTHER = "other", "Other"


class Responsibility(models.TextChoices):
    """What a contact deals with. They route work; they are not a record of legal authority to
    receive results, which stays in the laboratory's procedures and source systems."""

    ORDERING = "ordering", "Ordering and submissions"
    RESULTS = "results", "Results and reports"
    BILLING = "billing", "Billing"
    LOGISTICS = "logistics", "Supplies and shipping"
    QUALITY = "quality", "Quality"
    TECHNICAL = "technical", "Technical"
    GENERAL = "general", "General"


class Client(models.Model):
    name = models.CharField(max_length=160)
    organization_type = models.CharField(
        max_length=20, blank=True, choices=OrganizationType.choices
    )
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="children",
        verbose_name="parent organization",
        help_text="A practice group, owner, cooperative or agency this organization belongs to.",
    )
    account_owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="owned_clients",
        help_text="The laboratory staff member who looks after the relationship.",
    )
    account_number = models.CharField(
        "Account code",
        max_length=40,
        blank=True,
        help_text="The laboratory's short code for this client. Unique when given.",
    )
    email = models.EmailField(
        "General email", blank=True, help_text="The organization's shared address, if any."
    )
    phone = models.CharField("Main phone", max_length=40, blank=True)
    address_line1 = models.CharField("Street address", max_length=160, blank=True)
    address_line2 = models.CharField("Suite, building or PO box", max_length=160, blank=True)
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=2, blank=True, choices=US_STATES)
    postal_code = models.CharField("ZIP code", max_length=12, blank=True)
    notes = models.TextField(blank=True, help_text="Internal notes. Not shown to the client.")
    is_active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = "client organization"
        constraints = [
            models.UniqueConstraint(
                fields=["account_number"],
                condition=~models.Q(account_number=""),
                name="client_account_number",
                violation_error_message=gettext_noop(
                    "Another client organization already uses this account code."
                ),
            ),
            models.CheckConstraint(
                condition=~models.Q(parent=models.F("pk")),
                name="client_not_own_parent",
                violation_error_message="An organization cannot be its own parent.",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def address_lines(self):
        """Mailing address as display lines; empty when no part is recorded."""
        locality = " ".join(
            part
            for part in (
                f"{self.city}," if self.city and self.state else self.city,
                self.state,
                self.postal_code,
            )
            if part
        )
        return [line for line in (self.address_line1, self.address_line2, locality) if line]


class ClientContact(models.Model):
    """A person at a client organization the laboratory deals with. A contact is a record the
    laboratory keeps; it is not a sign-in account (portal accounts are accounts.User)."""

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="contacts")
    name = models.CharField(max_length=160)
    role = models.CharField(
        max_length=80, blank=True, help_text="What the laboratory contacts this person about."
    )
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    responsibilities = ArrayField(
        models.CharField(max_length=20, choices=Responsibility.choices),
        default=list,
        blank=True,
        help_text="What this person deals with. Used to route work; not a record of authority "
        "to receive results.",
    )
    sites = models.ManyToManyField(
        "ClientSite",
        blank=True,
        related_name="contacts",
        verbose_name="sites served",
        help_text="No sites means the whole organization.",
    )
    is_active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-is_active", "name", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(email="") | ~models.Q(phone=""),
                name="client_contact_reachable",
                violation_error_message=REACHABLE,
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.client})"

    def get_responsibilities_display(self):
        labels = dict(Responsibility.choices)
        return [labels.get(code, code) for code in self.responsibilities]


class ClientSite(models.Model):
    """A place a client organization works from or the laboratory serves: a clinic or hospital, a
    farm or premises, an office, a field or collection site. Portal access can be narrowed to
    sites. Deactivated, never deleted."""

    class Kind(models.TextChoices):
        CLINIC = "clinic", "Clinic or hospital"
        PREMISES = "premises", "Farm, ranch or premises"
        OFFICE = "office", "Office"
        FACILITY = "facility", "Facility or department"
        COLLECTION_SITE = "collection_site", "Field or collection site"
        OTHER = "other", "Other"

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="sites")
    code = models.CharField(
        "Site code",
        max_length=40,
        blank=True,
        help_text="The laboratory's short code for this site. Unique within the organization "
        "when given.",
    )
    name = models.CharField(max_length=160)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.OFFICE)
    address_line1 = models.CharField("Street address", max_length=160, blank=True)
    address_line2 = models.CharField("Suite, building or PO box", max_length=160, blank=True)
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=2, blank=True, choices=US_STATES)
    postal_code = models.CharField("ZIP code", max_length=12, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    instructions = models.TextField(
        blank=True, help_text="Internal instructions. Not shown to the client."
    )
    # Of a site of kind premises only (clients.premises checks the text; the database its shape).
    premises_number = models.CharField(
        "Premises identification number (PIN)",
        max_length=7,
        blank=True,
        default="",
        db_default="",  # a process of the previous release inserts a site without it
        help_text="Seven letters and digits, the last a check character, as a State, Tribal or "
        "Federal animal health authority assigned it. Unique among this organization's active "
        "sites.",
    )
    location_identifier = models.CharField(
        "Location identifier (LID)",
        max_length=8,
        blank=True,
        default="",
        db_default="",
        help_text="Six or eight letters and digits starting with the State or Tribal code, where "
        "the State issues its own location numbers. Unique among this organization's active "
        "sites.",
    )
    # The premises numbers are the demonstration's invented ones: only the demonstration seed sets
    # it. A number a person writes since is marked as replaced (clients.services.update_site): the
    # mark stays while any number the seed wrote is still stored, and every page shows it.
    premises_demo = models.BooleanField(
        "Demonstration premises numbers", default=False, db_default=False, editable=False
    )
    premises_number_replaced = models.BooleanField(
        "Premises identification number replaced since the demonstration",
        default=False,
        db_default=False,
        editable=False,
    )
    location_identifier_replaced = models.BooleanField(
        "Location identifier replaced since the demonstration",
        default=False,
        db_default=False,
        editable=False,
    )
    is_active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["client", "-is_active", "name", "pk"]
        verbose_name = "client site"
        constraints = [
            models.UniqueConstraint(
                F("client"),
                Upper("code"),
                condition=~models.Q(code=""),
                name="client_site_code",
                violation_error_message=gettext_noop(
                    "Another site of this organization already uses this code."
                ),
            ),
            models.CheckConstraint(
                condition=models.Q(premises_number="")
                | models.Q(premises_number__regex=r"^[0-9A-Z]{7}$"),
                name="client_site_pin_shape",
                violation_error_message="A premises identification number is seven capital "
                "letters and digits.",
            ),
            models.CheckConstraint(
                condition=models.Q(location_identifier="")
                | models.Q(location_identifier__regex=r"^[A-Z]{2}([0-9A-Z]{4}|[0-9A-Z]{6})$"),
                name="client_site_lid_shape",
                violation_error_message="A location identifier is six or eight capital letters "
                "and digits starting with two letters.",
            ),
            models.CheckConstraint(
                condition=models.Q(kind="premises")
                | models.Q(premises_number="", location_identifier=""),
                name="client_site_numbers_on_premises",
                violation_error_message=gettext_noop(
                    "Premises numbers belong to a site of kind Farm, ranch or premises."
                ),
            ),
            models.CheckConstraint(
                condition=models.Q(premises_demo=False)
                | ~models.Q(premises_number="")
                | ~models.Q(location_identifier=""),
                name="client_site_demo_marks_numbers",
                violation_error_message="Only premises numbers are marked as demonstration values.",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(premises_number_replaced=False)
                    | (models.Q(premises_demo=True) & ~models.Q(premises_number=""))
                )
                & (
                    models.Q(location_identifier_replaced=False)
                    | (models.Q(premises_demo=True) & ~models.Q(location_identifier=""))
                )
                & (
                    models.Q(premises_demo=False)
                    | (~models.Q(premises_number="") & models.Q(premises_number_replaced=False))
                    | (
                        ~models.Q(location_identifier="")
                        & models.Q(location_identifier_replaced=False)
                    )
                ),
                name="client_site_demo_values",
                violation_error_message="A site is marked as holding demonstration values only "
                "while one of the numbers the demonstration wrote is still stored.",
            ),
            models.UniqueConstraint(
                fields=["client", "premises_number"],
                condition=~models.Q(premises_number="") & models.Q(is_active=True),
                name="client_site_pin",
                violation_error_message=gettext_noop(
                    "Another active site of this organization already has this premises "
                    "identification number."
                ),
            ),
            models.UniqueConstraint(
                fields=["client", "location_identifier"],
                condition=~models.Q(location_identifier="") & models.Q(is_active=True),
                name="client_site_lid",
                violation_error_message=gettext_noop(
                    "Another active site of this organization already has this location identifier."
                ),
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.client})"

    @property
    def is_premises(self):
        return self.kind == self.Kind.PREMISES

    @property
    def premises_numbered(self):
        """The site's name and its premises numbers."""
        numbers = [
            f"PIN {self.premises_number}" if self.premises_number else "",
            f"LID {self.location_identifier}" if self.location_identifier else "",
        ]
        return " · ".join(part for part in (self.name, *numbers) if part)

    @property
    def premises_label(self):
        """How a choice of collection premises reads: the site's name and its numbers, marked
        when they are the demonstration's."""
        label = self.premises_numbered
        if self.premises_demo:
            label = f"{label} (demonstration values)"
        return label if self.is_active else f"{label}, inactive"

    @property
    def premises_number_demo(self):
        """Whether the premises identification number is the demonstration's invented one."""
        return bool(
            self.premises_demo and self.premises_number and not self.premises_number_replaced
        )

    @property
    def location_identifier_demo(self):
        """Whether the location identifier is the demonstration's invented one."""
        return bool(
            self.premises_demo
            and self.location_identifier
            and not self.location_identifier_replaced
        )

    @property
    def demo_numbers(self):
        """Which of the site's numbers are the demonstration's invented ones, in words ("" when
        none is)."""
        names = [
            "premises identification number" if self.premises_number_demo else "",
            "location identifier" if self.location_identifier_demo else "",
        ]
        return " and ".join(name for name in names if name)


class PortalAccess(models.Model):
    """What one client portal account may see of its organization's records: the whole
    organization or listed sites (plus, always, what it sent itself). Exactly one per portal
    account; an account without one sees only what it sent itself. Same-organization
    rules for the contact and the sites are checked in clients.services.set_portal_access."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="portal_access"
    )
    # The organization this access was granted for. The access applies only while it is still the
    # account's organization (applies_to): an account moved to another organization by any path,
    # even one that bypasses clients.services, keeps no grant from the old one.
    client = models.ForeignKey(
        Client,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="portal_accesses",
        verbose_name="granted for",
    )
    contact = models.ForeignKey(
        ClientContact,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="portal_accesses",
        verbose_name="linked contact",
    )
    whole_organization = models.BooleanField(default=False)
    sites = models.ManyToManyField(ClientSite, blank=True, related_name="portal_accesses")
    # When the access ends (accounts.grant_ends): from this moment on, by the database's clock, it
    # grants nothing (clients.portal.current_access) and the account sees only what it sent
    # itself. None: until changed. Set with the scope (clients.services.set_portal_access).
    ends_at = models.DateTimeField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        verbose_name = "portal access"
        verbose_name_plural = "portal access"

    def __str__(self):
        return f"Portal access of {self.user}"

    def applies_to(self, user):
        """Whether this access is the account's current grant: same account, same organization."""
        return (
            self.user_id == user.pk
            and user.client_id is not None
            and self.client_id == user.client_id
        )
