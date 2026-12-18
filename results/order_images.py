"""Captioned images and other staff-only files on an order.

Every change follows result entry's locks, then holds the order's attachments in key
order. Adding, changing or withdrawing a file needs the acting person's entry
authorization for the order, read under its lock and kept in the audit event. A new
order revision makes any outstanding completion or review stale. The download service
still decides access to the original, including after withdrawal.
"""

import base64
import hashlib
from contextlib import contextmanager

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Case, When
from django.urls import reverse
from django.utils.crypto import constant_time_compare, salted_hmac

from accessions.order_models import OrderedTest, OrderStatus
from accounts.acting import holding
from accounts.roles import ROLES, has_role
from attachments import owners
from attachments.models import Attachment
from attachments.services import attach, may_withdraw, withdraw_attachment
from authorizations.permissions import require_evidence

from . import corrections, services
from .order_image_models import CAPTION_MAX, OrderFile, OrderFileRevision
from .order_image_rendering import MAX_FILES, MAX_SELECTED, rendition
from .permissions import can_enter

STALE = "The order or file changed. Check the current details before saving again."
CLOSED = "This file was withdrawn. Its history is kept."
NOT_IMAGE = "Only images can have a caption or appear in the report."
TOO_MANY = f"Choose at most {MAX_SELECTED} images for this accession's report."
_CHANGE = object()
_OWNER = OrderedTest._meta.label_lower


def register():
    owners.register(
        _OWNER,
        readable=lambda user: (
            OrderedTest.objects.all() if has_role(user, *ROLES) else OrderedTest.objects.none()
        ),
        attachable=lambda user, order: can_enter(user) and services.closure(order) is None,
        page_url=lambda order, user: reverse("results:order", args=[order.pk]),
        staff_only=True,
        change_key=_CHANGE,
    )


def claim(actor, order, action, revision=None):
    """Bind the page to its actor, operation, order, specimen and file."""
    facts = (
        actor.pk,
        action,
        order.pk,
        order.revision,
        order.accession.revision,
        order.specimen.revision,
        revision.file_id if revision else None,
        revision.pk if revision else None,
    )
    return salted_hmac("results.order_file.shown", str(facts), algorithm="sha256").hexdigest()


def current_files(**filters):
    latest = (
        OrderFileRevision.objects.filter(**filters)
        .order_by("file_id", "-number")
        .distinct("file_id")
        .values("pk")
    )
    return OrderFileRevision.objects.filter(pk__in=latest).order_by("file_id")


def lock_files(order):
    """After the order, before reading the image set for a change or review."""
    list(
        Attachment.objects.select_for_update()
        .filter(owner_type=_OWNER, owner_id=str(order.pk))
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def needs_reason(order):
    return order.status == OrderStatus.COMPLETE or bool(corrections.correction_of(order))


@contextmanager
def _change(actor, order_id, shown, action, file_id=None):
    services._held(actor)
    order_id = services._key(order_id, "order", OrderedTest)
    with transaction.atomic(), holding(actor) as current:
        services._held(current)
        if action == "withdraw" and not may_withdraw(current):
            raise PermissionDenied
        services._require_read_committed()
        order = services._locked_order(order_id)
        # Role alone is not enough, for a withdrawal either. _record audits these ids.
        order.authorization = require_evidence(current, order, "entry")
        lock_files(order)
        previous = None
        if action != "add":
            file_id = services._whole(file_id, "file")
            previous = (
                current_files(file__order=order, file_id=file_id)
                .select_related("file__attachment")
                .defer("file__rendition")
                .first()
            )
            if previous is None or previous.file.attachment.owner_id != str(order.pk):
                raise ValidationError(STALE)
            if previous.withdrawn:
                raise ValidationError(CLOSED)
        if not isinstance(shown, str) or not constant_time_compare(
            shown, claim(current, order, action, previous)
        ):
            raise ValidationError(STALE)
        yield current, order, previous


def _record(actor, order, file, previous, caption, selected, reason, *, withdrawn=False):
    errors = {}
    caption = services._optional_text(caption, "caption", errors)
    reason = services._optional_text(reason, "reason", errors)
    if type(selected) is not bool:
        raise ValidationError("Choose whether this image is for the report.")
    if file.is_image:
        if not caption or len(caption) > CAPTION_MAX or len(caption.splitlines()) != 1:
            errors["caption"] = f"Give a caption on one line, up to {CAPTION_MAX} characters."
    elif caption or selected:
        errors["caption"] = NOT_IMAGE
    if not reason and (previous or needs_reason(order)):
        errors["reason"] = "Give a reason for this change."
    if errors:
        raise ValidationError(errors)
    if previous and not withdrawn and (caption, selected) == (previous.caption, previous.selected):
        raise ValidationError("Change the caption or the report choice before saving.")
    if selected and (previous is None or not previous.selected):
        active = current_files(file__order__accession=order.accession).filter(selected=True)
        if active.exclude(file__order__status=OrderStatus.CANCELLED).count() >= MAX_SELECTED:
            raise ValidationError({"selected": TOO_MANY})
    revision = OrderFileRevision.objects.create(
        file=file,
        number=previous.number + 1 if previous else 1,
        order_revision=order.revision + 1,
        caption=caption,
        selected=selected,
        withdrawn=withdrawn,
        changed_by=actor,
        reason=reason,
    )
    if order.status == OrderStatus.COMPLETE:
        correction = corrections.correction_of(order)
        if correction and not correction.changed:
            raise ValidationError(corrections.UNCHANGED)
    services._move_status(
        order,
        order.status,
        actor=actor,
        action="orderedtest.file_withdrawn"
        if withdrawn
        else "orderedtest.image_changed"
        if previous
        else "orderedtest.file_added",
        cause=f"File on {order.test_code} updated",
        more={
            "file": file.pk,
            "file_revision": revision.pk,
            "selected": selected,
            **order.authorization,
        },
    )
    return revision


def add_file(*, actor, order_id, shown, upload, caption="", selected=False, reason=""):
    """Store one inspected upload and its first revision with the order change."""
    with _change(actor, order_id, shown, "add") as (current, order, _):
        if order.order_files.filter(attachment__withdrawn_at__isnull=True).count() >= MAX_FILES:
            raise ValidationError(f"An order can have up to {MAX_FILES} current files.")
        (attachment,) = attach(actor=current, owner=order, files=[upload], change_key=_CHANGE)
        file = OrderFile.objects.create(
            order=order, attachment=attachment, **rendition(attachment, bytes(attachment.blob.data))
        )
        return _record(current, order, file, None, caption, selected, reason)


def change_image(*, actor, order_id, shown, file_id, caption, selected, reason):
    with _change(actor, order_id, shown, "change", file_id) as (current, order, previous):
        if not previous.file.is_image:
            raise ValidationError(NOT_IMAGE)
        return _record(current, order, previous.file, previous, caption, selected, reason)


def withdraw_file(*, actor, order_id, shown, file_id, reason):
    with _change(actor, order_id, shown, "withdraw", file_id) as (current, order, previous):
        revision = _record(
            current, order, previous.file, previous, previous.caption, False, reason, withdrawn=True
        )
        withdraw_attachment(
            actor=current,
            attachment_id=previous.file_id,
            reason=revision.reason,
            change_key=_CHANGE,
        )
        return revision


def _manifest_entry(row):
    return {
        "file": row.file_id,
        "revision": row.pk,
        "caption": row.caption,
        "source_sha256": row.file.attachment.sha256,
        "sha256": row.file.sha256,
    }


def manifest(order_id):
    """In upload order. Both an ordinary acceptance and a sign-off pin these facts."""
    selected = current_files(file__order_id=order_id).filter(selected=True)
    return [
        _manifest_entry(row)
        for row in selected.select_related("file__attachment").defer("file__rendition")
    ]


def print_identity(entries):
    """What a change to the public copy must change. An edit undone does not count."""
    return [(item["caption"], item["sha256"]) for item in entries or ()]


def _picture(row, rendition_bytes=None):
    data = bytes(row.file.rendition if rendition_bytes is None else rendition_bytes)
    if hashlib.sha256(data).hexdigest() != row.file.sha256:
        raise ValidationError("An image does not match its recorded checksum.")
    return {
        "caption": row.caption,
        "sha256": row.file.sha256,
        "jpeg": base64.b64encode(data).decode("ascii"),
        "width": row.file.width,
        "height": row.file.height,
    }


def approved_images(reviews):
    """Read only the immutable revisions pinned by these accepting reviews.

    Never look up an original for report rendering. Pending and cancelled orders
    contribute no review, and a withdrawn file cannot appear on a new release.
    """
    ids = [item["revision"] for review in reviews.values() for item in review.image_manifest or ()]
    if not ids:
        return {}
    if len(ids) > MAX_SELECTED:
        raise ValidationError(TOO_MANY)
    found = (
        OrderFileRevision.objects.filter(
            pk__in=ids,
            selected=True,
            file__order_id__in=reviews,
            file__attachment__withdrawn_at__isnull=True,
        )
        .select_related("file__attachment")
        .in_bulk()
    )
    images = {}
    for order_id, review in reviews.items():
        for item in review.image_manifest or ():
            row = found.get(item["revision"])
            if row is None or row.file.order_id != order_id or item != _manifest_entry(row):
                raise ValidationError("An image no longer matches the review.")
            images.setdefault(order_id, []).append(_picture(row))
    return images


def review_pictures(order):
    selected = current_files(file__order=order).filter(selected=True)
    return [_picture(row) for row in selected.select_related("file")]


def staff_files(order):
    """For a staff page drawn in one reading. No withdrawn preview or original bytes."""
    files = (
        current_files(file__order=order)
        .select_related("file__attachment")
        .defer("file__rendition")
        .annotate(preview=Case(When(withdrawn=False, then="file__rendition")))
    )
    return [
        {
            "revision": row,
            "attachment": row.file.attachment,
            "picture": _picture(row, row.preview) if row.preview is not None else None,
        }
        for row in files
    ]
