"""Addresses of the animal pages (namespace "animal"; the species pages are "animals")."""

from django.urls import path

from . import animal_views as views

app_name = "animal"
urlpatterns = [
    path("", views.animal_list, name="list"),
    path("new/", views.animal_create, name="create"),
    path("<int:pk>/", views.animal_detail, name="detail"),
    path("<int:pk>/edit/", views.animal_edit, name="edit"),
    path("<int:pk>/identifiers/new/", views.identifier_add, name="identifier-add"),
    path(
        "<int:pk>/identifiers/<int:identifier_pk>/", views.identifier_edit, name="identifier-edit"
    ),
]
