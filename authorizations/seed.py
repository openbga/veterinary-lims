"""Synthetic grants on new demo identities and new sections only. Never upgrade a grant."""

from datetime import timedelta

from accounts.grant_ends import database_today
from catalog.models import Section

from .models import Action, Authorization
from .permissions import current
from .services import grant

# Demo accounts receive explicit scopes. No role, account name or prior use in an existing
# installation is evidence of authorization. The administrator's example ends in three weeks.
EXAMPLES = {
    "demo_admin": (Action.ENTRY, ("CLINPATH", "MOLDX", "HISTO")),
    "demo_technologist": (Action.ENTRY, ("CLINPATH", "SEROLOGY", "MOLDX", "PARASIT", "HISTO")),
    "demo_supervisor": (Action.BOTH, ("CLINPATH", "SEROLOGY", "MOLDX")),
    "demo_pathologist": (Action.BOTH, ("CLINPATH", "SEROLOGY", "MOLDX", "PARASIT", "HISTO")),
}


def seed_setup(ctx):
    """No default authorization or certificate."""


def seed_records(ctx):
    staff = ctx.created.get("staff", {})
    sections = ctx.created.get("catalog", {})
    manager = staff.get("demo_admin")
    if not manager or not sections:
        return
    day = database_today()
    for name, (action, codes) in EXAMPLES.items():
        if name not in staff:
            continue
        for code in codes:
            section = sections.get((Section, code))
            if section is None:
                continue
            ending = name == "demo_admin" and code == "MOLDX"
            grant(
                actor=manager,
                user=staff[name],
                section=section,
                action=action,
                starts_on=day,
                ends_on=day + timedelta(days=21) if ending else None,
                reference=f"Demo register {name} / {code}",
            )


def as_seeded(user):
    """The public announcement refuses any added, missing, expired or future grant."""
    action, codes = EXAMPLES.get(user.username, (None, ()))
    expected = {(action, code) for code in codes}
    held = current().filter(user=user, ends_on__isnull=True)
    return set(
        held.values_list("action", "section__code")
    ) == expected and Authorization.objects.filter(user=user).count() == len(expected)
