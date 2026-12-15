"""Invented closure dates and business-day targets for the demonstration laboratory."""

from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from accessions.days import laboratory_today
from accounts.models import User
from catalog.demo_catalog import REASON as CATALOG_SEED_REASON
from catalog.demo_catalog import SEED_ACTOR
from catalog.models import Test
from core import demo
from core.models import AuditEvent, Lab

from .models import Holiday, Target
from .services import save_holiday, save_target

# Test codes and numbers of business days. The catalog's narrative is never interpreted.
DEMO_TARGETS = (("CHEM", 1), ("CBC", 1), ("BVDV-PCR", 3))
# Dates are measured in weeks before the Monday of the current laboratory week.
DEMO_HOLIDAYS = ((3, "Example laboratory maintenance day"), (6, "Example training closure"))
REASON = "Demonstration seed"


def seed_setup(ctx):
    """Real and demonstration laboratories both start with a Monday to Friday workweek."""


def _add(service, **values):
    try:
        with transaction.atomic():
            service(is_demo=True, reason=REASON, **values)
    except PermissionDenied, ValidationError, IntegrityError:
        return False
    return True


def seed_records(ctx):
    """Seed each unconfigured list once. Respect edits and retirements on later runs.

    A target can change an order's due day. Only demonstration tests qualify, including on an
    upgraded demonstration where the catalog seed ran in an earlier release.
    """
    add_holidays = not Holiday.objects.exists()
    add_targets = not Target.objects.exists()
    if not (add_holidays or add_targets):
        return
    if not demo.is_sealed(Lab.objects.get(pk=1)):
        return
    actor = User.objects.get(username=SEED_ACTOR)
    skipped = 0
    if add_holidays:
        today = laboratory_today()
        monday = today - timedelta(days=today.weekday())
        for weeks, name in DEMO_HOLIDAYS:
            if not _add(save_holiday, actor=actor, day=monday - timedelta(weeks=weeks), name=name):
                skipped += 1
    if add_targets:
        seeded_ids = set(
            AuditEvent.objects.filter(
                object_type="catalog.test",
                action="test.created",
                actor=actor,
                reason=CATALOG_SEED_REASON,
            ).values_list("object_id", flat=True)
        )
        eligible = {
            code
            for code, pk in Test.objects.filter(
                code__in=[code for code, _ in DEMO_TARGETS], is_active=True
            ).values_list("code", "pk")
            if str(pk) in seeded_ids
        }
        for code, days in DEMO_TARGETS:
            if code not in eligible or not _add(
                save_target, actor=actor, test_code=code, business_days=days, expected_revision=0
            ):
                skipped += 1
    if skipped and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {skipped} demonstration turnaround "
            f"example{'s' if skipped != 1 else ''} because the laboratory's records differ."
        )
