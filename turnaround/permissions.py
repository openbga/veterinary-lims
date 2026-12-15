from accounts.roles import has_role, require_role, require_staff

MANAGE_ROLES = ("supervisor",)


def can_manage(user):
    return has_role(user, *MANAGE_ROLES)


def require_manager(user):
    require_role(user, *MANAGE_ROLES)


def require_reader(user):
    require_staff(user)
