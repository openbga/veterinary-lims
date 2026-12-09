"""Demonstration seed for client organizations, sites, contacts and portal accounts
(core.seeding). Synthetic data only: names use "Example" or "Synthetic", emails end in
.example.invalid, phone numbers are 555-01xx. Everything is written through the audited services.

The organizations cover the kinds of client a veterinary diagnostic laboratory serves: a
companion-animal hospital, a mixed-animal clinic that belongs to a practice group, a dairy producer,
a state animal health agency, an animal owner and an inactive former client. demo_client sees its
whole organization; demo_client_farm is narrowed to one premises, with a last day
(PORTAL_LAST_DAYS).
"""

from datetime import timedelta

from accounts.acting import hold_actor
from accounts.grant_ends import later_today
from accounts.models import User

from .models import Client, ClientContact, ClientSite
from .premises import demonstration_number
from .services import (
    add_contact,
    create_client,
    create_site,
    hold_directory,
    set_portal_access,
    update_client,
)

# Premises numbers of the demonstration's premises sites, by (account code, site code): invented,
# starting ZZ, which is no State or Tribal code, so no real place's number is shown. Each PIN's
# last character is its check character (clients.premises), and each site is saved marked as
# holding demonstration values (ClientSite.premises_demo), which every page shows.
DEMO_PREMISES = {
    ("EXDAIRY", "NORTH"): {
        "premises_number": demonstration_number("ZZ0001"),
        "location_identifier": "ZZ1001",
    },
    ("EXDAIRY", "SOUTH"): {"premises_number": demonstration_number("ZZ0002")},
}

# The staff account the seed acts as: a role that manages client organizations.
SEED_ACTOR = "demo_client_services"

# (organization fields, parent account code or None,
#  sites: ((code, name, kind, phone), ...),
#  contacts: ((name, role, email, phone, responsibilities, site codes), ...))
DEMO_CLIENTS = (
    (
        {
            "name": "Example Companion Animal Hospital",
            "account_number": "EXCAH",
            "organization_type": "companion_practice",
            "email": "frontdesk@cah.example.invalid",
            "phone": "555-0100",
            "address_line1": "100 Example Street",
            "city": "Exampleville",
            "state": "NY",
            "postal_code": "00000",
            "notes": "Synthetic small-animal hospital for demonstration.",
        },
        None,
        (
            ("MAIN", "Main hospital", "clinic", "555-0102"),
            ("EAST", "Eastside clinic", "clinic", "555-0103"),
        ),
        (
            (
                "Synthetic Practice Manager",
                "Practice manager",
                "manager@cah.example.invalid",
                "",
                ["ordering", "results"],
                (),
            ),
            (
                "Synthetic Billing Clerk",
                "Billing",
                "billing@cah.example.invalid",
                "555-0101",
                ["billing"],
                ("MAIN",),
            ),
        ),
    ),
    (
        {
            "name": "Example Valley Veterinary Group",
            "account_number": "EXVVG",
            "organization_type": "mixed_practice",
            "email": "office@valleyvets.example.invalid",
            "phone": "555-0110",
            "city": "Sampletown",
            "state": "PA",
            "notes": "Synthetic practice group for demonstration; parent of Example Mixed Animal "
            "Clinic.",
        },
        None,
        (),
        (),
    ),
    (
        {
            "name": "Example Mixed Animal Clinic",
            "account_number": "EXMAC",
            "organization_type": "mixed_practice",
            "phone": "555-0111",
            "address_line1": "5 Example Road",
            "city": "Sampletown",
            "state": "PA",
            "postal_code": "00000",
            "notes": "Synthetic mixed-animal clinic with an ambulatory service.",
        },
        "EXVVG",
        (
            ("CLINIC", "Clinic", "clinic", "555-0112"),
            ("AMB", "Ambulatory service", "other", "555-0113"),
        ),
        (
            (
                "Synthetic Large Animal Veterinarian",
                "Veterinarian",
                "vet@mixedclinic.example.invalid",
                "555-0114",
                ["ordering", "results"],
                (),
            ),
            (
                "Synthetic Technician Lead",
                "Technician lead",
                "techs@mixedclinic.example.invalid",
                "555-0115",
                ["logistics"],
                ("CLINIC",),
            ),
        ),
    ),
    (
        {
            "name": "Example Dairy Farm",
            "account_number": "EXDAIRY",
            "organization_type": "producer",
            "email": "office@dairy.example.invalid",
            "phone": "555-0120",
            "city": "Exampleville",
            "state": "WI",
            "notes": "Synthetic dairy producer for demonstration.",
        },
        None,
        (
            ("NORTH", "North barn", "premises", "555-0121"),
            ("SOUTH", "South heifer facility", "premises", "555-0122"),
        ),
        (
            (
                "Synthetic Herd Manager",
                "Herd manager",
                "herd@dairy.example.invalid",
                "555-0123",
                ["ordering", "results"],
                ("NORTH",),
            ),
            (
                "Synthetic Farm Office",
                "Farm office",
                "office@dairy.example.invalid",
                "",
                ["billing", "general"],
                (),
            ),
        ),
    ),
    (
        {
            "name": "Example State Animal Health Agency",
            "account_number": "EXAGENCY",
            "organization_type": "agency",
            "email": "animalhealth@agency.example.invalid",
            "phone": "555-0130",
            "city": "Exampleville",
            "state": "NY",
            "notes": "Synthetic government agency that submits surveillance samples.",
        },
        None,
        (("FIELD", "Field office", "office", "555-0131"),),
        (
            (
                "Synthetic Field Veterinarian",
                "Field veterinarian",
                "field@agency.example.invalid",
                "555-0132",
                ["results", "quality"],
                (),
            ),
        ),
    ),
    (
        {
            "name": "Example Animal Owner",
            "account_number": "EXOWNER",
            "organization_type": "animal_owner",
            "phone": "555-0140",
            "city": "Sampletown",
            "state": "PA",
            "notes": "Synthetic private owner who submits directly; only the contact details the "
            "work needs.",
        },
        None,
        (),
        (
            (
                "Synthetic Animal Owner",
                "Owner",
                "owner@owner.example.invalid",
                "555-0141",
                ["results", "billing"],
                (),
            ),
        ),
    ),
    (
        {"name": "Example Former Client", "account_number": "EXOLD", "city": "Exampleville"},
        None,
        (),
        (),
    ),
)
INACTIVE = "EXOLD"
# Portal accounts: (username, last name, email, account code, linked contact email, site codes or
# None for the whole organization). Each is "Demo" and its client's name, so staff can tell which
# one acted.
DEMO_PORTAL_ACCOUNTS = (
    (
        "demo_client",
        "Companion Animal Hospital",
        "client@cah.example.invalid",
        "EXCAH",
        "manager@cah.example.invalid",
        None,
    ),
    (
        "demo_client_farm",
        "Dairy Farm",
        "client@dairy.example.invalid",
        "EXDAIRY",
        "herd@dairy.example.invalid",
        ("NORTH",),
    ),
)


# Portal accounts whose access has a last day, so many days after the seed's day
# (core.seeding.SeedContext.day): the demonstration, reset each day, shows an end to come.
PORTAL_LAST_DAYS = {"demo_client_farm": 90}


def seed_setup(ctx):
    """Nothing to configure."""


def portal_account_fields(username, last_name, email):
    """A demonstration portal account's name and address, as the seed creates it (and as
    seed_demo checks the published password against it before writing anything)."""
    # Each portal account is named after its client.
    return {"username": username, "email": email, "first_name": "Demo", "last_name": last_name}


def seed_records(ctx):
    actor = User.objects.get(username=SEED_ACTOR)
    ctx.created["clients"] = _seed_clients(actor)
    for username, last_name, email, account, contact_email, site_codes in DEMO_PORTAL_ACCOUNTS:
        client = Client.objects.filter(account_number=account).first()
        if client is None:
            # The database held other organizations before the seed, so it created none of its
            # own (_seed_clients): there is no demonstration organization to open a portal for.
            continue
        fields = portal_account_fields(username, last_name, email)
        portal_user, new = User.objects.get_or_create(
            username=fields.pop("username"), defaults={**fields, "client": client}
        )
        if new:
            portal_user.set_password(ctx.password)
            portal_user.save()
        if not hasattr(portal_user, "portal_access"):
            days = PORTAL_LAST_DAYS.get(username)
            set_portal_access(
                actor=actor,
                user_id=portal_user.pk,
                expected_client_id=client.pk,
                contact=ClientContact.objects.get(client=client, email=contact_email),
                whole_organization=site_codes is None,
                sites=list(ClientSite.objects.filter(client=client, code__in=site_codes or ())),
                last_day=(ctx.day or later_today()) + timedelta(days=days) if days else None,
            )


def _seed_clients(actor):
    """Create the synthetic client organizations once, through the audited services. Returns
    those created in this run by account code (none when they already existed)."""
    created = {}
    # The actor, then the directory lock, before deciding: a change creating organizations under
    # way is waited for and its organizations seen (clients.services.hold_directory).
    hold_actor(actor)
    hold_directory()
    if Client.objects.exists():
        return created
    for fields, parent_code, sites, contacts in DEMO_CLIENTS:
        parent = created[parent_code] if parent_code else None  # created above, in this run
        client = create_client(
            actor=actor, reason="Demonstration seed", parent=parent, account_owner=actor, **fields
        )
        created[fields["account_number"]] = client
        by_code = {}
        for code, name, kind, phone in sites:
            numbers = DEMO_PREMISES.get((fields["account_number"], code), {})
            by_code[code] = create_site(
                actor=actor,
                client_id=client.pk,
                code=code,
                name=name,
                kind=kind,
                phone=phone,
                premises_demo=bool(numbers),
                **numbers,
            )
        for name, role, email, phone, responsibilities, site_codes in contacts:
            add_contact(
                actor=actor,
                client_id=client.pk,
                name=name,
                role=role,
                email=email,
                phone=phone,
                responsibilities=responsibilities,
                sites=[by_code[code] for code in site_codes],
            )
        if fields["account_number"] == INACTIVE:
            update_client(
                actor=actor,
                client_id=client.pk,
                expected_revision=client.revision,
                reason="Demonstration seed: no longer a client",
                is_active=False,
            )
    return created
