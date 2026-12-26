"""What a record's History panel shows each entry as (docs/ui-standards.md section 6, rule 4).

Kinds. The panel filters its entries by kind: Corrections, Decisions, and Orders and results.
ACTION_KINDS is the one mapping from an audit action (core.models.AuditEvent.action) to its kind;
an entry built from something other than an audit event names the audit action the same change
records. An action the panel shows only under All is listed in ALL_ONLY, deliberately: every
action the code records is in exactly one of the two (tests/test_history.py reads them from the
source).

  Corrections         a change to details already recorded: corrected, amended, updated, changed
  Decisions           a judgement someone made about the record: accepted, rejected, reviewed,
                      released, placed or lifted on hold, cancelled, withdrawn, retired, issued
  Orders and results  a test ordered, its results entered, started, completed or reopened, the
                      runs and referrals that carry it, and results given by telephone

Interval basis. A correction to a field a numeric result's reference interval is chosen by
(results.intervals.Inputs) carries the words "Changes the interval basis". The fields are defined
once per record kind: animals.vocabulary.INTERVAL_BASIS_FIELDS for animals, groups and the
subjects copied from them, and accessions.models.COLLECTION_BASIS_FIELDS for accessions and
specimens. changes_basis tells whether one event changed any of them.

Order. Entries show newest first unless the person chose Oldest first, a preference of their own
(core.preferences, key history.order; core.history_views saves it).
"""

from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

CORRECTIONS = "corrections"
DECISIONS = "decisions"
ORDERS = "orders"

# Each kind and the words of its filter, in the order the filters show after All. The panel's tools
# are in the person's language (core.language) on every page.
KINDS = {
    CORRECTIONS: _("Corrections"),
    DECISIONS: pgettext_lazy("history", "Decisions"),
    ORDERS: _("Orders and results"),
}

ACTION_KINDS = {
    # Accessions, subjects, specimens and official forms
    "accession.corrected": CORRECTIONS,
    "accession.amended": CORRECTIONS,
    "accession.cancelled": DECISIONS,
    "accession.status_followed": ORDERS,
    "accession.animals_imported": ORDERS,
    "accession_numbering.updated": CORRECTIONS,
    "subject.amended": CORRECTIONS,
    "specimen.corrected": CORRECTIONS,
    "specimen.derived_corrected": CORRECTIONS,
    "specimen.pool_corrected": CORRECTIONS,
    "specimen.decided": DECISIONS,
    "officialform.corrected": CORRECTIONS,
    "rejectionreason.updated": CORRECTIONS,
    # Ordered tests and their results
    "orderedtest.ordered": ORDERS,
    "orderedtest.results_started": ORDERS,
    "orderedtest.completed": ORDERS,
    "orderedtest.reopened": ORDERS,
    "orderedtest.file_added": ORDERS,
    "orderedtest.file_withdrawn": ORDERS,
    "orderedtest.image_changed": ORDERS,
    "orderedtest.run_removed": ORDERS,
    "orderedtest.run_rejected": ORDERS,
    "orderedtest.source_changed": ORDERS,
    "orderedtest.cancelled": DECISIONS,
    "orderedtest.reviewed": DECISIONS,
    "orderedtest.returned": DECISIONS,
    "orderedtest.amendment_withdrawn": DECISIONS,
    "result.entered": ORDERS,
    "result.changed": CORRECTIONS,
    "ordercomment.written": ORDERS,
    "ordercomment.changed": CORRECTIONS,
    "resultcall.recorded": ORDERS,
    "resultcall.corrected": CORRECTIONS,
    "resultcall.withdrawn": DECISIONS,
    "casesummary.recorded": ORDERS,
    "casesummary.signed": DECISIONS,
    "casedisposition.recorded": DECISIONS,
    "results.case_assignment_changed": CORRECTIONS,
    "results.preliminary_deadline_changed": CORRECTIONS,
    "narrativesnippet.changed": CORRECTIONS,
    "narrativesnippet.retired": DECISIONS,
    # Reports
    "reportversion.released": DECISIONS,
    "amendment.opened": CORRECTIONS,
    "amendment.withdrawn": DECISIONS,
    "reportrecipient.revoked": DECISIONS,
    "reportnoticepreference.changed": CORRECTIONS,
    # Runs and control materials
    "run.orders_added": ORDERS,
    "run.position_removed": ORDERS,
    "run.controls_recorded": ORDERS,
    "run.accepted": DECISIONS,
    "run.rejected": DECISIONS,
    "controlmaterial.changed": CORRECTIONS,
    # Referrals
    "referral.assigned": ORDERS,
    "referral.shipped": ORDERS,
    "referral.received": ORDERS,
    "referral.withdrawn": DECISIONS,
    "laboratory.changed": CORRECTIONS,
    # Holds, custody, retention and notifiable conditions
    "hold.placed": DECISIONS,
    "hold.lifted": DECISIONS,
    "custody.corrected": CORRECTIONS,
    "custody.handover_corrected": CORRECTIONS,
    "retention.correction": CORRECTIONS,
    "retention.disposal": DECISIONS,
    "retention.withdrawal": DECISIONS,
    "retention.reviewed": DECISIONS,
    "condition.published": DECISIONS,
    "condition.retired": DECISIONS,
    "notification.corrected": CORRECTIONS,
    "notification.withdrawn": DECISIONS,
    # Animals, groups, species and breeds
    "animal.updated": CORRECTIONS,
    "animal_identifier.updated": CORRECTIONS,
    "animal_group.updated": CORRECTIONS,
    "species.updated": CORRECTIONS,
    "breed.updated": CORRECTIONS,
    # Client organizations
    "client.updated": CORRECTIONS,
    "client_contact.updated": CORRECTIONS,
    "site.updated": CORRECTIONS,
    # The test catalog
    "test.updated": CORRECTIONS,
    "component.updated": CORRECTIONS,
    "panel.updated": CORRECTIONS,
    "section.updated": CORRECTIONS,
    "unit.updated": CORRECTIONS,
    "specimentype.updated": CORRECTIONS,
    "choicelist.updated": CORRECTIONS,
    "choicevalue.updated": CORRECTIONS,
    "referenceinterval.updated": CORRECTIONS,
    "organismgroup.updated": CORRECTIONS,
    "breakpoint.ended": DECISIONS,
    "method.updated": CORRECTIONS,
    "method.corrected": CORRECTIONS,
    "method.approved": DECISIONS,
    "method.retired": DECISIONS,
    "methodevidence.withdrawn": DECISIONS,
    "codemap.updated": CORRECTIONS,
    "externalsystem.updated": CORRECTIONS,
    "external_identifier.corrected": CORRECTIONS,
    "external_identifier.ended": DECISIONS,
    "imports.mapping_saved": CORRECTIONS,
    "turnaround.target_saved": CORRECTIONS,
    "turnaround.holiday_saved": CORRECTIONS,
    "turnaround.weekdays_changed": CORRECTIONS,
    # Billing
    "billing.payer_changed": CORRECTIONS,
    "billing.price_assigned": DECISIONS,
    "billing.ready": DECISIONS,
    "billing.invoice_issued": DECISIONS,
    "billing.credit_issued": DECISIONS,
    "billing.published": DECISIONS,
    # Exports, indicators and labels
    "export.target_revised": CORRECTIONS,
    "indicators.closed": DECISIONS,
    "indicators.recounted": CORRECTIONS,
    "labels.size_set": CORRECTIONS,
    # The laboratory, announcements, attachments and authorizations
    "lab.profile_changed": CORRECTIONS,
    "lab.contact_changed": CORRECTIONS,
    "lab.logo_changed": CORRECTIONS,
    "lab.logo_removed": CORRECTIONS,
    "lab.certificate_changed": CORRECTIONS,
    "lab.record_retention_changed": CORRECTIONS,
    "lab.second_factor_rule_changed": CORRECTIONS,
    "lab.session_limits_changed": CORRECTIONS,
    "announcement.changed": CORRECTIONS,
    "announcement.withdrawn": DECISIONS,
    "attachment.withdrawn": DECISIONS,
    "authorization.granted": DECISIONS,
    "authorization.withdrawn": DECISIONS,
    "authorization.notice_changed": CORRECTIONS,
    "assistants.policy_changed": CORRECTIONS,
    "assistants.client_changed": CORRECTIONS,
    # Accounts
    "account.updated": CORRECTIONS,
    "group.updated": CORRECTIONS,
}

# Recorded, but neither a correction, a decision nor an order or result: shown only under All.
ALL_ONLY = frozenset(
    {
        # First records of something new
        "accession.received",
        "specimen.added",
        "specimen.derived",
        "specimen.pool_recorded",
        "officialform.recorded",
        "rejectionreason.created",
        "submission.submitted",
        "submission.received",
        "animal.created",
        "animal_identifier.added",
        "animal_group.created",
        "species.created",
        "breed.created",
        "client.created",
        "client_contact.added",
        "site.created",
        "portal_access.set",
        "portal_access.reset",
        "test.created",
        "component.created",
        "panel.created",
        "section.created",
        "unit.created",
        "specimentype.created",
        "choicelist.created",
        "choicevalue.created",
        "referenceinterval.created",
        "organismgroup.created",
        "breakpoint.created",
        "method.recorded",
        "methodevidence.recorded",
        "codemap.created",
        "externalsystem.created",
        "external_identifier.added",
        "controlmaterial.created",
        "run.created",
        "run.control_added",
        "laboratory.created",
        "necropsycase.opened",
        "narrativesnippet.created",
        "condition.matched",
        "notification.recorded",
        "custody.recorded",
        "custody.marked",
        "retention.class_recorded",
        "retention.location",
        "reportrecipient.added",
        "reportdelivery.sent",
        "attachment.added",
        "announcement.posted",
        "lab.certificate_added",
        "lab.certificate_removed",
        "export.target_created",
        # Imports, exports, printing and billing records kept by the application
        "codemap.file_imported",
        "catalog.file_imported",
        "imports.file_imported",
        "export.queued",
        "export.resent",
        "export.busy",
        "export.failed",
        "export.retrying",
        "export.stopped",
        "export.handed_off",
        "labels.printed",
        "billing.charged",
        "billing.missing_price",
        "billing.reversed",
        "billing.accounting_csv_downloaded",
        # Accounts, sign-in and setting up the laboratory
        "account.created",
        "account.authenticator_added",
        "account.authenticator_removed",
        "account.password_changed",
        "account.password_marked_compromised",
        "account.recovery_codes_replaced",
        "account.sessions_ended",
        "account.single_sign_on_linked",
        "account.single_sign_on_unlinked",
        "account.single_sign_on_signed_in",
        "account.single_sign_on_refused",
        "group.created",
        "jobs.system_account_created",
        "setup.lab_created",
        "setup.lab_updated",
        "setup.group_created",
        "setup.account_created",
        "setup.account_roles_added",
        "demo.seeded",
    }
)


def kind_of(action, correcting=False):
    """The kind of an entry recording `action` (CORRECTIONS, DECISIONS or ORDERS), or None for an
    entry shown only under All. An entry that corrects an earlier one (`correcting`: a later
    revision recorded with a reason) is a correction whatever action it reuses: a corrected body
    disposition records casedisposition.recorded again, a corrected referral referral.assigned."""
    return CORRECTIONS if correcting else ACTION_KINDS.get(action or "")


def changes_basis(before, after, fields):
    """Whether an event moving a record from `before` to `after` (an audit event's snapshots)
    changed one of `fields`: a field the event wrote whose value differs from before."""
    before, after = before or {}, after or {}
    return any(name in after and before.get(name) != after[name] for name in fields)


# The person's order of the History panel (core.preferences): kept only when it is Oldest first;
# without it the panel shows the newest entry first.
ORDER_KEY = "history.order"
NEWEST = "newest"
OLDEST = "oldest"
ORDERS_SHOWN = ((NEWEST, _("Newest first")), (OLDEST, _("Oldest first")))


def order_for(request):
    """NEWEST or OLDEST: the signed-in person's chosen order (NEWEST without a choice)."""
    from core import preferences

    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return NEWEST
    return OLDEST if preferences.for_request(request).get(ORDER_KEY) == OLDEST else NEWEST
