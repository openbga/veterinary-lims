"""A snippet is personal text. Inserting a copy into a draft gives it no link to later edits."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef

from accounts.acting import holding
from accounts.roles import require_role
from core.audit import record_event

from .narrative import normalize
from .narrative_models import NarrativeSnippet
from .services import _require_read_committed

STALE = "This snippet has changed or been retired. Open My snippets and check it again."


def _require_pathologist(user):
    if not isinstance(user, get_user_model()):
        raise PermissionDenied
    require_role(user, "pathologist")


def versions(reader):
    _require_pathologist(reader)
    return NarrativeSnippet.objects.filter(owner=reader)


def personal_snippets(reader):
    """Current versions, including retired snippets on the owner's list."""
    rows = versions(reader)
    later = rows.filter(series=OuterRef("series"), number__gt=OuterRef("number"))
    return rows.exclude(Exists(later))


@transaction.atomic
def save_snippet(*, actor, title="", text="", previous_id=None, reason="", retire=False):
    """The previous version's id is the edit claim. Lock it and check for a newer one."""
    _require_pathologist(actor)
    if type(retire) is not bool or (previous_id is not None and type(previous_id) is not int):
        raise ValidationError(STALE)
    with holding(actor) as current:
        _require_pathologist(current)
        _require_read_committed()
        action = "created"
        fields = {}
        reason = normalize(reason)
        if previous_id is not None:
            rows = versions(current)
            previous = rows.select_for_update().filter(pk=previous_id).first()
            if previous is None:
                raise PermissionDenied
            if (
                previous.retired
                or rows.filter(series=previous.series, number__gt=previous.number).exists()
            ):
                raise ValidationError(STALE)
            if not reason:
                raise ValidationError({"reason": "Say why the snippet is changing."})
            fields.update(series=previous.series, number=previous.number + 1)
            action = "retired" if retire else "changed"
            if retire:
                title, text = previous.title, previous.text
        elif retire or reason:
            raise ValidationError("Only an existing snippet can be changed or retired.")
        title, text = normalize(title), normalize(text)
        if not title or len(title) > 80 or len(title.splitlines()) != 1:
            raise ValidationError({"title": "Enter a title on one line of up to 80 characters."})
        if not text:
            raise ValidationError({"text": "Enter the text to insert."})
        if previous_id and not retire and (title, text) == (previous.title, previous.text):
            raise ValidationError("Change the title or text before saving.")
        saved = NarrativeSnippet.objects.create(
            **fields, owner=current, title=title, text=text, retired=retire, reason=reason
        )
        record_event(
            actor=current,
            obj=saved,
            action=f"narrativesnippet.{action}",
            after={"number": saved.number, "previous": previous_id},
        )
        return saved
