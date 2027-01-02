"""Staff forms for the external identifier and its membership history, in the person's language
(core.language). The accession's page, which both can lead back to, is still in English."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.forms import Form
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext

from core.concurrency import one_reading, reading_account
from core.templatetags.interface_language import in_order
from runs.wording import specimen_name

from .models import Accession, Specimen
from .pool_forms import CorrectPoolForm, RecordPoolForm
from .pool_rules import FINAL_RELEASED, RELEASED, pools_open
from .pool_selectors import member_choices, membership_open
from .pools import HAS_RESULTS, correct_pool, record_pool
from .specimen_permissions import require_specimen_corrector, require_specimen_recorder
from .specimen_views import _accession_url, _call
from .specimen_wording import POOL_RECORDED, confirmed, worded_specimen
from .specimens import CANCELLED


def _read(request, pk, correcting):
    actor = reading_account(request)
    (require_specimen_corrector if correcting else require_specimen_recorder)(actor)
    if correcting:
        specimen = get_object_or_404(
            Specimen.objects.select_related("accession", "subject__pool"),
            pk=pk,
            subject__kind="pool",
        )
        accession = specimen.accession
    else:
        specimen = None
        accession = get_object_or_404(Accession, pk=pk)
    options = member_choices(actor=actor, accession=accession, pool_specimen=specimen)
    data = request.POST if request.method == "POST" else None
    if correcting:
        form = CorrectPoolForm(data, options=options)
    else:
        form = RecordPoolForm(data, accession=accession, options=options)
    return accession, specimen, form


@transaction.non_atomic_requests
@login_required
def pool_form(request, pk, correcting=False):
    previous = None
    if request.method == "POST":
        with one_reading():
            accession, specimen, previous = _read(request, pk, correcting)
            valid = previous.is_valid()
        if valid:
            saved = _call(
                previous,
                correct_pool if correcting else record_pool,
                actor=request.user,
                accession_id=accession.pk,
                **({"specimen_id": specimen.pk} if correcting else {}),
                **previous.values(),
            )
            if saved:
                messages.success(request, confirmed(POOL_RECORDED, saved))
                return redirect("accessions:specimen-detail", pk=saved.pk)
    with one_reading():
        accession, specimen, form = _read(request, pk, correcting)
        record = _accession_url(accession)
        crumbs = [
            (gettext("Accessions"), reverse("accessions:list")),
            (in_order(accession.number), record),
        ]
        title = gettext("Record pool")
        if correcting:
            record = reverse("accessions:specimen-detail", args=[specimen.pk])
            title = gettext("Correct pool membership")
            crumbs.append((specimen_name(specimen), record))
        if previous is None:
            if accession.is_cancelled:
                # A correction goes back to the specimen's page, which is translated.
                messages.error(request, gettext(CANCELLED) if correcting else CANCELLED)
                return redirect(record)
            if correcting and accession.is_reported:
                messages.error(request, gettext(RELEASED))
                return redirect(record)
            if not correcting and not pools_open(accession):
                messages.error(request, FINAL_RELEASED)
                return redirect(record)
            if specimen and not membership_open(specimen):
                messages.error(request, gettext(HAS_RESULTS))
                return redirect(record)
        else:
            if not correcting:
                form.draw_offer()
            if form.is_valid():
                for name, errors in previous.errors.as_data().items():
                    # Worded already by the form they come from, with what they name set apart.
                    Form.add_error(form, name if name in form.fields else None, errors)
        return render(
            request,
            "accessions/pool_form.html",
            {
                "page_title": title,
                "submit_label": gettext("Save correction") if correcting else title,
                "form": form,
                "specimen": worded_specimen(specimen) if specimen else None,
                "accession": accession,
                "keep": "pool-correct" if correcting else "pool-add",
                "keep_id": pk,
                "crumbs": [*crumbs, (title, None)],
                "cancel_url": record,
            },
        )
