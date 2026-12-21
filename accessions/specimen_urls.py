"""The specimen and rejection-reason pages, in the accessions namespace (accessions.urls adds
them)."""

from django.urls import path

from . import specimen_views as views
from .derived_views import derived_form
from .pool_views import pool_form
from .specimen_list import specimen_list

urlpatterns = [
    path("specimens/", specimen_list, name="specimen-list"),
    path("<int:pk>/pools/record/", pool_form, name="pool-add"),
    path(
        "specimens/<int:pk>/membership/correct/",
        pool_form,
        {"correcting": True},
        name="pool-correct",
    ),
    path("<int:pk>/specimens/new/", views.specimen_add, name="specimen-add"),
    path("<int:pk>/specimens/receipt/", views.specimen_receipt, name="specimen-receipt"),
    path("specimens/<int:pk>/", views.specimen_detail, name="specimen-detail"),
    path("specimens/<int:pk>/decide/", views.specimen_decide, name="specimen-decide"),
    path("specimens/<int:pk>/correct/", views.specimen_correct, name="specimen-correct"),
    path("specimens/<int:pk>/derive/", derived_form, name="derived-add"),
    path(
        "specimens/<int:pk>/correct-derived/",
        derived_form,
        {"correcting": True},
        name="derived-correct",
    ),
    path("rejection-reasons/", views.reason_list, name="rejection-reason-list"),
    path("rejection-reasons/new/", views.reason_create, name="rejection-reason-create"),
    path("rejection-reasons/<int:pk>/", views.reason_detail, name="rejection-reason-detail"),
    path("rejection-reasons/<int:pk>/edit/", views.reason_edit, name="rejection-reason-edit"),
]
