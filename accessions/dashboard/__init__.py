"""Receipt figures on the staff dashboard (core.dashboards), counted from the lists they open: the
Specimens list (accessions.specimen_list.SPECIMEN_LIST) and the Accessions list
(accessions.views.ACCESSION_LIST). "Today" is the laboratory's day (accessions.days).

Every specimen figure counts received specimens only (specimen_selectors.received_specimens): a
derived specimen has no receipt decision and is never "not decided yet". What these records
support: AAVLD Requirements (2018-07) §5.8.3 and §5.8.4, departures from specified conditions
recorded at receipt and the client consulted before proceeding; ISO/IEC 17025:2017 §7.4.3. The
figures show what is recorded; they do not make a laboratory meet either text.

The demonstration records that give each figure a count are this package's seed
(accessions.dashboard.seed, in core.seeding.SEED_APPS).

A later app narrows Deviations without client consultation with a Specimens list filter it
registered (accessions.specimen_list.register_list_filter) through narrow_deviations: the figure's
link and count then carry that filter too, and this app imports nothing of the later one. The
release reports item narrows it to accessions with no final report version.
"""

from datetime import timedelta

from accounts.roles import ROLES
from core.dashboards import Figure, Part, Readers, RowSet, register

from ..specimen_list import SPECIMEN_LIST
from ..views import ACCESSION_LIST
from .sections import section_rows

# The bench: technologists, and pathologists until the Pathologist dashboard is built.
BENCH = ("technologist", "pathologist")

NOT_CANCELLED = {"cancelled": "no"}

register(
    Figure(
        key="accessions.undecided",
        label="Specimens not decided yet",
        definition="Specimens whose receipt decision is not decided yet, on accessions that are "
        "not cancelled.",
        group="now",
        roles=("client_services", *BENCH),
        url="accessions:specimen-list",
        query=SPECIMEN_LIST,
        params={"decision": "pending", **NOT_CANCELLED},
        parts=(
            Part(
                "before_today",
                "Received before today",
                lambda today: {"received_to": (today - timedelta(days=1)).isoformat()},
            ),
        ),
        oldest="accession__received_at",
        icon="pause-circle-fill",
        unit="specimen",
        tone="hold",
        order=100,
    )
)

register(
    Figure(
        key="accessions.no_specimen",
        label="Accessions with no specimen",
        definition="Accessions with status Received and no specimen recorded.",
        group="now",
        roles=("client_services",),
        url="accessions:list",
        query=ACCESSION_LIST,
        params={"status": "received", "specimens": "none"},
        oldest="received_at",
        icon="inbox",
        unit="accession",
        tone="warning",
        status="Needs specimens",
        order=200,
    )
)

# The Specimens list filters later apps narrow Deviations without client consultation with
# (narrow_deviations): {name: value}.
DEVIATION_FILTERS = {}


def narrow_deviations(params):
    """Count Deviations without client consultation, and link to its list, with these Specimens
    list filters too: a later app's, which it registered on the list (register_list_filter)."""
    DEVIATION_FILTERS.update(params)


def _deviations(today):
    return {"decision": "deviation", "consulted": "no", **NOT_CANCELLED, **DEVIATION_FILTERS}


register(
    Figure(
        key="accessions.deviation_unconsulted",
        label="Deviations without client consultation",
        definition="Specimens accepted with a deviation, on accessions that are not cancelled and "
        "have no final report, where the client is not recorded as consulted.",
        group="risk",
        roles=("client_services",),
        url="accessions:specimen-list",
        query=SPECIMEN_LIST,
        params=_deviations,
        oldest="decided_at",
        icon="exclamation-triangle",
        unit="specimen",
        tone="warning",
        status="Client not consulted",
        order=100,
    )
)


def _today(today):
    return {"received_from": today.isoformat(), "received_to": today.isoformat(), **NOT_CANCELLED}


register(
    Figure(
        key="accessions.received_today",
        label="Accessions received today",
        definition="Accessions received on the laboratory's today that are not cancelled.",
        group="today",
        roles=("client_services",),
        url="accessions:list",
        query=ACCESSION_LIST,
        params=_today,
        parts=(Part("stat", "STAT", {"priority": "stat"}),),
        icon="calendar3",
        unit="accession",
        tone="info",
        status="Received",
        order=100,
    )
)


register(
    RowSet(
        key="accessions.sections",
        label="Open orders by section",
        definition="Each section's open orders (ordered or in progress, on accessions that are not "
        "cancelled), as its worklist shows them, with the STAT part and the oldest order's days "
        "since receipt.",
        group="now",
        roles=BENCH,
        query=Readers(roles=ROLES),  # every staff role reads the worklists
        measure=section_rows,
        icon="list-check",
        unit="order",
        tone="info",
        status="Open orders",
        order=50,
    )
)
