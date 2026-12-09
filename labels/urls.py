from django.urls import path

from . import views

app_name = "labels"

urlpatterns = [
    path("accessions/<int:pk>/", views.accession_labels, name="accession"),
    path("size/", views.label_size, name="size"),
    path("scan/", views.scan, name="scan"),
]
