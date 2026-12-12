from django.urls import path

from . import notice_views, portal_views

app_name = "portal_reports"

urlpatterns = [
    path("preferences/", notice_views.preferences, name="preferences"),
    path("accessions/", portal_views.accession_list, name="accessions"),
    path("accessions/<int:pk>/", portal_views.accession, name="accession"),
    path("reports/<int:pk>/pdf/", portal_views.version_pdf, name="pdf"),
]
