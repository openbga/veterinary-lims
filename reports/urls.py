from django.urls import path

from . import delivery_views, views

app_name = "reports"

urlpatterns = [
    path("deliveries/", delivery_views.delivery_list, name="deliveries"),
    path("deliveries/<int:pk>/record/", delivery_views.record_delivery, name="delivery-record"),
    path("accessions/<int:pk>/recipients/", delivery_views.recipient_list, name="recipients"),
    path(
        "accessions/<int:pk>/recipients/add/",
        delivery_views.recipient_form,
        {"operation": "add"},
        name="recipient-add",
    ),
    path(
        "accessions/<int:pk>/recipients/<int:recipient_id>/replace/",
        delivery_views.recipient_form,
        {"operation": "replace"},
        name="recipient-replace",
    ),
    path(
        "accessions/<int:pk>/recipients/<int:recipient_id>/revoke/",
        delivery_views.recipient_form,
        {"operation": "revoke"},
        name="recipient-revoke",
    ),
    path("accessions/<int:pk>/amend/", views.amend, name="amend"),
    path("accessions/<int:pk>/amend/withdraw/", views.amend_withdraw, name="amend-withdraw"),
    path("accessions/<int:pk>/release/", views.release, name="release"),
    path("versions/<int:pk>/", views.version, name="version"),
    path("versions/<int:pk>/pdf/", views.version_pdf, name="version-pdf"),
    path(
        "versions/<int:pk>/json/",
        views.version_export,
        {"file_format": "json"},
        name="version-json",
    ),
    path(
        "versions/<int:pk>/csv/", views.version_export, {"file_format": "csv"}, name="version-csv"
    ),
]
