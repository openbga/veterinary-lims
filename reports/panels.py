"""The Reports panel of an accession's page (core.panels names it): the accession's released
versions, the current one marked and the others marked as replaced, each to read and to download,
and for a holder of Can review and release results a link to release the next version whenever
one can be released (reports.services.refusals). A supervisor opens an amendment here, or
withdraws the open one while nothing is corrected under it; withdrawn amendments are listed
with their reasons. Called inside the page's one reading, so the panel agrees with the rest of
the page."""

from django.urls import reverse

from clients.permissions import MANAGE_ROLES

from .add_ons import new_add_ons
from .amendments import open_instruction, selected_orders, withdrawal_refusal, withdrawals
from .content import read_accession
from .permissions import can_release
from .selectors import accession_versions
from .services import ON_HOLD, refusals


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
