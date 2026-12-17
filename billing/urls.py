from django.urls import path

from . import invoice_csv_views, invoice_views, views

app_name = "billing"
urlpatterns = [
    path("invoices/", invoice_views.invoices, name="invoices"),
    path("invoices/export/", invoice_csv_views.period, name="invoice-export"),
    path("invoices/export/csv/", invoice_csv_views.download, name="invoice-csv"),
    path("invoices/new/", invoice_views.new_invoice, name="new-invoice"),
    path(
        "invoices/preview/<int:payer_id>/<str:ready_from>/<str:ready_to>/",
        invoice_views.preview,
        name="invoice-preview",
    ),
    path("invoices/<int:pk>/", invoice_views.invoice, name="invoice"),
    path("invoices/<int:pk>/credit/", invoice_views.credit, name="credit"),
    path("invoices/<int:pk>/pdf/", invoice_views.pdf, name="invoice-pdf"),
    path("prices/", views.prices, name="prices"),
    path("prices/new/", views.publish, name="publish"),
    path("prices/<int:pk>/", views.price, name="price"),
    path("charges/", views.charges, name="charges"),
    path("charges/<int:pk>/", views.accession, name="accession"),
    path("charges/<int:pk>/new/", views.entry, name="add"),
    path("charges/<int:pk>/<int:charge_id>/price/", views.entry, name="resolve"),
]
