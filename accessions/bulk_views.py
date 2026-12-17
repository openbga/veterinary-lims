"""Preview a single-species submission and explicitly receive it from the checked rows."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core.concurrency import one_reading, reading_account

from . import bulk
from .bulk_forms import BulkForm
from .bulk_models import has_bulk_register
from .days import laboratory_zone
from .forms import ReceiveStartForm
from .permissions import require_receiver
from .specimens import is_conflict
from .views import _errors

TITLE = "Receive many animals"


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def receive(request):
    posted = request.method == "POST"
    with one_reading():
        actor = reading_account(request)
        require_receiver(actor)
        if not has_bulk_register():
            raise Http404
        start = ReceiveStartForm(request.GET, any_status=posted)
        if not start.is_valid():
            return redirect("accessions:receive")
        submitter, owner = start.cleaned_data["submitter"], start.cleaned_data["owner"]
        query = {"submitter": submitter.pk, **({"owner": owner.pk} if owner else {})}
        now = timezone.localtime(timezone.now(), laboratory_zone()).replace(second=0, microsecond=0)
        form = BulkForm(
            request.POST if posted else None,
            request.FILES if posted else None,
            actor=actor,
            submitter=submitter,
            owner=owner,
            initial={
                "received_at": now,
                "received_default": now.isoformat(),
                "received_by": actor.pk,
                "bill_to": submitter.pk,
            },
        )
        valid = form.is_valid()
    preview = None
    if valid:
        try:
            submission = form.submission()
            if "commit" in request.GET and "recheck" not in request.POST:
                accession = bulk.commit(
                    actor=actor, submission=submission, token=form.cleaned_data["preview"]
                )
                messages.success(
                    request,
                    f"Accession {accession.number} received with {accession.bulk.row_count} "
                    "animal rows. Each specimen has its orders.",
                )
                return redirect("accessions:detail", pk=accession.pk)
            preview = bulk.preview(actor=actor, submission=submission)
            form.preview_token = preview.token
            if preview.refused:
                form.add_error("rows", "Correct the lines marked in the preview.")
        except ValidationError as exc:
            _errors(form, exc)
        except OperationalError as exc:
            if not is_conflict(exc):
                raise
            form.add_error(None, bulk.STALE)
    ordinary = reverse("accessions:receive", query=query)
    if form.preview_token:
        query["commit"] = 1
    return render(
        request,
        "accessions/bulk_receive.html",
        {
            "page_title": TITLE,
            "form": form,
            "preview": preview,
            "keep": f"bulk-receive-{submitter.pk}-{owner.pk if owner else 0}",
            "submitter": submitter,
            "owner": owner,
            "ordinary": ordinary,
            "cancel_url": reverse("accessions:list"),
            "action": reverse("accessions:bulk-receive", query=query),
            "submit_label": "Receive accession" if form.preview_token else "Preview rows",
            "crumbs": [
                ("Accessions", reverse("accessions:list")),
                ("Receive accession", ordinary),
                (TITLE, None),
            ],
        },
    )
