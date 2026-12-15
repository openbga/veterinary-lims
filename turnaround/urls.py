from django.urls import path

from . import views

app_name = "turnaround"
urlpatterns = [
    path("", views.worklist, name="worklist"),
    path("monthly/", views.monthly, name="monthly"),
    path("settings/", views.settings, name="settings"),
    path("settings/weekdays/", views.weekdays, name="weekdays"),
    path("settings/holidays/new/", views.holiday, name="holiday-create"),
    path("settings/holidays/<int:pk>/", views.holiday, name="holiday-edit"),
    path("settings/targets/<int:pk>/", views.target, name="target-edit"),
]
