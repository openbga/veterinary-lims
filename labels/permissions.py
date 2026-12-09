"""Who prints specimen labels, who sets the label size, and who scans.

Labels are printed by the staff who record specimens (accessions.specimen_permissions.RECORD_ROLES:
client services, technologist, supervisor, and the admin role, which implies them). The label size
is set by a supervisor (and the admin role). Every staff role may scan a label and open the
specimen, as every staff role reads specimens. A client portal account, an account with no role
and an anonymous visitor get nothing here. Views and labels.services both check these.
"""

from accessions.specimen_permissions import RECORD_ROLES
from accounts.roles import has_role, require_role

PRINT_ROLES = RECORD_ROLES
SIZE_ROLES = ("supervisor",)


def can_print_labels(user):
    return has_role(user, *PRINT_ROLES)


def require_label_printer(user):
    require_role(user, *PRINT_ROLES)


def can_set_label_size(user):
    return has_role(user, *SIZE_ROLES)


def require_label_size_keeper(user):
    require_role(user, *SIZE_ROLES)
