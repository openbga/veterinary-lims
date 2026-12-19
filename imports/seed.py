"""One demonstration mapping, in a seed run that received the demonstration accessions (a fresh or
reset demonstration, never a reseed of an existing one): the demonstration run's test read from a
wide plate-reader export, the well in a column named Well and each line in a column headed with
its code. Saved through the audited service by the demonstration supervisor. A seed run on a
schema that is not fully migrated records nothing."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts.models import User
from runs.models import Run
from runs.seed import _fully_migrated

from .models import DecimalMark, Identifies, Mapping, Separator, Shape
from .services import mappable_components, save_mapping


def seed_setup(ctx):
    """Mappings need no configuration."""


def seed_records(ctx):
    if not ctx.created.get("accessions") or not _fully_migrated():
        return
    if Mapping.objects.exists():
        return
    supervisor = User.objects.filter(username="demo_supervisor").first()
    run = Run.objects.select_related("test__current_revision").order_by("pk").first()
    if supervisor is None or run is None:
        return
    lines = {c.component_id: c.code for c in mappable_components(run.test)}
    if not lines:
        return
    try:
        with transaction.atomic():
            save_mapping(
                actor=supervisor,
                test_id=run.test_id,
                expected_version=0,
                separator=Separator.COMMA,
                decimal_mark=DecimalMark.POINT,
                header_row=1,
                identifier_column="Well",
                identifies=Identifies.PLACE,
                shape=Shape.WIDE,
                lines=lines,
            )
    except PermissionDenied, ValidationError:
        if ctx.stdout is not None:
            ctx.stdout.write("The demonstration result file mapping could not be recorded.")
