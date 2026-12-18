from django.urls import path

from . import views

app_name = "exports"

urlpatterns = [
    path("", views.outbox, name="outbox"),
    path("targets/", views.targets, name="targets"),
    path("targets/new/", views.target_form, name="target-create"),
    path("targets/<int:pk>/", views.target, name="target"),
    path("targets/<int:pk>/edit/", views.target_form, name="target-edit"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/resend/", views.resend, name="resend"),
    path("<int:pk>/report.json", views.download, name="download"),
    path("<int:pk>/maps.json", views.download, {"maps": True}, name="maps"),
]
