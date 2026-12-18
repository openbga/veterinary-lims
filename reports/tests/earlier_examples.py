"""Opt-in synthetic repeat submission for a local copy of the standard demo."""

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.services import receive_accession
from accounts.models import User
from reports import seed
from results import seed as result_seed
from results.services import complete_order, save_results

REFERENCE = "CAH-8904-REPEAT"


@transaction.atomic
def repeat_submission():
    """A separate example leaves the original orders, releases and seed counts alone."""
    original = Accession.objects.get(client_reference="CAH-8904", submitter__account_number="EXCAH")
    if not original.specimens.filter(is_demonstration=True).exists():
        raise ValueError("Use the synthetic report demonstration.")
    animal = original.subjects.get().animal
    current = Accession.objects.filter(
        client_reference=REFERENCE, submitter_id=original.submitter_id, subjects__animal=animal
    ).first()
    if current and not current.specimens.filter(is_demonstration=True).exists():
        raise ValueError("Use the synthetic report demonstration.")
    if current is None:
        desk = User.objects.get(username=seed.DESK)
        entrant = User.objects.get(username=seed.ENTRANT)
        reviewer = User.objects.get(username=seed.PATHOLOGIST)
        received = timezone.now().replace(second=0, microsecond=0)
        current = receive_accession(
            actor=desk,
            submitter_id=original.submitter_id,
            submitter_site=original.submitter_site,
            animals=[animal],
            client_reference=REFERENCE,
            route="courier",
            collected_on=laboratory_date(received),
            received_at=received,
        )
        first, second, _third = [
            seed._order(desk, seed._specimen(entrant, current, "SERUM"), "BILE-ACIDS")
            for _ in range(3)
        ]
        seed._finish(first, seed.BILE_ACIDS, entrant, reviewer)
        lines, shown = result_seed._lines(second, seed.BILE_ACIDS)
        save_results(
            actor=entrant,
            order_id=second.pk,
            expected_revision=second.revision,
            lines=lines,
            shown=shown,
            demo=True,
        )
        second.refresh_from_db()
        complete_order(actor=entrant, order_id=second.pk, expected_revision=second.revision)
    _first, second, third = OrderedTest.objects.filter(accession=current).order_by("pk")
    return {
        "animal": reverse("animal:detail", args=[animal.pk]),
        "entry": reverse("results:enter", args=[third.pk]),
        "review": reverse("results:review", args=[second.pk]),
        "release": reverse("reports:release", args=[current.pk]),
        "report": original.report_versions.order_by("-number").first().code,
    }
