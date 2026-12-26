"""One scope for every request list, count, detail and requisition."""

from django import forms
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from accessions.permissions import RECEIVE_ROLES, require_receiver
from clients.portal import client_scope, current_access, portal_sites
from core.forms import SearchFilter
from core.lists import ListQuery

from .models import Submission

NO_ACCESS = (
    "The laboratory has not given this account access to send requests. "
    "Ask the laboratory if you should send them."
)


def require_portal(user):
    if not user or not user.is_authenticated or not user.is_active or not user.client_id:
        raise PermissionDenied("A portal account is required.")


def require_sender(user):
    """The grant in force that a new request needs. Without one (its last day passed, it was
    reset or never set, or the account moved) an account still reads what it sent itself."""
    require_portal(user)
    grant = current_access(user)
    if grant is None:
        raise PermissionDenied(NO_ACCESS)
    return grant


def portal_requests(user):
    """The author's exception never crosses an organization boundary."""
    require_portal(user)
    rows = client_scope(Submission.objects.all(), user)
    grant = current_access(user)
    if grant and grant.whole_organization:
        return rows
    visible = Q(submitted_by_id=user.pk)
    if grant:
        visible |= Q(site__in=portal_sites(user))
    return rows.filter(visible)


def staff_requests(user):
    require_receiver(user)
    return Submission.objects.all()


# A request's status as both lists and the client portal name it, in the person's language
# (core.language), in the filter and in submissions/portal/_status.html. A request's staff page is
# in English (submissions/_status.html).
STATUS_NAMES = {
    "waiting": pgettext_lazy("request status", "Waiting for receipt"),
    "received": pgettext_lazy("request status", "Received"),
}


class RequestFilter(SearchFilter):
    status = forms.ChoiceField(
        required=False,
        choices=(("", _("Any status")), *STATUS_NAMES.items()),
        label=_("Status"),
    )


WAITING = {"status": "waiting"}


def _refine(rows, data):
    status = data.get("status")
    return rows.filter(receipt__isnull=status == "waiting") if status else rows


def _list(scope, roles):
    return ListQuery(
        rows=lambda user: (
            scope(user)
            .select_related("receipt")
            .only(
                "pk",
                "number",
                "submitted_at",
                "sender",
                "organization",
                "site_name",
                "reference",
                "receipt__id",
            )
        ),
        form_class=RequestFilter,
        roles=roles,
        search_fields=("number", "reference", "organization", "site_name", "sender"),
        refine=_refine,
    )


STAFF_LIST = _list(staff_requests, RECEIVE_ROLES)
PORTAL_LIST = _list(portal_requests, ())
