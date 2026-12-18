"""Staff order file dialogs and their standalone forms."""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from accessions.order_models import OrderedTest
from accessions.order_selectors import with_order_details
from accessions.specimens import is_conflict
from attachments.inspection import ACCEPT, ALLOWED_TEXT, inspect_upload
from attachments.limits import human_size, max_entry_bytes, max_file_bytes
from attachments.services import may_withdraw
from authorizations.permissions import NOT_AUTHORIZED, evidence
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading

from . import order_images, services
from .models import TEXT_MAX
from .order_image_models import CAPTION_MAX
from .permissions import require_entrant
from .views import Drawn, _add_once, _crumbs, _errors

ACTIONS = {
    "add": ("Add file", order_images.add_file),
    "change": ("Edit image", order_images.change_image),
    "withdraw": ("Withdraw file", order_images.withdraw_file),
}


class OrderFileForm(forms.Form):
    kept_claim = "shown"
    kept_revision = "expected_revision"

    upload = forms.FileField(label="File", widget=forms.FileInput(attrs={"accept": ACCEPT}))
    caption = forms.CharField(
        label="Caption",
        max_length=CAPTION_MAX,
        required=False,
        help_text="Describe the image. A caption is required for images only.",
    )
    selected = forms.BooleanField(
        label="Print in report",
        required=False,
        help_text=(
            "Only for images. Clients will see the picture and caption in the released report. "
            "Check the picture for private details."
        ),
    )
    reason = forms.CharField(
        label="Reason for change",
        max_length=TEXT_MAX,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text="Kept with the file's history for staff.",
    )
    shown = forms.CharField(widget=forms.HiddenInput)
    expected_revision = forms.IntegerField(widget=forms.HiddenInput, required=False)

    def __init__(self, request, *, shown, order_revision, action, revision, reason_needed):
        initial = {"shown": shown, "expected_revision": order_revision}
        if revision:
            initial.update(caption=revision.caption, selected=revision.selected)
        posted = request.method == "POST"
        data = request.POST.copy() if posted else None
        self.bad_choice = posted and data.getlist("selected") not in ([], ["on"])
        self.stale = posted and data.getlist("shown") != [shown]
        if self.bad_choice or self.stale:
            # Never redisplay an ambiguous or out-of-date opt-in as checked.
            data.pop("selected", None)
        super().__init__(data, request.FILES if posted else None, initial=initial)
        if posted:
            self.fields["shown"].widget = Drawn(shown)
            self.fields["expected_revision"].widget = Drawn(order_revision)
        if action == "add":
            limit = human_size(min(max_file_bytes(), max_entry_bytes()))
            self.fields["upload"].help_text = (
                f"One file, up to {limit}. {ALLOWED_TEXT}. Images must be still, one page "
                "and at most 16 million pixels. Files are not scanned for viruses."
            )
            if not reason_needed:
                del self.fields["reason"]
        else:
            del self.fields["upload"]
            if action == "withdraw":
                del self.fields["caption"], self.fields["selected"]
                self.fields["reason"].label = "Reason for withdrawal"
            else:
                self.fields["caption"].required = True

    def clean_upload(self):
        if len(self.files.getlist("upload")) != 1:
            raise ValidationError("Choose one file at a time.")
        return inspect_upload(self.cleaned_data["upload"])

    def clean_selected(self):
        if self.bad_choice:
            raise ValidationError("Check the print choice again before saving.")
        return self.cleaned_data["selected"]

    def restore_kept_claim(self, value, given):
        # The saved choice belongs to the page it was typed against. The digest
        # also binds the exact file, action, actor, specimen and order revisions.
        self.stale = value != self.initial["shown"]
        self.initial["shown"] = value
        self._bound_fields_cache.clear()


def _read(request, pk, action, file_id):
    reader = reading_account(request)
    require_entrant(reader)
    if action == "withdraw" and not may_withdraw(reader):
        raise PermissionDenied
    order = get_object_or_404(with_order_details(OrderedTest.objects.all()), pk=pk)
    blocked = services.closure(order)
    if blocked is None and evidence(reader, order, "entry") is None:
        blocked = NOT_AUTHORIZED  # as the service will refuse: say so instead of the form
    revision = None
    if file_id is not None:
        files = order_images.current_files(file__order=order, file_id=file_id)
        revision = get_object_or_404(files.select_related("file__attachment"))
        if action == "change" and not revision.file.is_image:
            raise Http404
        if revision.withdrawn:
            blocked = order_images.CLOSED
    shown = order_images.claim(reader, order, action, revision)
    form = OrderFileForm(
        request,
        shown=shown,
        order_revision=order.revision,
        action=action,
        revision=revision,
        reason_needed=action != "add" or order_images.needs_reason(order),
    )
    if form.is_bound:
        form.is_valid()
        if form.stale:
            _add_once(form, None, order_images.STALE)
    return reader, order, revision, form, blocked


@transaction.non_atomic_requests
@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def file_form(request, pk, action, file_id=None):
    # Redirect the whole page after a save, even in a dialog over this same order.
    url = reverse("results:order", args=[pk])
    title, save = ACTIONS[action]
    refused = None
    if request.method == "POST":
        with one_reading():
            reader, order, revision, form, blocked = _read(request, pk, action, file_id)
        if not blocked and form.is_valid():
            try:
                kwargs = {"file_id": file_id} if file_id else {}
                values = form.cleaned_data.copy()
                # The signed claim includes this revision. The separate number
                # lets session recovery show a notice when the order changed.
                values.pop("expected_revision")
                save(actor=reader, order_id=pk, **kwargs, **values)
            except ValidationError as error:
                refused = error
            except OperationalError as error:
                if not is_conflict(error):
                    raise
                refused = ValidationError(services.CONFLICT)
            else:
                messages.success(
                    request, "File withdrawn." if action == "withdraw" else "File saved."
                )
                return redirect(url)
    with one_reading():
        reader, order, revision, form, blocked = _read(request, pk, action, file_id)
        if blocked and request.method == "GET":
            messages.error(request, blocked)
            return redirect(url)
        if refused:
            _errors(form, refused)
        if form.is_bound and blocked:
            _add_once(form, None, blocked)
        return render(
            request,
            "results/order_file_form.html",
            {
                "page_title": title,
                "crumbs": _crumbs(order, title),
                "cancel_url": url,
                "order": order,
                "revision": revision,
                "form": form,
                "blocked": blocked,
                "picture": (
                    order_images._picture(revision)
                    if revision and revision.file.is_image and not revision.withdrawn
                    else None
                ),
                "withdraw": action == "withdraw",
                "upload": action == "add",
                "submit_label": "Save changes" if action == "change" else title,
                "keep": f"results-file-{action}",
                "keep_id": file_id or pk,
                **menu_reading(request, reader),
            },
        )
