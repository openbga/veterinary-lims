"""Who keeps the laboratory's species and breeds, and who records animals. Views and services both
check these. Every staff role reads them."""

from accounts.roles import has_role, require_role

# Staff who create, correct and retire species and breeds (the admin role does this work too).
KEEPER_ROLES = ("supervisor",)


def can_keep_species(user):
    return has_role(user, *KEEPER_ROLES)


def require_species_keeper(user):
    require_role(user, *KEEPER_ROLES)


# Staff who record animals and their identifiers, and change or deactivate them (the admin role
# does this work too). Every staff role reads them.
ANIMAL_ROLES = ("client_services", "technologist", "supervisor")


def can_keep_animals(user):
    return has_role(user, *ANIMAL_ROLES)


def require_animal_keeper(user):
    require_role(user, *ANIMAL_ROLES)
