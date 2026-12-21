from django.urls import path

from . import notice_views, portal_views

app_name = "portal_reports"

urlpatterns = [
    path("preferences/", notice_views.preferences, name="preferences"),
    path("animals/", portal_views.animal_list, name="animals"),
    path("accessions/", portal_views.accession_list, name="accessions"),
    path("accessions/<int:pk>/", portal_views.accession, name="accession"),
    path("reports/<int:pk>/pdf/", portal_views.version_pdf, name="pdf"),
    path(
        "reports/<int:pk>/json/", portal_views.version_export, {"file_format": "json"}, name="json"
    ),
    path("reports/<int:pk>/csv/", portal_views.version_export, {"file_format": "csv"}, name="csv"),
]
