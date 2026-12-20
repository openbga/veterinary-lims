"""An audited choice made by the portal account itself, even before it has a site grant."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils.translation import gettext as _

from accounts.acting import hold_actor
from accounts.models import User
from core.audit import record_event
from core.concurrency import check_original_state
from core.preferences import WRITABLE_ISOLATION

from .models import ReportNoticePreference


def preference(account):
    """The account's current choice, or the unsaved default on first use."""
    if not isinstance(account, User) or not account.is_active or account.client_id is None:
        raise PermissionDenied("The client portal is for client accounts.")
    return ReportNoticePreference.objects.filter(user=account).first() or ReportNoticePreference(
        user=account
    )


@transaction.atomic
def save(*, actor, enabled, expected_state):
    """Lock the account even before its first choice. Concurrent edits serialize here,
    and an outbox attempt holding that row shared keeps the choice through sending."""
    current = hold_actor(actor)
    if current is None or current.client_id is None or not current.is_active:
        raise PermissionDenied("The client portal is for client accounts.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Save email preferences at READ COMMITTED isolation.")
    account = User.objects.select_for_update(no_key=True).get(pk=current.pk)
    choice = preference(account)
    if type(enabled) is not bool or not expected_state:
        raise ValidationError(_("Reload Preferences and check your choice before saving."))
    try:
        check_original_state(choice, expected_state)
    except ValidationError:
        # Shown on the translated Preferences page (core.language), so in the person's language.
        raise ValidationError(
            _(
                "Your email preference changed after you opened it. Reload Preferences and "
                "check your choice before saving."
            )
        ) from None
    if choice.enabled == enabled:
        raise ValidationError(_("Change your email preference before saving."))
    before = {"enabled": choice.enabled, "revision": choice.revision}
    choice.enabled = enabled
    choice.revision += 1
    choice.save()
    record_event(
        actor=account,
        action="reportnoticepreference.changed",
        obj=choice,
        before=before,
        after={"enabled": choice.enabled, "revision": choice.revision},
    )
    return choice
