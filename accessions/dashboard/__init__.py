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
from django.utils.translation import gettext, gettext_noop, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from accounts.roles import ROLES
from core.dashboards import Figure, Panel, Part, Readers, RowSet, register

from ..registry import Registry
from ..specimen_list import SPECIMEN_LIST
from ..views import ACCESSION_LIST
from .outcomes import receipt_outcomes
from .sections import led_section_rows, section_rows

BENCH = ("technologist",)

NOT_CANCELLED = {"cancelled": "no"}

register(
    Figure(
        key="accessions.undecided",
        label=_("Specimens not decided yet"),
        definition=_(
            "Specimens whose receipt decision is not decided yet, on accessions that are "
            "not cancelled."
        ),
        group="now",
        roles=("client_services", *BENCH),
        url="accessions:specimen-list",
        query=SPECIMEN_LIST,
        params={"decision": "pending", **NOT_CANCELLED},
        parts=(
            Part(
                "before_today",
                _("Received before today"),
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
        label=_("Accessions with no specimen"),
        definition=_("Accessions with status Received and no specimen recorded."),
        group="now",
        roles=("client_services",),
        url="accessions:list",
        query=ACCESSION_LIST,
        params={"status": "received", "specimens": "none"},
        oldest="received_at",
        icon="inbox",
        unit="accession",
        tone="warning",
        status=pgettext_lazy("dashboard status", "Needs specimens"),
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
    that are not cancelled and" in the figure's definition; the app marks that whole sentence for
    translation (gettext_noop), or it stays in English.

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
    """The whole sentence in English, then translated whole: how the parts join differs between
    languages. The app that narrows the figure marks the sentence its wording makes."""
    kept = "".join(f" and {wording}" for _params, wording in DEVIATION_FILTERS.values())
    english = (
        f"Specimens accepted with a deviation, on accessions that are not cancelled{kept}, where "
        "the client is not recorded as consulted."
    )
    return gettext(english)


# The sentence above with no narrowing.
gettext_noop(
    "Specimens accepted with a deviation, on accessions that are not cancelled, where the client "
    "is not recorded as consulted."
)


register(
    Figure(
        key="accessions.deviation_unconsulted",
        label=_("Deviations without client consultation"),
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
        status=pgettext_lazy("dashboard status", "Client not consulted"),
        order=100,
    )
)


def _today(today):
    return {"received_from": today.isoformat(), "received_to": today.isoformat(), **NOT_CANCELLED}


register(
    Figure(
        key="accessions.received_today",
        label=_("Accessions received today"),
        definition=_("Accessions received on the laboratory's today that are not cancelled."),
        group="today",
        roles=("client_services",),
        url="accessions:list",
        query=ACCESSION_LIST,
        params=_today,
        parts=(Part("stat", _("STAT"), {"priority": "stat"}),),
        icon="calendar3",
        unit="accession",
        tone="info",
        status=pgettext_lazy("dashboard status", "Received"),
        order=100,
    )
)


register(
    RowSet(
        key="accessions.sections",
        label=_("Open orders by section"),
        definition=_(
            "Each section's open orders (ordered or in progress, on accessions that are not "
            "cancelled), as its worklist shows them, with the STAT part and the oldest order's "
            "days since receipt. Sections with orders you can enter come first."
        ),
        group="now",
        roles=BENCH,
        query=Readers(roles=ROLES),  # every staff role reads the worklists
        measure=section_rows,
        icon="list-check",
        unit="order",
        tone="info",
        status=pgettext_lazy("dashboard status", "Open orders"),
        order=50,
    )
)


# The Laboratory supervisor dashboard.

register(
    RowSet(
        key="accessions.led_sections",
        label=_("Open orders in the sections you lead"),
        definition=_(
            "Each section you lead (every section when you lead none), as on the bench "
            "dashboard, with the orders placed outside the catalog's rule as one more part."
        ),
        group="now",
        roles=("supervisor",),
        query=Readers(roles=ROLES),
        measure=led_section_rows,
        icon="list-check",
        unit="order",
        tone="info",
        status=pgettext_lazy("dashboard status", "Open orders"),
        order=50,
    )
)


def _before_today(today):
    return {"received_to": (today - timedelta(days=1)).isoformat()}


register(
    Figure(
        key="accessions.undecided_before_today",
        label=_("Specimens not decided since before today"),
        definition=_(
            "Specimens not decided yet, on accessions that are not cancelled, received "
            "before the laboratory's today: the received-before-today part of Specimens not "
            "decided yet."
        ),
        group="risk",
        roles=("supervisor",),
        url="accessions:specimen-list",
        query=SPECIMEN_LIST,
        params=lambda today: {"decision": "pending", **NOT_CANCELLED, **_before_today(today)},
        oldest="accession__received_at",
        icon="pause-circle-fill",
        unit="specimen",
        tone="warning",
        status=pgettext_lazy("dashboard status", "Waiting since before today"),
        order=50,
    )
)

register(
    Panel(
        key="accessions.receipt_outcomes",
        label=_("Receipt outcomes"),
        definition=_(
            "Shares of this month's receipt decisions that rejected a specimen or "
            "accepted it with a deviation. Open Laboratory indicators for counts and "
            "earlier months."
        ),
        group="doing",
        roles=("supervisor",),
        query=SPECIMEN_LIST,
        measure=receipt_outcomes,
        template="accessions/_receipt_outcomes.html",
        order=100,
    )
)
