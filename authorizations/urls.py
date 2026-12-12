from django.urls import path

from . import views

app_name = "authorizations"

urlpatterns = [
    path("", views.register, name="register"),
    path("new/", views.grant, name="grant"),
    path("notice/", views.notice, name="notice"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/withdraw/", views.withdraw, name="withdraw"),
]
