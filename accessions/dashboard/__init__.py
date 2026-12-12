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
registered (accessions.specimen_list.register_list_filter) through narrow_deviations: while that
app is installed (accessions.registry), the figure's link, count and definition carry that filter
too, and this app imports nothing of the later one. The release reports item narrows it to
accessions with no final report version.
"""

from datetime import timedelta

from django.utils.functional import lazy

from accounts.roles import ROLES
from core.dashboards import Figure, Panel, Part, Readers, RowSet, register

from ..registry import Registry
from ..specimen_list import SPECIMEN_LIST
from ..views import ACCESSION_LIST
from .outcomes import outcome_links, receipt_outcomes
from .sections import led_section_rows, section_rows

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
DEVIATION_FILTERS = Registry()


def narrow_deviations(params, *, wording, app):
    """Count Deviations without client consultation, and link to its list, with these Specimens
    list filters too (a later app's, which it registered on the list: register_list_filter),
    while the app named `app` is installed; `wording` says what they keep, after "on accessions
    that are not cancelled and" in the figure's definition.

    One link carries one value per filter, so an app narrows each filter once: a second narrowing
    of a filter the same app already narrows is refused, naming both (portal verification, V2).
    The same narrowing registered again is the same registration."""
    key = (tuple(sorted(params.items())), wording)  # each narrowing once, all of them applied
    for (known, known_wording), owner in DEVIATION_FILTERS.registered():
        if owner == app and (known, known_wording) != key and set(dict(known)) & set(params):
            raise ValueError(
                f"{app} already narrows Deviations without client consultation by "
                f"{', '.join(sorted(set(dict(known)) & set(params)))} ({known_wording}); "
                f"it cannot narrow it by the same filter again ({wording})."
            )
    DEVIATION_FILTERS.register(key, (dict(params), wording), app=app)


def _deviations(today):
    narrowed = {}
    for params, _wording in DEVIATION_FILTERS.values():
        narrowed.update(params)
    return {"decision": "deviation", "consulted": "no", **NOT_CANCELLED, **narrowed}


def _deviations_definition():
    kept = "".join(f" and {wording}" for _params, wording in DEVIATION_FILTERS.values())
    return (
        f"Specimens accepted with a deviation, on accessions that are not cancelled{kept}, where "
        "the client is not recorded as consulted."
    )


register(
    Figure(
        key="accessions.deviation_unconsulted",
        label="Deviations without client consultation",
        # Worded when shown: with the narrowings of the apps installed then.
        definition=lazy(_deviations_definition, str)(),
        group="risk",
        roles=("client_services", "supervisor"),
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
        "since receipt. Sections with orders you can enter come first.",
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


# The Laboratory supervisor dashboard.

register(
    RowSet(
        key="accessions.led_sections",
        label="Open orders in the sections you lead",
        definition="Each section you lead (every section when you lead none), as on the bench "
        "dashboard, with the orders placed outside the catalog's rule as one more part.",
        group="now",
        roles=("supervisor",),
        query=Readers(roles=ROLES),
        measure=led_section_rows,
        icon="list-check",
        unit="order",
        tone="info",
        status="Open orders",
        order=50,
    )
)


def _before_today(today):
    return {"received_to": (today - timedelta(days=1)).isoformat()}


register(
    Figure(
        key="accessions.undecided_before_today",
        label="Specimens not decided since before today",
        definition="Specimens not decided yet, on accessions that are not cancelled, received "
        "before the laboratory's today: the received-before-today part of Specimens not decided "
        "yet.",
        group="risk",
        roles=("supervisor",),
        url="accessions:specimen-list",
        query=SPECIMEN_LIST,
        params=lambda today: {"decision": "pending", **NOT_CANCELLED, **_before_today(today)},
        oldest="accession__received_at",
        icon="pause-circle-fill",
        unit="specimen",
        tone="warning",
        status="Waiting since before today",
        order=50,
    )
)

register(
    Panel(
        key="accessions.receipt_outcomes",
        label="Receipt outcomes",
        definition="Specimens decided this month to date and last month (the workload), with those "
        "rejected and accepted with a deviation as counts and shares of those decided, the five "
        "most used rejection reasons, and the last twelve whole months.",
        group="doing",
        roles=("supervisor",),
        query=SPECIMEN_LIST,
        measure=receipt_outcomes,
        template="accessions/_receipt_outcomes.html",
        links=outcome_links,
        order=100,
    )
)
