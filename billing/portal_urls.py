from django.urls import path

from . import portal_views

app_name = "portal_billing"
urlpatterns = [
    path("invoices/", portal_views.invoices, name="invoices"),
    path("invoices/<int:pk>/pdf/", portal_views.pdf, name="pdf"),
]
