"""The kinds of record files can be attached to, and who may read and attach them.

A feature app registers each model whose records carry files, once, from its AppConfig.ready():

    owners.register(
        "submissions.submission",
        readable=staff_or_portal_submissions,   # (user) -> queryset of the records it may open
        attachable=may_add_files,               # (user, record) -> bool
        page_url=submission_page,               # (record, user) -> the record's page
    )

`readable` is the one decision of who may download a file: the same selector the record's own
pages use, for staff and client portal accounts alike, so a file is out of reach exactly when its
record is. A withdrawn file never reaches a portal account, and among staff only a supervisor
(attachments.services.may_withdraw) downloads it.
"""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class OwnerKind:
    label: str
    readable: Callable
    attachable: Callable
    page_url: Callable
    staff_only: bool = False
    change_key: object = None


OWNERS = {}


def register(label, *, readable, attachable, page_url, staff_only=False, change_key=None):
    """Register `label` (a model label in lower case, "app.model") as a kind of record that carries
    files. Registering the same label again replaces it (tests do). A feature that needs
    its own locks, claims or history on every write supplies a private change_key and
    passes it only from that service. Ordinary upload and withdrawal then refuse it."""
    OWNERS[label] = OwnerKind(label, readable, attachable, page_url, staff_only, change_key)


def unregister(label):
    OWNERS.pop(label, None)


def kind_of(label):
    """The registered kind for `label`, or LookupError."""
    try:
        return OWNERS[label]
    except KeyError as error:
        raise LookupError(f"No attachment owner {label!r} is registered.") from error


def label_of(record):
    return record._meta.label_lower
