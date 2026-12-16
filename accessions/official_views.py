"""Receiver-only additions and corrections to the accession's paperwork."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core import access
from core.concurrency import one_reading, reading_account
from core.ids import whole_number
from core.models import AccessKind

from .models import Accession
from .official import DETAIL_FIELDS, eligible_tests, record_official_form
from .official_forms import LaterForm, choice
from .official_models import OfficialDeclaration
from .order_views import _call
from .permissions import require_receiver
from .selectors import accession_subjects
from .services import CANCELLED


def official_panel(accession, *, receiver):
    """Read under the accession page's staff authorization and snapshot."""
    entries = (
        OfficialDeclaration.objects.filter(subject__accession=accession)
        .select_related("subject__animal", "test_revision", "test", "recorded_by")
        .annotate(replaced=Exists(OfficialDeclaration.objects.filter(previous_id=OuterRef("pk"))))
        .order_by("subject__sequence", "test__code", "-number")
    )
    if not receiver:
        entries = entries.defer(
            "reason",
            "home_premises",
            "accreditation",
            "accession_facts",
            "animal_identifier",
            "description",
            "markings",
            "no_markings",
        )
    entries = list(entries)
    offered = (
        set(eligible_tests().values_list("pk", flat=True))
        if receiver and not accession.is_cancelled
        else set()
    )
    for entry in entries:
        entry.can_correct = entry.test_id in offered and not entry.replaced
    return {"declarations": entries, "can_record_form": bool(offered)}


def _form(request, accession, previous):
    tests = eligible_tests()
    subjects = accession_subjects(accession).filter(animal_id__isnull=False)
    initial = {"expected_revision": accession.revision}
    if previous:
        tests = tests.filter(pk=previous.test_id)
        subjects = subjects.filter(pk=previous.subject_id)
        initial.update({key: getattr(previous, key) for key in DETAIL_FIELDS})
        initial.update(
            subject=previous.subject_id, test=f"{previous.test_id}.{previous.test_revision.number}"
        )
    tests = list(tests)
    if len(tests) == 1 and not previous:
        initial["test"] = choice(tests[0])
    form = LaterForm(
        request.POST if request.method == "POST" else None,
        initial=initial,
        subjects=[(str(item.pk), str(item.animal)) for item in subjects],
        tests=tests,
    )
    form.available = bool(tests and subjects)
    return form


@transaction.non_atomic_requests
@login_required
def official_form(request, pk):
    with one_reading():
        require_receiver(reading_account(request))
        accession = get_object_or_404(Accession, pk=pk)
        url = reverse("accessions:detail", args=[pk])
        if accession.is_cancelled:
            messages.error(request, CANCELLED)
            return redirect(url)
        previous = None
        if "replace" in request.GET:
            previous = get_object_or_404(
                OfficialDeclaration.objects.select_related("test_revision"),
                subject__accession=accession,
                pk=whole_number(request.GET.get("replace")),
            )
        form = _form(request, accession, previous)
    if form.is_bound and form.is_valid():
        saved = _call(
            form,
            record_official_form,
            actor=request.user,
            accession_id=pk,
            previous_id=previous.pk if previous else None,
            **form.values(),
        )
        if saved is not None:
            messages.success(request, "Official form recorded for future orders.")
            return redirect(url)
    title = "Correct form" if previous else "Record official form"
    access.note(request, AccessKind.RECORD, target=previous or accession)
    with transaction.atomic():
        return render(
            request,
            "accessions/official_form.html",
            {
                "page_title": title,
                "submit_label": title,
                "form": form,
                "accession": accession,
                "keep": "official-correct" if previous else "official-record",
                "keep_id": previous.pk if previous else pk,
                "cancel_url": url,
                "crumbs": [
                    ("Accessions", reverse("accessions:list")),
                    (accession.number, url),
                    (title, None),
                ],
            },
        )
