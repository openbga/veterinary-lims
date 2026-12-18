"""Audited changes to personal authorizations and expiry notices.

The access gates are taken in key order, before any rows. An entry or review holds the
recipient's gate shared from its first lock, so a withdrawal either waits for the decision to
commit or precedes the decision's fresh reading. The same gate serializes overlapping grants.
"""

from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Q

from accounts.acting import close_access, hold_actor
from accounts.models import User
from accounts.roles import ROLES, roles_and_capabilities
from catalog.models import Section, Test
from core.audit import record_event
from core.preferences import WRITABLE_ISOLATION

from .models import DEFAULT_NOTICE, MAX_NOTICE, Action, Authorization, Notice, Withdrawal
from .permissions import ENTRY_ROLES, REVIEW_CAPABILITY, require_manager

STALE_NOTICE = "The notice period changed. Reload and compare the new value before saving."


def _manager(actor, subject_id=None):
    if not isinstance(actor, User) or actor.pk is None:
        raise PermissionDenied
    require_manager(actor)
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_isolation")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Change authorizations only at READ COMMITTED isolation.")
    if subject_id is not None:
        close_access([actor.pk, subject_id])
    current = hold_actor(actor)
    require_manager(current)
    return current


def _key(record, model, name):
    pk = record.pk if isinstance(record, model) else record
    if type(pk) is not int or not 0 < pk < 2**63:
        raise ValidationError({name: "Choose an existing record."})
    return pk


def _text(text, name, limit):
    if not isinstance(text, str) or not text.strip() or "\0" in text or len(text) > limit:
        raise ValidationError({name: f"Enter text up to {limit} characters long."})
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValidationError({name: "Use text that can be saved as UTF-8."}) from exc
    return text.strip()


def _eligible(user, action):
    roles, capabilities = roles_and_capabilities(user)
    if not roles.intersection(ROLES):
        raise ValidationError({"user": "Choose an active staff member with a role."})
    if action in (Action.ENTRY, Action.BOTH) and not roles.intersection(ENTRY_ROLES):
        raise ValidationError({"user": "Choose someone with a result entry role."})
    if action in (Action.REVIEW, Action.BOTH) and REVIEW_CAPABILITY not in capabilities:
        raise ValidationError({"user": "This person needs Can review and release results."})


def _dates(action, starts_on, ends_on):
    if type(starts_on) is not date:
        raise ValidationError({"starts_on": "Enter the first day."})
    if ends_on is None and action == Action.CERTIFICATION:
        raise ValidationError({"ends_on": "Enter the certification's last day."})
    if ends_on is not None and (type(ends_on) is not date or ends_on < starts_on):
        raise ValidationError({"ends_on": "Use the first day or a later day."})


def _overlaps(user, section, test, action, starts_on, ends_on):
    actions = {
        Action.ENTRY: (Action.ENTRY, Action.BOTH),
        Action.REVIEW: (Action.REVIEW, Action.BOTH),
        Action.BOTH: (Action.ENTRY, Action.REVIEW, Action.BOTH),
        Action.CERTIFICATION: (Action.CERTIFICATION,),
    }
    rows = Authorization.objects.filter(
        Q(ends_on__isnull=True) | Q(ends_on__gte=starts_on),
        user=user,
        section=section,
        test=test,
        action__in=actions[action],
        withdrawal__isnull=True,
    )
    if ends_on is not None:
        rows = rows.filter(starts_on__lte=ends_on)
    return rows.exists()


@transaction.atomic
def grant(*, actor, user, action, starts_on, reference, section=None, test=None, ends_on=None):
    """Record one grant or certification. Corrections withdraw it and add a new row."""
    require_manager(actor)
    pk = _key(user, User, "user")
    manager = _manager(actor, pk)
    if action not in Action.values:
        raise ValidationError({"action": "Choose the work or certification to record."})
    _dates(action, starts_on, ends_on)
    reference = _text(reference, "reference", 200)
    if (section is None) == (test is None):
        raise ValidationError("Choose one section or one test.")
    if action == Action.CERTIFICATION and test is None:
        raise ValidationError({"test": "A certification covers one test."})
    # A retired test or section can still have outstanding orders with that frozen scope.
    if test is not None:
        test = Test.objects.filter(pk=_key(test, Test, "test")).first()
        if test is None:
            raise ValidationError({"test": "Choose an existing test."})
        if (
            action == Action.CERTIFICATION
            and not test.revisions.filter(content__test__official_form__isnull=False).exists()
        ):
            raise ValidationError({"test": "Choose a test with an official revision."})
    else:
        section = Section.objects.filter(pk=_key(section, Section, "section")).first()
        if section is None:
            raise ValidationError({"section": "Choose an existing section."})
    member = User.objects.filter(pk=pk).first()
    if member is None:
        raise ValidationError({"user": "Choose an active staff member."})
    _eligible(member, action)
    if _overlaps(member, section, test, action, starts_on, ends_on):
        raise ValidationError(
            "This person's dates overlap another record for the same work and scope. "
            "Check the dates or withdraw the earlier record first."
        )
    saved = Authorization.objects.create(
        user=member,
        section=section,
        test=test,
        action=action,
        starts_on=starts_on,
        ends_on=ends_on,
        reference=reference,
        recorded_by=manager,
    )
    record_event(
        actor=manager,
        action="authorization.granted",
        obj=saved,
        after={
            "user": member.pk,
            "action": action,
            "test": saved.test_id,
            "section": saved.section_id,
            "starts_on": starts_on.isoformat(),
            "ends_on": ends_on.isoformat() if ends_on else None,
        },
    )
    return saved


@transaction.atomic
def withdraw(*, actor, authorization, reason):
    """Withdraw exactly the immutable record shown, even if its subject is no longer active."""
    require_manager(actor)
    pk = _key(authorization, Authorization, "authorization")
    saved = Authorization.objects.filter(pk=pk).first()
    if saved is None:
        raise ValidationError("This authorization is unavailable.")
    manager = _manager(actor, saved.user_id)
    if Withdrawal.objects.filter(authorization=saved).exists():
        raise ValidationError("This record has already been withdrawn.")
    reason = _text(reason, "reason", 2000)
    withdrawal = Withdrawal.objects.create(authorization=saved, recorded_by=manager, reason=reason)
    record_event(
        actor=manager,
        action="authorization.withdrawn",
        obj=saved,
        after={"withdrawal": withdrawal.pk},
        reason=reason,
    )
    return withdrawal


def notice_period():
    return Notice.objects.order_by("-revision").values_list("days", "revision").first() or (
        DEFAULT_NOTICE,
        0,
    )


@transaction.atomic
def set_notice(*, actor, days, expected_revision):
    manager = _manager(actor)
    if type(days) is not int or not 0 <= days <= MAX_NOTICE:
        raise ValidationError({"days": f"Use a whole number from 0 to {MAX_NOTICE}."})
    # Serialize the first setting too. Ordinary reads continue while this lock is held.
    with connection.cursor() as cursor:
        cursor.execute("LOCK TABLE authorizations_notice IN SHARE ROW EXCLUSIVE MODE")
    previous, revision = notice_period()
    if type(expected_revision) is not int or revision != expected_revision:
        raise ValidationError(STALE_NOTICE)
    if previous == days:
        raise ValidationError({"days": "This is already the notice period."})
    saved = Notice.objects.create(days=days, revision=revision + 1, recorded_by=manager)
    record_event(
        actor=manager,
        action="authorization.notice_changed",
        obj=saved,
        before={"days": previous, "revision": revision},
        after={"days": days, "revision": saved.revision},
    )
    return saved
