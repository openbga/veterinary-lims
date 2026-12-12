from django.urls import path

from . import views

app_name = "referrals"
urlpatterns = [
    path("", views.send_out_list, name="list"),
    path("laboratories/", views.laboratory_list, name="laboratory-list"),
    path("laboratories/new/", views.laboratory_form, name="laboratory-create"),
    path("laboratories/<int:pk>/", views.laboratory_detail, name="laboratory-detail"),
    path("laboratories/<int:pk>/edit/", views.laboratory_form, name="laboratory-edit"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/refer/", views.action, {"operation": "refer"}, name="refer"),
    path("<int:pk>/ship/", views.action, {"operation": "ship"}, name="ship"),
    path("<int:pk>/receive/", views.action, {"operation": "receive"}, name="receive"),
    path("<int:pk>/withdraw/", views.action, {"operation": "withdraw"}, name="withdraw"),
]
