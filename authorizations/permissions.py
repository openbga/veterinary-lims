"""The personal part of result entry and review, separate from roles and capabilities.

A worklist groups orders by the test's current section. Authority follows the section and
official status frozen on the order. Test grants follow the stable test ID. The order's
service checks the role or capability too and holds the acting account through commit.
"""

from django.core.exceptions import PermissionDenied
from django.db.models import BigIntegerField, Exists, OuterRef, Q
from django.db.models.functions import Cast, TruncDate

from accounts.grant_ends import TransactionTime, zone
from accounts.models import User
from accounts.roles import ROLES, direct_grants, require_role

from .models import Action, Authorization

MANAGERS = ("supervisor",)
ENTRY_ROLES = ("technologist", "pathologist", "supervisor")
REVIEW_CAPABILITY = "review_results"
# What a service refuses with, and what a page says before it offers a form that would be refused.
NOT_AUTHORIZED = (
    "This order needs a current personal authorization for the action and, "
    "for an official test, your current certification for that test."
)


def require_manager(user):
    if not isinstance(user, User) or user.pk is None:
        raise PermissionDenied
    require_role(user, *MANAGERS)


def local_day():
    """The one database transaction's date in the laboratory's time zone."""
    return TruncDate(TransactionTime(), tzinfo=zone())


def current():
    day = local_day()
    return Authorization.objects.filter(
        Q(ends_on__isnull=True) | Q(ends_on__gte=day),
        starts_on__lte=day,
        withdrawal__isnull=True,
    )


def with_prerequisites(rows):
    """Account prerequisites for the register and coverage check, in one query.

    A personal authorization never supplies a missing role or review capability. Match
    accounts.roles, including a capability given through a group after a direct grant ends.
    """
    member = User.objects.filter(pk=OuterRef("user_id"), is_active=True, client_id=None)
    direct = direct_grants(
        user_id=OuterRef("user_id"),
        permission__content_type__app_label="accounts",
        permission__codename=REVIEW_CAPABILITY,
    )
    shared = member.filter(
        groups__permissions__content_type__app_label="accounts",
        groups__permissions__codename=REVIEW_CAPABILITY,
    )
    return rows.annotate(
        staff_role=Exists(member.filter(groups__name__in=ROLES)),
        entry_role=Exists(member.filter(groups__name__in=(*ENTRY_ROLES, "admin"))),
        review_capability=Exists(direct) | Exists(shared),
    )


def _actions(action):
    if action not in (Action.ENTRY, Action.REVIEW):
        raise ValueError("Choose entry or review.")
    return action, Action.BOTH


def covered(user, action):
    """Condition on ordered tests, including a personal certificate on official orders.

    A query expression keeps whole-list filters, counts and links on the same reading.
    The caller checks the reader's staff role and, for review, explicit capability.
    """
    grants = current().filter(user_id=getattr(user, "pk", user))
    test = OuterRef("test_id")
    section = Cast(OuterRef("test_revision__content__test__section__id"), BigIntegerField())
    matching = grants.filter(Q(test_id=test) | Q(section_id=section), action__in=_actions(action))
    certificate = grants.filter(action=Action.CERTIFICATION, test_id=test)
    ordinary = Q(test_revision__content__test__official_form__isnull=True)
    return Q(Exists(matching)) & (ordinary | Q(Exists(certificate)))


def evidence(user, order, action):
    """Immutable row IDs for the audit event, or None. Prefer a test grant to a section grant."""
    section = order.test_revision.content["test"]["section"]["id"]
    official = order.test_revision.official_form is not None
    grant = Q(action__in=_actions(action)) & (Q(test_id=order.test_id) | Q(section_id=section))
    if official:
        grant |= Q(action=Action.CERTIFICATION, test_id=order.test_id)
    rows = current().filter(grant, user_id=getattr(user, "pk", user))
    found = {}
    for pk, kind in rows.order_by("test_id", "-pk").values_list("pk", "action"):
        key = "certification" if kind == Action.CERTIFICATION else "authorization"
        found.setdefault(key, pk)
    if "authorization" not in found or (official and "certification" not in found):
        return None
    return found


def require_evidence(user, order, action):
    found = evidence(user, order, action)
    if found is None:
        raise PermissionDenied(NOT_AUTHORIZED)
    return found
