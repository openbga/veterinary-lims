from django.urls import path

from . import views

app_name = "submissions"

urlpatterns = [
    path("", views.request_list, name="list"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/receive/", views.edit, name="receive"),
    path("<int:pk>/requisition/", views.requisition, name="pdf"),
]
