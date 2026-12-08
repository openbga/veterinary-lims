from django.urls import path

from . import views

app_name = "terminology"
urlpatterns = [
    path("", views.map_list, name="map-list"),
    path("new/", views.map_create, name="map-create"),
    path("<int:pk>/", views.map_detail, name="map-detail"),
    path("<int:pk>/edit/", views.map_edit, name="map-edit"),
    path("import/", views.map_import, name="map-import"),
    path("import/template.csv", views.map_import_template, name="map-import-template"),
    path("not-yet-mapped/", views.unmapped_list, name="unmapped"),
]
