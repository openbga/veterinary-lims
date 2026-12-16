from django.urls import path

from . import csv_views, interval_views, lab_test_views, panel_views, views

app_name = "catalog"
urlpatterns = [
    path("catalog-csv/", csv_views.overview, name="csv"),
    path("catalog-csv/<slug:kind>/import/", csv_views.import_file, name="csv-import"),
    path("catalog-csv/<slug:kind>/<slug:action>.csv", csv_views.download, name="csv-file"),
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
    path("tests/", lab_test_views.test_list, name="test-list"),
    path("tests/new/", lab_test_views.test_create, name="test-create"),
    path("tests/<int:pk>/", lab_test_views.test_detail, name="test-detail"),
    path("tests/<int:pk>/edit/", lab_test_views.test_edit, name="test-edit"),
    path(
        "tests/<int:pk>/components/new/",
        lab_test_views.component_edit,
        name="component-create",
    ),
    path(
        "tests/<int:pk>/components/<int:component_pk>/",
        lab_test_views.component_edit,
        name="component-edit",
    ),
    path(
        "tests/<int:pk>/revisions/<int:number>/",
        lab_test_views.test_revision,
        name="test-revision",
    ),
    path("panels/", panel_views.panel_list, name="panel-list"),
    path("panels/new/", panel_views.panel_create, name="panel-create"),
    path("panels/<int:pk>/", panel_views.panel_detail, name="panel-detail"),
    path("panels/<int:pk>/edit/", panel_views.panel_edit, name="panel-edit"),
    path(
        "panels/<int:pk>/revisions/<int:number>/",
        panel_views.panel_revision,
        name="panel-revision",
    ),
    path("choice-lists/", lab_test_views.choice_list_list, name="choice-list-list"),
    path("choice-lists/new/", lab_test_views.choice_list_create, name="choice-list-create"),
    path("choice-lists/<int:pk>/", lab_test_views.choice_list_detail, name="choice-list-detail"),
    path("choice-lists/<int:pk>/edit/", lab_test_views.choice_list_edit, name="choice-list-edit"),
    path(
        "choice-lists/<int:pk>/values/new/",
        lab_test_views.choice_value_edit,
        name="choice-value-create",
    ),
    path(
        "choice-lists/<int:pk>/values/<int:value_pk>/",
        lab_test_views.choice_value_edit,
        name="choice-value-edit",
    ),
    path("intervals/", interval_views.interval_list, name="interval-list"),
    path("intervals/new/", interval_views.interval_create, name="interval-create"),
    path("intervals/preview/", interval_views.interval_preview, name="interval-preview"),
    path("intervals/<int:pk>/", interval_views.interval_detail, name="interval-detail"),
    path("intervals/<int:pk>/edit/", interval_views.interval_edit, name="interval-edit"),
]
