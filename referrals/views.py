"""Staff views. Read the order and its source together. Services recheck on save.

Send-outs, Referral laboratories, a laboratory's own page and its form, a referral and its forms are
in the person's language (core.language).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_noop
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_GET, require_http_methods

from accessions.days import laboratory_today
from accessions.order_models import OrderedTest, OrderStatus
from accessions.order_selectors import with_order_details
from accessions.permissions import require_receiver
from accessions.specimens import CONFLICT, is_conflict
from accessions.wording import worded_subject
from accounts.roles import require_role, require_staff
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.templatetags.interface_language import in_order
from runs.wording import specimen_name

from . import forms, services
from .history import laboratory_history, referral_history
from .models import Laboratory
from .panels import actions
from .selectors import SEND_OUTS, send_outs, with_withdrawals
from .wording import order_code, order_name, order_text

LABORATORY_COLUMNS = {key: key for key in ("name", "code", "deadline_days", "is_active")}
COLUMNS = {
    "accession": "order__accession__number",
    "specimen": "order__specimen__code",
    "test": "test_name",
    "laboratory": "laboratory_name",
    "referred": "referred_at",
    "shipped": "shipped_on",
    "due": "due_day",
    "received": "received_on",
}


def _id(pk):
    if not 0 < pk < 2**63:
        raise Http404
    return pk


def _save(form, service, **values):
    """What `service` returns, or None with each refusal on the form, which words it."""
    try:
        return service(**values)
    except ValidationError as exc:
        by_field = getattr(exc, "error_dict", None) or {None: exc.error_list}
        for field, errors in by_field.items():
            form.add_error(field if field in form.fields else None, errors)
    except OperationalError as exc:
        if not is_conflict(exc):
            raise
        form.add_error(None, CONFLICT)
    return None


@transaction.non_atomic_requests
@login_required
@require_GET
def laboratory_list(request):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        return list_response(
            request,
            queryset=Laboratory.objects.all(),
            columns=LABORATORY_COLUMNS,
            default_sort="name",
            form_class=forms.LaboratoryFilter,
            search_fields=("name", "code"),
            filter_fields={},
            template="referrals/laboratory_list.html",
            title=_("Referral laboratories"),
            placeholder=_("Name or code"),
            inline=("active",),
            extra={"supervisor": "supervisor" in roles["user_roles"], **roles},
        )


@transaction.non_atomic_requests
@login_required
@require_GET
def laboratory_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        row = get_object_or_404(Laboratory, pk=_id(pk))
        return render(
            request,
            "referrals/laboratory_detail.html",
            {
                "page_title": row.name,
                "laboratory": row,
                "list_url": reverse(
                    "referrals:laboratory-list",
                    query=return_list_params(request, forms.LaboratoryFilter),
                ),
                "send_outs_url": reverse("referrals:list", query={"laboratory": row.pk}),
                "supervisor": "supervisor" in roles["user_roles"],
                "history": laboratory_history(row),
                **roles,
            },
        )


@login_required
@require_http_methods(["GET", "POST"])
def laboratory_form(request, pk=None):
    require_role(request.user, "supervisor")
    laboratory = get_object_or_404(Laboratory, pk=_id(pk)) if pk is not None else None
    form = forms.LaboratoryForm(
        request.POST if request.method == "POST" else None, laboratory=laboratory
    )
    if form.is_valid():
        row = _save(
            form,
            services.save_laboratory,
            actor=request.user,
            laboratory_id=pk,
            **form.cleaned_data,
        )
        if row:
            # The laboratory's own page shows it, in the person's language.
            messages.success(
                request,
                gettext("Changes recorded with their reason.")
                if pk
                else format_html(
                    gettext("{laboratory} added."),
                    laboratory=format_html("<bdi>{}</bdi>", row.name),
                ),
            )
            return redirect("referrals:laboratory-detail", pk=row.pk)
    crumbs = [(_("Referral laboratories"), reverse("referrals:laboratory-list"))]
    if laboratory:
        # A name in a sentence is set apart, so that both keep their order right to left.
        name, page = in_order(laboratory.name), reverse("referrals:laboratory-detail", args=[pk])
        text = gettext("Edit {laboratory}")
        title = text.format(laboratory=laboratory.name)
        heading = format_html(text, laboratory=name)
        crumbs.append((name, page))
    else:
        title = heading = gettext("New referral laboratory")
    return render(
        request,
        "referrals/laboratory_form.html",
        {
            "page_title": title,
            "heading": heading,
            "crumbs": [*crumbs, (heading, None)],
            "cancel_url": crumbs[-1][1],
            "form": form,
            "submit_label": _("Save changes") if laboratory else _("Create laboratory"),
            "laboratory": laboratory,
            "keep": "referral-laboratory",
            "keep_id": pk,
        },
    )


def _worded(rows):
    """The page's send-outs, each specimen's subject worded (accessions.wording.worded_subject)."""
    for row in rows:
        worded_subject(row.order.specimen.subject)
    return rows


@transaction.non_atomic_requests
@login_required
@require_GET
def send_out_list(request):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        return list_response(
            request,
            **SEND_OUTS.list_kwargs(reader),
            columns=COLUMNS,
            default_sort="due" if request.GET.get("state") == "overdue" else "referred",
            template="referrals/list.html",
            title=_("Send-outs"),
            placeholder=_("Accession, submitter, animal, test, laboratory or tracking number"),
            inline=("state", "laboratory"),
            page_rows=_worded,
            extra={"today": laboratory_today(), **roles},
        )


@transaction.non_atomic_requests
@login_required
@require_GET
def detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        row = get_object_or_404(send_outs(reader), order_id=_id(pk))
        order = row.order
        history = referral_history(order, supervisor="supervisor" in roles["user_roles"])
        refusal = services.replacement_refusal(order) if row.received_on else ""
        return render(
            request,
            "referrals/detail.html",
            {
                "page_title": order_text(order),
                "heading": order_name(order),
                "ordered": order_code(order),
                "specimen": specimen_name(order.specimen),
                "list_url": reverse(
                    "referrals:list", query=return_list_params(request, forms.SendOutFilter)
                ),
                "row": row,
                "order": order,
                "today": laboratory_today(),
                "history": history,
                "document": history[-1].get("document"),
                "actions": actions(order, row, roles["user_roles"]),
                "reviewed": order.status == OrderStatus.REVIEWED,
                "refusal": refusal and gettext(refusal),
                **roles,
            },
        )


# The route chooses the action. No submitted field can switch to a different operation.
ACTIONS = {
    "refer": (forms.ReferralForm, services.refer_order, _("Refer order"), _("Correct referral")),
    "ship": (
        forms.ShipmentForm,
        services.record_shipment,
        _("Record shipment"),
        _("Correct shipment"),
    ),
    "receive": (
        forms.ReceiptForm,
        services.receive_report,
        _("Record report"),
        _("Replace report"),
    ),
    "withdraw": (
        forms.WithdrawalForm,
        services.withdraw_report,
        _("Withdraw report"),
        _("Withdraw report"),
    ),
}
UNAVAILABLE = gettext_noop("This action is unavailable. Check the current order and referral.")


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def action(request, pk, operation):
    form_class, service, title, correction_title = ACTIONS[operation]
    with one_reading():
        reader = reading_account(request)
        if operation == "withdraw":
            require_role(reader, "supervisor")
        else:
            require_receiver(reader)
        roles = menu_reading(request, reader)
        order = get_object_or_404(with_order_details(OrderedTest.objects.all()), pk=_id(pk))
        previous = with_withdrawals().filter(order=order).first()
        cancel = reverse("referrals:detail" if previous else "accessions:order-detail", args=[pk])
        if request.method == "GET" and operation not in actions(
            order, previous, roles["user_roles"]
        ):
            # The order's own page, which shows it before there is a referral, is in English.
            messages.error(request, gettext(UNAVAILABLE) if previous else UNAVAILABLE)
            return redirect(cancel)
        if previous and (
            operation == "refer"
            or operation == "ship"
            and previous.shipped_on
            or previous.received_on
        ):
            title = correction_title
        form = form_class(
            request.POST if request.method == "POST" else None,
            request.FILES if request.method == "POST" and operation == "receive" else None,
            order=order,
            previous=previous,
        )
    if form.is_valid() and _save(form, service, actor=reader, order_id=pk, **form.values()):
        messages.success(request, gettext("Referral updated."))
        return redirect("referrals:detail", pk=pk)
    if (
        form.is_bound
        and form.data.get("shown") != services.order_state(order)
        and gettext(services.STALE) not in form.non_field_errors()
    ):
        form.add_error(None, services.STALE)
    with transaction.atomic():
        return render(
            request,
            "referrals/form.html",
            {
                "page_title": title,
                "form": form,
                "cancel_url": cancel,
                "submit_label": title,
                "order": order,
                "specimen": specimen_name(order.specimen),
                "row": previous,
                "operation": operation,
                "destructive": operation == "withdraw",
                "keep": f"referral-{operation}",
                "keep_id": pk,
                "crumbs": [
                    (_("Send-outs"), reverse("referrals:list")),
                    (order_name(order), cancel),
                    (title, None),
                ],
                **roles,
            },
        )
