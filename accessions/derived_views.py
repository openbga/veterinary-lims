"""Staff preparation forms. The form, its signed choices and any recovered typing are
drawn in one reading. Writes take their own transaction and recheck the submitted claims."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.concurrency import one_reading, reading_account

from .derived import add_derived_specimen, correct_derived_specimen
from .derived_forms import DerivedSpecimenForm
from .specimen_models import Specimen
from .specimen_permissions import require_specimen_corrector, require_specimen_recorder
from .specimen_views import _accession_url, _call
from .specimens import CANCELLED


@transaction.non_atomic_requests
@login_required
def derived_form(request, pk, correcting=False):
    authorize = require_specimen_corrector if correcting else require_specimen_recorder
    authorize(request.user)
    form = DerivedSpecimenForm(
        request.POST if request.method == "POST" else None, pk=pk, correcting=correcting
    )
    if form.is_bound and form.is_valid():
        service = correct_derived_specimen if correcting else add_derived_specimen
        saved = _call(form, service, actor=request.user, **form.values())
        if saved is not None:
            verb = "corrected" if correcting else "recorded"
            messages.success(request, f"Derived specimen {saved.display_code} {verb}.")
            return redirect("accessions:specimen-detail", pk=saved.pk)
    with one_reading():
        authorize(reading_account(request))
        records = Specimen.objects.select_related("accession", "subject__animal", "parent")
        if correcting:
            records = records.filter(parent__isnull=False)
        record = get_object_or_404(records, pk=pk)
        accession = record.accession
        record_url = reverse("accessions:specimen-detail", args=[record.pk])
        if not form.is_bound:
            if accession.is_cancelled:
                messages.error(request, CANCELLED)
                return redirect(record_url)
            if not correcting and not record.is_testable:
                messages.error(request, "Select a parent accepted for testing.")
                return redirect(record_url)
        form.draw_offer(record)
        parent = record.parent if correcting else record
        title = "Correct derived specimen" if correcting else "Add derived specimen"
        return render(
            request,
            "accessions/derived_form.html",
            {
                "page_title": title,
                "submit_label": "Save corrections" if correcting else "Record derived specimen",
                "form": form,
                "parent": parent,
                "record": record,
                "correcting": correcting,
                "keep": "derived-correct" if correcting else "derived-add",
                "keep_id": record.pk,
                "crumbs": [
                    ("Accessions", reverse("accessions:list")),
                    (accession.number, _accession_url(accession)),
                    (record.display_code, record_url),
                    (title, None),
                ],
                "cancel_url": record_url,
            },
        )
