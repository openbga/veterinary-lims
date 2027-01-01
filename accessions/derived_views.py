"""Staff preparation forms, in the person's language (core.language). The form, its signed choices
and any recovered typing are drawn in one reading. Writes take their own transaction and recheck the
submitted claims."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_noop

from core.concurrency import one_reading, reading_account
from core.ids import whole_number
from core.templatetags.interface_language import in_order
from runs.wording import specimen_name

from .derived import add_derived_specimen, correct_derived_specimen
from .derived_forms import DerivedSpecimenForm
from .specimen_models import Specimen
from .specimen_permissions import require_specimen_corrector, require_specimen_recorder
from .specimen_views import _accession_url, _call
from .specimen_wording import DERIVED_CORRECTED, DERIVED_RECORDED, confirmed, worded_specimen
from .specimens import CANCELLED, SPECIMEN_CHANGED

# Said on the specimen's page, which is translated (core.language).
NOT_ACCEPTED = gettext_noop("Select a parent accepted for testing.")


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
            said = DERIVED_CORRECTED if correcting else DERIVED_RECORDED
            messages.success(request, confirmed(said, saved))
            return redirect("accessions:specimen-detail", pk=saved.pk)
    with one_reading():
        authorize(reading_account(request))
        records = Specimen.objects.select_related(
            "accession", "subject__animal", "specimen_type", "parent__specimen_type"
        )
        if correcting:
            records = records.filter(parent__isnull=False)
        record = get_object_or_404(records, pk=pk)
        accession = record.accession
        record_url = reverse("accessions:specimen-detail", args=[record.pk])
        if not form.is_bound:
            if accession.is_cancelled:
                messages.error(request, gettext(CANCELLED))
                return redirect(record_url)
            if not correcting and (record.subject.is_pool or not record.is_testable):
                messages.error(request, gettext(NOT_ACCEPTED))
                return redirect(record_url)
        parent = record.parent if correcting else record
        changed = []
        if form.is_bound:
            posted = whole_number(form.data.get("expected_revision"))
            if posted is not None and posted != record.revision:
                changed.append(record)
            if correcting:
                claim = form.read_claim(form.data.get("shown"))
                if claim and claim["parent_revision"] != parent.revision:
                    changed.append(parent)
            if changed and gettext(SPECIMEN_CHANGED) not in form.non_field_errors():
                form.add_error(None, SPECIMEN_CHANGED)
        form.draw_offer(record)
        title = (
            gettext("Correct derived specimen") if correcting else gettext("Add derived specimen")
        )
        return render(
            request,
            "accessions/derived_form.html",
            {
                "page_title": title,
                "submit_label": gettext("Save corrections")
                if correcting
                else gettext("Record derived specimen"),
                "form": form,
                "parent": worded_specimen(parent),
                "record": worded_specimen(record),
                "changed_specimens": [worded_specimen(current) for current in changed],
                "correcting": correcting,
                "keep": "derived-correct" if correcting else "derived-add",
                "keep_id": record.pk,
                "crumbs": [
                    (gettext("Accessions"), reverse("accessions:list")),
                    (in_order(accession.number), _accession_url(accession)),
                    (specimen_name(record), record_url),
                    (title, None),
                ],
                "cancel_url": record_url,
            },
        )
