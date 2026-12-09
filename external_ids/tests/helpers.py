"""Shared helpers of the external identifier tests: pairs of records of each kind, raw SQL writes
that skip external_ids.services, and the audit events of an object."""

from django.db import connection

from accessions.specimens import add_specimen
from core.models import AuditEvent

KINDS = ("accession", "animal", "specimen")


def new_specimen(accession, serum, actor):
    """An accepted specimen on the accession's animal."""
    return add_specimen(
        actor=actor,
        accession_id=accession.pk,
        subject=accession.subjects.get().pk,
        specimen_type=serum.pk,
        type_shown=serum.name,
        coolant_state="cold",
        decision="accepted",
    )


def two_records(kind, *, receive, rex, cow, serum, cs):
    """Two records of `kind` (specimens on two accessions)."""
    if kind == "animal":
        return rex, cow
    first, second = receive(animals=[rex]), receive(animals=[rex])
    if kind == "accession":
        return first, second
    return new_specimen(first, serum, cs), new_specimen(second, serum, cs)


def accession_of(record):
    return getattr(record, "accession", record)


def events(obj):
    """The audit events of one object, oldest first."""
    return list(
        AuditEvent.objects.filter(
            object_type=obj._meta.label_lower, object_id=str(obj.pk)
        ).order_by("occurred_at", "id")
    )


def event_count(prefix="external"):
    return AuditEvent.objects.filter(object_type__startswith=prefix).count()


def run(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


INSERT_IDENTIFIER = """
INSERT INTO external_ids_externalidentifier (
    system_id, kind, accession_id, animal_id, specimen_id, value, key, created_by_id,
    created_at, ended_at, ended_by_id, end_reason, revision
) VALUES (%(system)s, %(kind)s, %(accession)s, %(animal)s, %(specimen)s, %(value)s, %(key)s,
    %(user)s, now(), %(ended_at)s, %(ended_by)s, %(end_reason)s, 1)
RETURNING id
"""


def insert_identifier(
    system,
    user,
    *,
    kind=None,
    accession=None,
    animal=None,
    specimen=None,
    value="V-1",
    key=None,
    ended=False,
    end_reason=None,
):
    """A raw INSERT of an identifier: the record named by the keyword that is given, its kind
    from that keyword unless `kind` says otherwise. Returns the new id."""
    if kind is None:
        kind = "accession" if accession else "animal" if animal else "specimen"
    given = {"accession": accession, "animal": animal, "specimen": specimen}
    with connection.cursor() as cursor:
        cursor.execute("SELECT now()" if ended else "SELECT NULL::timestamptz")
        ended_at = cursor.fetchone()[0]
        cursor.execute(
            INSERT_IDENTIFIER,
            {
                "system": system.pk,
                "kind": kind,
                **{name: getattr(record, "pk", None) for name, record in given.items()},
                "value": value,
                "key": value.lower() if key is None else key,
                "user": user.pk,
                "ended_at": ended_at,
                "ended_by": user.pk if ended else None,
                "end_reason": ("Ended" if end_reason is None else end_reason) if ended else "",
            },
        )
        return cursor.fetchone()[0]
