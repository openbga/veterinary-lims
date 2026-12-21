"""Addresses of the animal pages (namespace "animal"; the species pages are "animals")."""

from django.urls import path

from . import animal_views as views
from . import group_views

app_name = "animal"
urlpatterns = [
    path("", views.animal_list, name="list"),
    path("new/", views.animal_create, name="create"),
    path("identifier-check/", views.identifier_check, name="identifier-check"),
    path("groups/", group_views.group_list, name="group-list"),
    path("groups/new/", group_views.group_form, name="group-create"),
    path("groups/<int:pk>/", group_views.group_detail, name="group-detail"),
    path("groups/<int:pk>/edit/", group_views.group_form, name="group-edit"),
    path("<int:pk>/", views.animal_detail, name="detail"),
    path("<int:pk>/edit/", views.animal_edit, name="edit"),
    path("<int:pk>/identifiers/new/", views.identifier_add, name="identifier-add"),
    path(
        "<int:pk>/identifiers/<int:identifier_pk>/", views.identifier_edit, name="identifier-edit"
    ),
]
