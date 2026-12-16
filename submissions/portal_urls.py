from django.urls import path

from . import views

app_name = "portal_submissions"

urlpatterns = [
    path("", views.request_list, {"portal": True}, name="list"),
    path("new/", views.edit, {"portal": True}, name="new"),
    path("<int:pk>/", views.detail, {"portal": True}, name="detail"),
    path("<int:pk>/requisition/", views.requisition, {"portal": True}, name="pdf"),
]
