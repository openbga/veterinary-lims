"""The pages of identifiers of other systems and of the laboratory's list of systems, mounted at
external-identifiers/ (config.urls)."""

from django.urls import path

from . import views

app_name = "external_ids"

urlpatterns = [
    path("", views.find, name="find"),
    path("add/<slug:kind>/<int:pk>/", views.identifier_add, name="add"),
    path("<int:pk>/", views.identifier_detail, name="detail"),
    path("<int:pk>/correct/", views.identifier_correct, name="correct"),
    path("<int:pk>/end/", views.identifier_end, name="end"),
    path("systems/", views.system_list, name="system-list"),
    path("systems/new/", views.system_create, name="system-create"),
    path("systems/<int:pk>/", views.system_detail, name="system-detail"),
    path("systems/<int:pk>/edit/", views.system_edit, name="system-edit"),
]
