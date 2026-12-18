from django.urls import path

from . import views

app_name = "runs"
urlpatterns = [
    path("", views.run_list, name="list"),
    path("new/", views.create, name="create"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/orders/", views.add_orders, name="add-orders"),
    path("<int:pk>/controls/", views.add_control, name="add-control"),
    path("<int:pk>/positions/<int:position>/remove/", views.remove, name="remove"),
    path("<int:pk>/column/<int:revision>/<int:component>/", views.enter, name="enter"),
    path("<int:pk>/sheet.csv", views.sheet_csv, name="sheet-csv"),
    path("<int:pk>/sheet.pdf", views.sheet_pdf, name="sheet-pdf"),
]
