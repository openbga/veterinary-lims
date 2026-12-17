"""Who reads and who releases reports. Views and the services both check these.

Every staff role reads an accession's released versions and downloads their PDFs. Releasing a
version is not a role's: a person with any staff role who holds the capability Can review and
release results (results.permissions.REVIEW_CAPABILITY, granted to the account or one of its
groups, never implied by a role, the admin role included) releases it, as the roadmap names the
capability for both steps. A client portal account reads nothing here (Reports in the client
portal is a later item).
"""

from accounts.roles import require_role, require_staff
from results.permissions import REVIEW_CAPABILITY, can_review, require_reviewer

RELEASE_CAPABILITY = REVIEW_CAPABILITY


def require_supervisor(user):
    require_role(user, "supervisor")


def require_reader(user):
    require_staff(user)


def can_release(user, roles=None, capabilities=None):
    """Whether `user` may release reports (a staff role and the capability); `roles` and
    `capabilities`, when given, are a reading already taken (accounts.roles.
    roles_and_capabilities)."""
    return can_review(user, roles=roles, capabilities=capabilities)


def require_releaser(user):
    require_reviewer(user)
