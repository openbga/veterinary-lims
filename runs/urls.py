from django.urls import path

from . import views

app_name = "runs"
urlpatterns = [
    path("", views.run_list, name="list"),
    path("control-materials/", views.material_list, name="materials"),
    path("control-materials/new/", views.material_create, name="material-create"),
    path("control-materials/<int:pk>/", views.material_edit, name="material-edit"),
    path("new/", views.create, name="create"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/orders/", views.add_orders, name="add-orders"),
    path("<int:pk>/controls/", views.add_control, name="add-control"),
    path("<int:pk>/positions/<int:position>/remove/", views.remove, name="remove"),
    path("<int:pk>/control-values/", views.record_controls, name="record-controls"),
    path("<int:pk>/decision/", views.decide, name="decide"),
    path("<int:pk>/column/<int:revision>/<int:component>/", views.enter, name="enter"),
    path("<int:pk>/sheet.csv", views.sheet_csv, name="sheet-csv"),
    path("<int:pk>/sheet.pdf", views.sheet_pdf, name="sheet-pdf"),
]
