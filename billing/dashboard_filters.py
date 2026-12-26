"""Billing-only filters of the shared Accessions and Client organizations lists."""

from django import forms
from django.db.models import Exists, OuterRef, Subquery
from django.utils.translation import gettext_lazy as _

from accessions.days import day_start
from accessions.forms import SCOPED_LIST_FILTERS as ACCESSION_FILTERS
from accessions.forms import AccessionFilter
from clients.forms import SCOPED_LIST_FILTERS as CLIENT_FILTERS
from clients.forms import ClientFilter
from reports.models import Kind, ReportVersion

from .models import Charge, Item, PriceList
from .permissions import BILLING_ROLES, require_billing
from .selectors import ready_charges

FINAL_NO_CHARGES = {"billing_charges": "none"}
READY_PAYERS = {"ready_charges": "yes"}


def _without_charges(queryset, _choice, actor):
    require_billing(actor)
    finals = ReportVersion.objects.filter(accession_id=OuterRef("pk"), kind=Kind.FINAL)
    noncredit = Charge.objects.filter(accession_id=OuterRef("pk")).exclude(kind=Item.CREDIT)
    rows = queryset.exclude(Exists(noncredit)).annotate(
        first_final_at=Subquery(finals.order_by("released_at").values("released_at")[:1])
    )
    # Work first finalized before the first price list took effect predates billing here.
    start = PriceList.objects.order_by("effective_on").values_list("effective_on", flat=True)
    start = start.first()
    if start is None:
        return rows.none()
    return rows.filter(first_final_at__gte=day_start(start))


def _ready_payers(queryset, _choice, actor):
    ready = ready_charges(actor).filter(bill_to_id=OuterRef("pk"))
    return queryset.filter(Exists(ready))


def register(app):
    ACCESSION_FILTERS.register(
        AccessionFilter,
        "billing_charges",
        forms.ChoiceField(
            required=False,
            choices=[("", _("Any charge record")), ("none", _("Final with no charges"))],
            label=_("Billing charges"),
        ),
        _without_charges,
        app=app,
        roles=BILLING_ROLES,
    )
    CLIENT_FILTERS.register(
        ClientFilter,
        "ready_charges",
        forms.ChoiceField(
            required=False,
            choices=[
                ("", _("With or without ready charges")),
                ("yes", _("Has ready charges")),
            ],
            label=_("Ready charges"),
        ),
        _ready_payers,
        app=app,
        roles=BILLING_ROLES,
    )
