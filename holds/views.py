"""The hold register, supervisor actions and earlier report recipients.

The register, a hold's own page, Affected reports and a version's recipients are in the person's
language (core.language); the forms are in English.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language_bidi, gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_GET, require_http_methods

from accessions.days import laboratory_zone
from accessions.order_models import OrderedTest
from accessions.specimens import CONFLICT, is_conflict
from accessions.wording import worded_orders
from accounts import kept
from core import access
from core.concurrency import one_reading, reading_account
from core.lab_profile_views import menu_reading
from core.lists import list_response
from core.models import AccessKind
from reports.display import METHOD_NAMES, kind_name
from reports.models import ReportDelivery
from reports.permissions import require_supervisor

from . import selectors, services
from .forms import LiftForm, OrderHoldForm, RunHoldForm, TestHoldForm

PLACE = {
    "test": ("New test hold", TestHoldForm),
    "orders": ("New order hold", OrderHoldForm),
    "run": ("New run hold", RunHoldForm),
}


def _reader(request):
    reader = reading_account(request)
    require_supervisor(reader)
    return reader


def _crumbs():
    """Those of the forms, which are in English."""
    return [("Holds", None), ("Hold register", reverse("holds:register"))]


@transaction.non_atomic_requests
@login_required
@require_GET
def register(request):
    with one_reading(), timezone.override(laboratory_zone()):
        user = _reader(request)
        active = request.GET.get("state") == "active" and not request.GET.get("q", "").strip()
        orders = selectors.totals(user)["parts"]["orders"] if active else None
        return list_response(
            request,
            **selectors.REGISTER.list_kwargs(user),
            columns={
                "number": "pk",
                "first": "starts_on",
                "last": "ends_on",
                "placed": "placed_at",
            },
            default_sort="-placed",
            template="holds/register.html",
            title=_("Holds"),
            placeholder=_("Test, accession or external reference"),
            inline=("state",),
            extra={"orders_on_hold": orders, **menu_reading(request, user)},
        )


def _hold(user, pk):
    rows = selectors.register_rows(user).select_related("placed_by", "lift__lifted_by", "run__test")
    return get_object_or_404(rows, pk=pk)


@transaction.non_atomic_requests
@login_required
@require_GET
def detail(request, pk):
    with one_reading(), timezone.override(laboratory_zone()):
        user = _reader(request)
        hold = _hold(user, pk)
        history = [
            {
                "title": _("Hold placed"),
                "action": "hold.placed",
                "actor": hold.placed_by,
                "at": hold.placed_at,
                "reason": hold.reason,
            }
        ]
        if hold.state == "lifted":
            lift = hold.lift
            history.append(
                {
                    "title": _("Hold lifted"),
                    "action": "hold.lifted",
                    "actor": lift.lifted_by,
                    "at": lift.lifted_at,
                    "reason": lift.reason,
                }
            )
        if hold.run_id:
            # The orders the hold covers now, in the run's position order.
            orders = (
                OrderedTest.objects.filter(
                    run_positions__run_id=hold.run_id, run_positions__removed_at__isnull=True
                )
                .select_related("test_revision", "specimen")
                .order_by("run_positions__number", "pk")
            )
        elif hold.accession_id:
            orders = (
                OrderedTest.objects.filter(pk__in=hold.selection.values("order_id"))
                .select_related("test_revision", "specimen")
                .order_by("specimen__code", "pk")
            )
        else:  # a hold on a test lists none: it covers later orders too
            orders = []
        access.note(request, AccessKind.HISTORY, target=hold)
        title = _("Hold %(number)s") % {"number": hold.pk}
        return render(
            request,
            "holds/detail.html",
            {
                "page_title": title,
                "hold": hold,
                "orders": worded_orders(orders),
                "history": history,
                "crumbs": [
                    (_("Holds"), None),
                    (_("Hold register"), reverse("holds:register")),
                    (title, None),
                ],
                **menu_reading(request, user),
            },
        )


def _save(form, service, **arguments):
    try:
        return service(**arguments)
    except ValidationError as exc:
        if hasattr(exc, "message_dict"):
            for key, errors in exc.message_dict.items():
                form.add_error(key if key in form.fields else None, errors)
        else:
            form.add_error(None, exc)
    except OperationalError as exc:
        if not is_conflict(exc):
            raise
        form.add_error(None, CONFLICT)
    return None


@transaction.non_atomic_requests
@login_required
@require_http_methods(["GET", "POST"])
def change(request, pk=None, scope="test"):
    if pk is not None:
        title, form_class, key = "Lift hold", LiftForm, f"lift:{pk}"
    else:
        (title, form_class), key = PLACE[scope], scope
    form = None
    if request.method == "POST":
        with one_reading(), timezone.override(laboratory_zone()):
            user = _reader(request)
            if pk is not None:
                _hold(user, pk)
            form = form_class(request.POST)
            valid = form.is_valid()
        if valid:
            if pk is not None:
                lifted = _save(
                    form, services.lift_hold, actor=user, hold_id=pk, **form.cleaned_data
                )
                if lifted:
                    # The hold's own page shows it, in the person's language.
                    messages.success(request, gettext("Hold lifted."))
                    return redirect("holds:detail", pk=pk)
            else:
                created = _save(form, services.place_hold, actor=user, **form.arguments())
                if created:
                    messages.success(request, gettext("Hold created."))
                    return redirect("holds:detail", pk=created.pk)
    with one_reading(), timezone.override(laboratory_zone()):
        user = _reader(request)
        hold = _hold(user, pk) if pk is not None else None
        cancel = reverse("holds:register")
        crumbs = _crumbs()
        if hold:
            cancel = reverse("holds:detail", args=[pk])
            crumbs.append((str(hold), cancel))
            access.note(request, AccessKind.RECORD, target=hold)
        closed = hold and hold.state in ("expired", "lifted")
        # The run page links here with its run chosen; a run the list cannot offer selects none.
        initial = {"run": request.GET.get("run")} if scope == "run" else {}
        form = form or form_class(initial=initial)
        return render(
            request,
            "holds/form.html",
            {
                "page_title": title,
                "form": form,
                "hold": hold,
                "blocked": services.CLOSED if closed else "",
                "kept": kept.prepare(request, form, f"holds:{key}"),
                "submit_label": title if hold else "Create hold",
                "cancel_url": cancel,
                "crumbs": [*crumbs, (title, None)],
                **menu_reading(request, user),
            },
        )


def _with_kinds(versions):
    for version in versions:
        version.kind_name = kind_name(version)
    return versions


@transaction.non_atomic_requests
@login_required
@require_GET
def affected(request):
    with one_reading(), timezone.override(laboratory_zone()):
        user = _reader(request)
        return list_response(
            request,
            **selectors.AFFECTED.list_kwargs(user),
            columns={"code": "code", "released": "released_at", "additional": "additional"},
            default_sort="-released",
            template="holds/affected.html",
            title=_("Affected reports"),
            placeholder=_("Report number or submitter"),
            inline=("test", "run", "released_from", "released_to"),
            extra=menu_reading(request, user),
            page_rows=_with_kinds,
        )


@transaction.non_atomic_requests
@login_required
@require_GET
def recipients(request, pk):
    with one_reading(), timezone.override(laboratory_zone()):
        user = _reader(request)
        version = get_object_or_404(selectors.report_rows(user), pk=pk)
        version.kind_name = kind_name(version)
        deliveries = (
            ReportDelivery.objects.filter(version=version)
            .select_related("recipient__revocation", "dispatch__sent_by")
            .order_by("pk")
        )
        for delivery in deliveries:
            delivery.method_name = METHOD_NAMES[delivery.recipient.method]
        access.note(request, AccessKind.HISTORY, target=version)
        # The tab, the heading and the breadcrumb show plain text: right to left, an isolate keeps
        # the number's groups in order after the translated words.
        code = f"\u2066{version.code}\u2069" if get_language_bidi() else version.code
        title = _("Recipients of %(code)s") % {"code": code}
        return render(
            request,
            "holds/recipients.html",
            {
                "page_title": title,
                "version": version,
                "deliveries": deliveries,
                "crumbs": [
                    (_("Holds"), None),
                    (_("Affected reports"), reverse("holds:affected")),
                    (title, None),
                ],
                **menu_reading(request, user),
            },
        )
