from django.urls import path

from . import views

app_name = "catalog"
urlpatterns = [
    path("sections/", views.section_list, name="section-list"),
    path("sections/new/", views.section_create, name="section-create"),
    path("sections/<int:pk>/", views.section_detail, name="section-detail"),
    path("sections/<int:pk>/edit/", views.section_edit, name="section-edit"),
    path("specimen-types/", views.specimen_type_list, name="specimen-type-list"),
    path("specimen-types/new/", views.specimen_type_create, name="specimen-type-create"),
    path("specimen-types/<int:pk>/", views.specimen_type_detail, name="specimen-type-detail"),
    path("specimen-types/<int:pk>/edit/", views.specimen_type_edit, name="specimen-type-edit"),
    path("units/", views.unit_list, name="unit-list"),
    path("units/new/", views.unit_create, name="unit-create"),
    path("units/<int:pk>/", views.unit_detail, name="unit-detail"),
    path("units/<int:pk>/edit/", views.unit_edit, name="unit-edit"),
]
