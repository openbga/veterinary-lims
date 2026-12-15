from django.urls import path

from . import views

app_name = "reports"

urlpatterns = [
    path("accessions/<int:pk>/amend/", views.amend, name="amend"),
    path("accessions/<int:pk>/amend/withdraw/", views.amend_withdraw, name="amend-withdraw"),
    path("accessions/<int:pk>/release/", views.release, name="release"),
    path("versions/<int:pk>/", views.version, name="version"),
    path("versions/<int:pk>/pdf/", views.version_pdf, name="version-pdf"),
]
