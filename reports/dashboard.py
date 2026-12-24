"""Release reports' figure on the staff dashboards (core.dashboards), and its narrowing of an
earlier one.

- Reviewed, not yet released: accessions that are not cancelled with a reviewed order that no
  released version reports, with the oldest of those orders' accepting reviews, opening the
  Accessions list with its filter Report (reports.selectors.register_list_filter); needing the
  person now on every dashboard of a holder of Can review and release results, as Waiting for
  your review (results.dashboard), whatever the role.
- Deviations without client consultation (accessions.dashboard) counts, from this item on, only
  specimens on accessions with no final version: narrowed with the Specimens list's filter Final
  report, which this app registers on the list (reports.selectors.register_specimen_filter),
  through accessions.dashboard.narrow_deviations. The accessions app imports nothing of this one,
  and uses what it registers only while this app is installed (accessions.registry).
"""

from django.utils.translation import gettext_lazy as _
from django.utils.translation import gettext_noop, pgettext_lazy

from accessions.dashboard import narrow_deviations
from accessions.views import ACCESSION_LIST
from core.dashboards import Figure, register
from results.permissions import REVIEW_CAPABILITY

from .apps import ReportsConfig
from .deliveries import DELIVERIES
from .selectors import FINAL_FILTER, LIST_FILTER, UNRELEASED, WITHOUT_FINAL

narrow_deviations(
    {FINAL_FILTER: WITHOUT_FINAL}, wording="have no final report", app=ReportsConfig.name
)
# The figure's definition with that wording (accessions.dashboard._deviations_definition).
gettext_noop(
    "Specimens accepted with a deviation, on accessions that are not cancelled and have no final "
    "report, where the client is not recorded as consulted."
)

register(
    Figure(
        key="reports.unreleased",
        label=_("Reviewed, not yet released"),
        definition=_(
            "Accessions that are not cancelled with a reviewed test that no released "
            "report version reports, with the oldest of those reviews."
        ),
        group="now",
        capability=REVIEW_CAPABILITY,
        url="accessions:list",
        query=ACCESSION_LIST,
        params={LIST_FILTER: UNRELEASED},
        oldest="oldest_unreleased_review",
        oldest_label=pgettext_lazy("dashboard date", "Oldest review"),
        icon="file-earmark-text",
        unit="accession",
        tone="info",
        status=pgettext_lazy("dashboard status", "Ready to release"),
        order=125,
    )
)

register(
    Figure(
        key="reports.pending_deliveries",
        label=_("Mail and fax not recorded"),
        definition=_(
            "Released versions with at least one mail or fax delivery still to record. "
            "Each version counts once, even when several copies are waiting."
        ),
        group="now",
        roles=("client_services",),
        url="reports:deliveries",
        query=DELIVERIES,
        params={"show": "pending"},
        oldest="released_at",
        oldest_label=pgettext_lazy("dashboard date", "Oldest release"),
        icon="file-earmark-text",
        unit="version",
        tone="warning",
        status=pgettext_lazy("dashboard status", "To record"),
        order=275,
    )
)
