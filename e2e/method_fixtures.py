"""Records the method register's browser files share: a small PNG, and the seeded methods' pages
(one approved method, the development method and an evidence record with a file) the sweeps and
the journey open. Fixture data goes through the domain services."""

import io
from dataclasses import dataclass

from PIL import Image


def png_bytes(size=(64, 48), colour=(20, 90, 140)) -> bytes:
    """A small valid PNG, made here."""
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="PNG")
    return buffer.getvalue()


@dataclass(frozen=True)
class MethodPages:
    approved: int  # the CBC's approved method
    development: int  # the histopathology method, in development
    evidence: int  # an evidence record of the development method, with one file
    file: int  # that file's attachment


def seeded_method_pages() -> MethodPages:
    """Find the demonstration's approved and development methods, and add to the development one an
    evidence record with a file (the demonstration's evidence has none), as the supervisor."""
    from accounts.models import User
    from attachments.inspection import inspect_bytes
    from attachments.models import Attachment
    from catalog.intervals import today
    from catalog.method_files import LABEL
    from catalog.method_models import Method
    from catalog.methods import record_evidence

    approved = Method.objects.get(test__code="CBC", status="approved")
    development = Method.objects.get(test__code="HISTO-1", status="development")
    evidence = record_evidence(
        actor=User.objects.get(username="demo_supervisor"),
        method_id=development.pk,
        expected_revision=development.revision,
        kind="verification",
        title="E2E synthetic report with a file",
        report_ref="E2E-RPT-1",
        completed_on=today(),
        statement="Synthetic: a small file kept with the evidence.",
        files=[inspect_bytes("e2e-report.png", png_bytes())],
    )
    stored = Attachment.objects.get(owner_type=LABEL, owner_id=str(evidence.pk))
    return MethodPages(
        approved=approved.pk,
        development=development.pk,
        evidence=evidence.pk,
        file=stored.pk,
    )
