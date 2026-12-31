"""Reports on an accession and earlier results on staff animal, entry and review pages.

The Reports panel of an accession's page lists its released versions, the current one marked
and the others marked as replaced, each to read and to download, and for a holder of Can review
and release results a link to release the next version whenever one can be released
(reports.services.refusals). A supervisor opens an amendment here, or withdraws the open one
while nothing is corrected under it; withdrawn amendments are listed with their reasons.

core.panels calls each panel inside the page's one reading. The animal's panel is in the person's
language, like its page (core.language).
"""

from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.urls import reverse
from django.utils.translation import gettext

from accessions.models import Accession, SubjectKind
from accessions.wording import worded
from clients.permissions import MANAGE_ROLES
from core import access
from core.grids import GridRequest
from core.models import AccessKind

from . import earlier
from .add_ons import new_add_ons
from .amendments import open_instruction, selected_orders, withdrawal_refusal, withdrawals
from .content import read_accession
from .display import COPIED_KINDS
from .forms import AnimalResultFilter
from .models import ReportVersion
from .permissions import can_release
from .selectors import accession_versions
from .services import ON_HOLD, refusals


def _note(request, animal, version_ids):
    access.note(request, AccessKind.HISTORY, target=animal)
    for key in set(version_ids):
        access.note(request, AccessKind.HISTORY, target=ReportVersion(pk=key))


def animal_panel(record, roles):
    """Only direct individual subjects. Filter before paging, load copies for this page only."""
    request, animal = record
    if not roles["user_roles"]:
        raise PermissionDenied
    rows = earlier.eligible().filter(animal_id=animal.pk)
    components = (
        rows.values_list("component_id", "component__test__code", "component__code")
        .order_by("component__test__code", "component__code")
        .distinct()
    )
    form = AnimalResultFilter(request.GET, components=components)
    accessions = Accession.objects.filter(
        subjects__animal=animal, subjects__kind=SubjectKind.ANIMAL
    ).select_related("submitter", "submitter_site")
    if form.is_valid() and (component := form.cleaned_data["component"]):
        rows = rows.filter(component_id=component)
        accessions = accessions.filter(pk__in=rows.order_by().values("accession_id"))
    try:
        size = GridRequest.parse(request.GET, {"received": "received_at"}, "-received").per_page
    except ValueError as exc:
        form.add_error(None, gettext(str(exc)))
        size = 25
    if form.errors:
        accessions = accessions.none()
    page = Paginator(accessions.order_by("-received_at", "-pk"), size).get_page(
        request.GET.get("accessions_page", 1)
    )
    page.object_list = worded(list(page.object_list))
    values = earlier.animal_values(rows.filter(accession_id__in=[item.pk for item in page]))
    for item in page:
        item.earlier_values = values.get(item.pk, [])
        if item.earlier_values:
            item.report_kind = COPIED_KINDS[item.earlier_values[0]["kind"]]
    _note(request, animal, (value["version_id"] for group in values.values() for value in group))
    back = request.GET.get("list")
    return {
        "animal_accessions": page,
        "history_filter": form,
        "history_return": back,
        "history_filtered": bool(form.cleaned_data.get("component")),
        "history_clear_url": reverse(
            "animal:detail",
            args=[animal.pk],
            query={"list": back} if back else {},
            fragment="animal-accessions-heading",
        ),
    }


def comparison_panel(record, roles):
    """Entry and review have already checked the role and capability in this snapshot."""
    request, order, lines, source = record
    if not roles["user_roles"]:
        raise PermissionDenied
    subject = order.specimen.subject
    # A referred order's values are another laboratory's: no comparison with this laboratory's.
    # An order on a run is this laboratory's own work and is compared like any other.
    if subject.kind != SubjectKind.ANIMAL or not subject.animal_id or source.performed_elsewhere:
        return {}
    selected, versions = earlier.recent(
        order.accession, [(order, lines, order.specimen.collection_date)]
    )
    _note(request, subject.animal, versions.values())
    return {
        "comparison_animal": subject.animal,
        "comparisons": [
            value for line in lines for value in selected.get((order.pk, line.component.code), ())
        ],
    }


def accession_panel(accession, roles):
    versions = accession_versions(accession)
    may = can_release(None, roles=roles["user_roles"], capabilities=roles["user_capabilities"])
    amendment = open_instruction(accession.pk) if versions else None
    added = bool(versions and not amendment and new_add_ons(versions[-1]))
    start = withdraw = ""
    if versions and "supervisor" in roles["user_roles"]:
        if amendment and not withdrawal_refusal(amendment):
            withdraw = reverse("reports:amend-withdraw", kwargs={"pk": accession.pk})
        elif not amendment and not added:
            start = reverse("reports:amend", kwargs={"pk": accession.pk})
    url = ""
    on_hold = False
    if may and not accession.is_cancelled:
        # Offered exactly when a version can be released now (reports.services.refusals, the one
        # rule the release page and the release ask too).
        reading = read_accession(accession.pk)
        if reading is not None:
            blockers = refusals(reading, versions)
            on_hold = ON_HOLD in blockers
            if not blockers:
                url = reverse("reports:release", kwargs={"pk": accession.pk})
    return {
        "report_versions": list(reversed(versions)),  # the current one first
        "report_release_url": url,
        "report_on_hold": on_hold,
        "manage_recipients": bool(set(MANAGE_ROLES).intersection(roles["user_roles"])),
        "report_amend_url": start,
        "report_add_ons": versions[-1] if added else None,
        "amendment_blocked": added and "supervisor" in roles["user_roles"],
        "report_amendment": amendment,
        "report_withdraw_url": withdraw,
        "report_withdrawals": list(withdrawals(accession.pk)) if versions else [],
        "amendment_orders": list(selected_orders(amendment)) if amendment else [],
    }
