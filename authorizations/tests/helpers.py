"""Explicit personal grants for synthetic staff. Setup runs before any action under test."""

from accounts.grant_ends import database_today
from authorizations.services import grant


def authorize(actor, user, section=None, *, test=None, action="entry", ends_on=None):
    return grant(
        actor=actor,
        user=user,
        section=section,
        test=test,
        action=action,
        starts_on=database_today(),
        ends_on=ends_on,
        reference="Synthetic staff register",
    )
