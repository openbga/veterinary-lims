"""Independent approval of narratives, supplied gross findings and case summaries.

The signer must belong to the Pathologist role itself (is_pathologist): the sign-off names
them as the pathologist, so the admin role, which does the other operational roles' work, does
not sign out unless the account is also a pathologist.

The page carries a keyed digest of the exact reading, not the text. A password is checked once
for this POST, and a code too when the account has an authenticator app, outside the transaction
so a failed attempt stays recorded. Inside review_order's transaction the acting account's row is
also held FOR SHARE because password-only changes may proceed while the ordinary access gate is
held. Approval rechecks the password binding, the account's authenticator apps and the page under
lock. It never accepts or creates a reusable session confirmation.
"""

import json
from dataclasses import dataclass
from time import monotonic

from allauth.account.adapter import get_adapter
from allauth.core import context, ratelimit
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables

from accounts import confirmation
from catalog.models import ResultKind
from catalog.revisions import revision_components
from core import signoffs
from core.models import SignOffMeaning
from jobs.locks import share_lock

from . import order_images
from .intervals import age_on
from .permissions import require_reviewer
from .selectors import order_results

STALE = "The information for sign-out changed. Check the order and sign out again."
PASSWORD = "Enter your password again to sign out this order."
CODE = "Enter a code from your authenticator app, or a recovery code, to sign out this order."
AGAIN_WITH_CODE = "Enter your password again with the code."
LIMIT = "Too many attempts to confirm it is you. Wait a minute, then try again."
NOT_PATHOLOGIST = "Only a member of the Pathologist role can sign out this order."
FIELD = confirmation.PASSWORD_FIELD
CODE_FIELD = confirmation.CODE_FIELD
SIGNING_ROLE = "pathologist"


def is_pathologist(user):
    """Whether `user` (an active staff account) belongs to the Pathologist role group itself. The
    admin role alone does not count. Inside review_order the memberships are held (accounts.acting)
    so this reading stays true until commit."""
    return bool(
        user is not None
        and user.is_authenticated
        and user.is_active
        and user.client_id is None
        and user.groups.filter(name=SIGNING_ROLE).exists()
    )


def require_pathologist(user):
    if not is_pathologist(user):
        raise PermissionDenied(NOT_PATHOLOGIST)


def narrative(revision):
    """Whether a test revision has a narrative line: every order of it is a pathology order."""
    return any(c.kind == ResultKind.NARRATIVE for c in revision_components(revision))


def required(order):
    """Even a narrative line marked Not done belongs to a pathology order."""
    return narrative(order.test_revision) or hasattr(order, "necropsy_case")


def _line(line):
    """An immutable revision identifies all value fields, even in a mixed test."""
    result = line.result
    if result is None:
        raise ValidationError(STALE)
    return {
        "component": line.component.component_id,
        "code": line.component.code,
        "kind": result.kind,
        "result": result.pk,
        "revision": result.revision,
        "author": result.changed_by_id,
        "value": result.value_text,
        "not_done": result.not_done_reason,
        "narrative": result.narrative,
    }


def facts(order, comment, lines):
    """The review's order, specimen and subject, every result revision and the order comment."""
    from .reviews import received_of

    specimen = order.specimen
    subject = specimen.subject
    received = received_of(specimen)
    day = specimen.collection_date
    age = age_on(subject, day)
    return {
        **({"case": order.necropsy_case.pk} if hasattr(order, "necropsy_case") else {}),
        "order_revision": order.revision,
        "test_revision": order.test_revision_id,
        "test_code": order.test_code,
        "test_name": order.test_name,
        "accession": order.accession_id,
        "accession_number": order.accession.number,
        "accession_revision": order.accession.revision,
        "specimen": specimen.pk,
        "specimen_code": specimen.code,
        "specimen_revision": specimen.revision,
        "received": received.pk,
        "received_revision": received.revision,
        "collected": day.isoformat() if day else None,
        "subject": subject.pk,
        "animal": subject.label,
        "species": subject.species_name,
        "breed": subject.breed_shown,
        "sex": subject.sex,
        "age": age.describe() if age else None,
        "lines": [_line(line) for line in lines],
        "images": order_images.manifest(order.pk),
        "comment_revision": comment.revision if comment else 0,
        "comment": comment.text if comment else "",
    }


def claim(actor, order, reading):
    """Bind the shown facts to the record and the account that saw them."""
    content = json.dumps(
        [actor.pk, signoffs.name_of(actor), order.pk, reading],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return salted_hmac("results.signout.shown", content, algorithm="sha256").hexdigest()


@dataclass(frozen=True, repr=False)
class _Checked:
    actor_id: int
    order_id: int
    password_hash: str
    checked_at: float
    shown: str
    token: object
    # The account's authenticator apps when it confirmed, and the authenticator whose code it gave
    # (None without an app).
    apps: frozenset = frozenset()
    authenticator: int | None = None


@sensitive_variables()
def confirm(actor, order_id, request):
    """Consume the password, and a code when the account has an authenticator app, on this
    request. Call before taking the accession lock."""
    require_reviewer(actor)
    require_pathologist(actor)
    if (
        request is None
        or request is not context.request
        or request.method != "POST"
        or request.user.pk != actor.pk
        or getattr(request, "_signout_attempted", False)
    ):
        raise PermissionDenied
    request._signout_attempted = True
    confirmation.mark_sensitive(request)
    state = confirmation.read(actor)
    password = request.POST.get(FIELD)
    code = (request.POST.get(CODE_FIELD) or "").strip()
    missing = {}
    if not password:
        missing[FIELD] = PASSWORD
    if state.app and not code:
        missing[CODE_FIELD] = CODE
    if missing:
        raise ValidationError(missing)
    if not ratelimit.consume(request, action="reauthenticate", user=actor):
        raise ValidationError({FIELD: LIMIT})
    # A password accepted elsewhere in this same request cannot stand for this attempt.
    request.__dict__.pop(confirmation.CHECKED, None)
    try:
        accepted = get_adapter(request).reauthenticate(actor, password)
    except ValidationError as exc:
        raise ValidationError({FIELD: exc.messages}) from exc
    checked = request.__dict__.pop(confirmation.CHECKED, None)
    if not accepted or not checked:
        raise ValidationError({FIELD: "Incorrect password."})
    authenticator = None
    if state.app:
        from accounts.forms import MFAReauthenticateForm

        # Checked, and the code marked used, as on Confirm it is you. The form is not saved, so
        # the session gets no confirmation that a later change could reuse.
        code_form = MFAReauthenticateForm(data={"code": code}, user=actor)
        if not code_form.is_valid():
            raise ValidationError(
                {
                    FIELD: AGAIN_WITH_CODE,
                    CODE_FIELD: code_form.errors.get("code") or ["Incorrect code."],
                }
            )
        code_form.authenticator.record_usage()
        authenticator = code_form.authenticator.pk
    # Keep only an opaque, single-use marker on the live request.
    token = request._narrative_approval = object()
    return _Checked(
        actor.pk,
        order_id,
        checked,
        monotonic(),
        request.POST.get("approval", ""),
        token,
        state.apps,
        authenticator,
    )


@sensitive_variables()
def hold_signer(current):
    """Before any order lock, keep the password and name stable through commit."""
    share_lock(type(current), [current.pk])
    current.refresh_from_db()
    require_reviewer(current)
    require_pathologist(current)


@sensitive_variables()
def verify(*, current, order, checked):
    """Consume a fresh one-request proof for this signer and order under lock."""
    require_reviewer(current)
    require_pathologist(current)
    request = context.request
    state = confirmation.read(current)
    if (
        not isinstance(checked, _Checked)
        or request is None
        or request.user.pk != current.pk
        or request.__dict__.pop("_narrative_approval", None) is not checked.token
        or checked.actor_id != current.pk
        or checked.order_id != order.pk
        or not 0 <= monotonic() - checked.checked_at < confirmation.window()
        or not current.has_usable_password()
        or not constant_time_compare(current.password, checked.password_hash)
        # The account's apps are the ones it confirmed with, and the code's authenticator stays.
        or state.apps != checked.apps
        or (checked.authenticator is not None and checked.authenticator not in state.authenticators)
    ):
        raise ValidationError({FIELD: PASSWORD})
    return request


@sensitive_variables()
def approve(*, current, order, comment, checked, at=None):
    """In the review transaction, after checking independence and the shown revisions."""
    request = verify(current=current, order=order, checked=checked)
    reading = facts(order, comment, order_results(order))
    if not constant_time_compare(checked.shown, claim(current, order, reading)):
        raise ValidationError(STALE)
    return signoffs.sign(
        signer=current,
        meaning=SignOffMeaning.APPROVED,
        record_type=order._meta.label_lower,
        record_id=order.pk,
        facts=reading,
        request_ref=getattr(request, "request_id", ""),
        signed_at=at,
    )
