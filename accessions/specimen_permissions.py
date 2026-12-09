"""Who records specimens and their receipt decision, who corrects them, and who keeps the
laboratory's rejection reasons. Views and accessions.specimens both check these. Every staff role
reads specimens and the reasons; a client portal account reads none here.

The admin role does this work too (accounts.roles: admin implies the operational roles)."""

from accounts.roles import has_role, require_role

from .permissions import RECEIVE_ROLES

# Staff who record a specimen on an open accession and decide it on receipt.
RECORD_ROLES = ("client_services", "technologist", "supervisor")

# Staff who correct a specimen after it was recorded: those who correct the accession.
CORRECT_ROLES = RECEIVE_ROLES

# Who keeps the laboratory's list of rejection reasons.
REASON_ROLES = ("supervisor",)


def can_record_specimens(user):
    return has_role(user, *RECORD_ROLES)


def require_specimen_recorder(user):
    require_role(user, *RECORD_ROLES)


def can_correct_specimens(user):
    return has_role(user, *CORRECT_ROLES)


def require_specimen_corrector(user):
    require_role(user, *CORRECT_ROLES)


def can_keep_reasons(user):
    return has_role(user, *REASON_ROLES)


def require_reason_keeper(user):
    require_role(user, *REASON_ROLES)
