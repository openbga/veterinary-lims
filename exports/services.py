"""Administrator configuration, transactional capture and reasoned resends.

A release already holds its actor and accession. A resend holds the administrator,
then the dispatch and its accession. Both next take the target directory lock shared,
so a target revision is committed either before the reading or after it. Configuration
changes take that lock exclusively. The release alone goes on to hold the buckets of
all code map keys in one call. No lock on a live catalog record is needed.
"""

import hashlib
import json

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from accessions.days import laboratory_date
from accessions.models import Accession
from accessions.specimen_models import Specimen
from accounts.acting import hold_actor
from accounts.roles import require_role
from core.audit import record_event
from core.concurrency import check_original_state
from core.preferences import WRITABLE_ISOLATION
from core.seeding import demonstration
from jobs.locks import share_lock
from reports import report_data
from reports.models import ReportVersion
from terminology.local_codes import local_code
from terminology.models import LocalKind
from terminology.selectors import codes_for
from terminology.services import hold_keys, system_name

from .models import Dispatch, Export, State, StopReason, Target
from .selectors import current_targets

STALE = "The record changed. Reload and review the current details before saving again."
WAITING = "Wait for this dispatch to finish before resending."
RESENT = "A resend already follows this dispatch. Open the latest dispatch to resend again."
REASON = "Give a reason for this change."


def require_admin(actor):
    if actor is None:
        raise PermissionDenied
    require_role(actor, "admin")


def require_read_committed():
    """Reject a stale snapshot before locking work or recording a job outcome."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Export changes require READ COMMITTED isolation.")


def _held_admin(actor):
    require_admin(actor)
    require_read_committed()
    current = hold_actor(actor)
    require_admin(current)
    return current


def _hold_targets(*, change=False, nowait=False):
    """Lock before reading even an empty target list, including a concurrent first setup."""
    if not connection.in_atomic_block:
        raise RuntimeError("Hold export targets within the change's transaction.")
    with connection.cursor() as cursor:
        mode = "SHARE ROW EXCLUSIVE" if change else "SHARE"
        cursor.execute(f"LOCK TABLE exports_target IN {mode} MODE{' NOWAIT' if nowait else ''}")


def _reason(value):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError({"reason": REASON})
    return value.strip()


def _target_state(target):
    return {
        "code": target.code,
        "revision": target.revision,
        "enabled": target.enabled,
        "system": target.system,
    }


def _save_target(actor, code, system, enabled, *, previous=None, reason=""):
    if type(enabled) is not bool:
        raise ValidationError({"enabled": "Choose whether to enable this target."})
    target = Target(
        code=code,
        revision=previous.revision + 1 if previous else 1,
        system=system_name(system),
        enabled=enabled,
        created_by=actor,
    )
    target.full_clean(validate_constraints=False)
    if previous and (previous.enabled, previous.system) == (target.enabled, target.system):
        raise ValidationError("Change the code system or whether the target is enabled.")
    target.save()
    record_event(
        actor=actor,
        action="export.target_revised" if previous else "export.target_created",
        obj=target,
        before=_target_state(previous) if previous else {},
        after=_target_state(target),
        reason=reason,
    )
    return target


@transaction.atomic
def create_target(*, actor, code, system, enabled=False):
    current = _held_admin(actor)
    if not isinstance(code, str) or not code.isascii():
        raise ValidationError({"code": "Use letters A to Z, digits, hyphens and underscores."})
    code = code.strip().upper()
    _hold_targets(change=True)
    if Target.objects.filter(code=code).exists():
        raise ValidationError({"code": "Another export target already uses this code."})
    return _save_target(current, code, system, enabled)


@transaction.atomic
def revise_target(*, actor, pk, system, enabled, reason, original_state):
    current = _held_admin(actor)
    _hold_targets(change=True)
    previous = current_targets().filter(pk=pk).first()
    if not previous or not original_state:
        raise ValidationError(STALE)
    check_original_state(previous, original_state)
    return _save_target(
        current, previous.code, system, enabled, previous=previous, reason=_reason(reason)
    )


def _keys(data):
    """Only stable codes actually present in the projection. A species name, a result
    label, a specimen identifier and a printed unit are not terminology keys.
    """
    keys = set()
    for specimen in data["specimens"]:
        for test in specimen["tests"]:
            keys.add((LocalKind.TEST, local_code(LocalKind.TEST, test["code"])))
            for line in test.get("lines", []):
                code = local_code(LocalKind.COMPONENT, line["code"], within=test["code"])
                keys.add((LocalKind.COMPONENT, code))
    return sorted(keys)


def _map_snapshot(target, day, keys, mappings):
    rows = []
    for kind, code in keys:
        found = mappings.get((kind, code))
        mapping = None
        if found:
            mapping = {
                "id": found.pk,
                "revision": found.revision,
                "code": found.code,
                "display": found.display,
                "system_release": found.system_release,
                "demonstration": found.is_demo,
            }
        rows.append({"kind": kind, "local_code": code, "mapping": mapping})
    return report_data.json_bytes(
        {
            "target": target.code,
            "revision": target.revision,
            "system": target.system,
            "day": day.isoformat(),
            "codes": rows,
        }
    )


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verified(export):
    return (
        len(export.payload) == export.size
        and digest(export.payload) == export.sha256
        and digest(export.maps) == export.maps_sha256
    )


def _demonstration(version):
    return (
        demonstration()
        or Specimen.objects.filter(
            accession_id=version.accession_id, is_demonstration=True
        ).exists()
    )


def record_release(version):
    """Registered in reports.services.RELEASED. Only this release can create its originals.
    The database checks that the version and export were inserted together.
    """
    if not connection.in_atomic_block:
        raise RuntimeError("Record exports inside the report release transaction.")
    if _demonstration(version):
        return
    require_read_committed()
    _hold_targets()
    targets = list(current_targets().filter(enabled=True).annotate(system_key=Lower("system")))
    if not targets or Export.objects.filter(version=version).exists():
        return
    data = report_data.project(json.loads(version.content), json.loads(version.release))
    if any(
        line["demo"]
        for specimen in data["specimens"]
        for test in specimen["tests"]
        for line in test.get("lines", [])
    ):
        return
    payload = report_data.json_bytes(data)
    checksum = digest(payload)
    keys = _keys(data)
    day = laboratory_date(version.released_at)
    systems = {target.system_key: target.system for target in targets}
    hold_keys((kind, code, name) for name in systems.values() for kind, code in keys)
    mappings = {key: codes_for(keys, system=name, on=day) for key, name in systems.items()}
    for target in targets:
        maps = _map_snapshot(target, day, keys, mappings[target.system_key])
        export = Export.objects.create(
            version=version,
            target=target,
            schema=data["schema"],
            payload=payload,
            size=len(payload),
            sha256=checksum,
            maps=maps,
            maps_sha256=digest(maps),
        )
        _queue(version.released_by, export)


def _queue(actor, export, *, previous=None, reason=""):
    now = timezone.now()
    dispatch = Dispatch.objects.create(
        export=export,
        previous=previous,
        requested_by=actor,
        requested_at=now,
        next_attempt_at=now,
        reason=reason,
    )
    record_event(
        actor=actor,
        action="export.resent" if previous else "export.queued",
        obj=dispatch,
        after={
            "export": export.pk,
            "version": export.version_id,
            "report": export.version.code,
            "target": export.target.code,
            "revision": export.target.revision,
            "kind": export.kind,
            "schema": export.schema,
            "size": export.size,
            "sha256": export.sha256,
            "maps_sha256": export.maps_sha256,
            "previous": dispatch.previous_id,
            "status": dispatch.status,
            "next_attempt_at": now.isoformat(),
        },
        reason=reason,
    )
    return dispatch


def hold_source(export, *, nowait=False):
    """Read the version's continued eligibility under the same locks as a release."""
    share_lock(Accession, [export.version.accession_id], nowait=nowait)
    _hold_targets(nowait=nowait)


def unavailable(export):
    if _demonstration(export.version):
        return StopReason.DEMONSTRATION
    target = current_targets().get(code=export.target.code)
    if not target.enabled:
        return StopReason.DISABLED
    if target.pk != export.target_id:
        return StopReason.REVISED
    if not verified(export):
        return StopReason.INTEGRITY
    return None


def resend_refusal(dispatch):
    if dispatch.status == State.WAITING:
        return WAITING
    if dispatch.status == State.STOPPED:
        return dispatch.get_stopped_display()
    if Dispatch.objects.filter(previous=dispatch).exists():
        return RESENT
    stopped = unavailable(dispatch.export)
    return stopped.label if stopped else ""


def resend_token(actor, dispatch, latest_id):
    """Bind confirmation to this administrator, exact dispatch, files and replacement."""
    export = dispatch.export
    shown = [
        actor.pk,
        dispatch.pk,
        dispatch.status,
        export.target_id,
        export.sha256,
        export.maps_sha256,
        latest_id,
    ]
    return salted_hmac("exports.resend", json.dumps(shown), algorithm="sha256").hexdigest()


@transaction.atomic
def resend(*, actor, pk, reason, shown):
    current = _held_admin(actor)
    dispatch = (
        Dispatch.objects.select_for_update(of=("self",))
        .select_related("export__target", "export__version")
        .defer("export__version__pdf", "export__version__content", "export__version__release")
        .get(pk=pk)
    )
    export = dispatch.export
    hold_source(export)
    latest = ReportVersion.objects.filter(accession_id=export.version.accession_id).latest("number")
    if not constant_time_compare(shown, resend_token(current, dispatch, latest.pk)):
        raise ValidationError(STALE)
    if refusal := resend_refusal(dispatch):
        raise ValidationError(refusal)
    return _queue(current, export, previous=dispatch, reason=_reason(reason))
