from django.urls import path

from . import views
from .models import Action

app_name = "conditions"

urlpatterns = [
    path("", views.match_list, name="match-list"),
    path("<int:pk>/", views.match_detail, name="match-detail"),
    path(
        "<int:pk>/record/",
        views.notification,
        {"action": Action.RECORD},
        name="notification-record",
    ),
    path(
        "<int:pk>/correct/",
        views.notification,
        {"action": Action.CORRECT},
        name="notification-correct",
    ),
    path(
        "<int:pk>/withdraw/",
        views.notification,
        {"action": Action.WITHDRAW},
        name="notification-withdraw",
    ),
    path("list/", views.condition_list, name="condition-list"),
    path("list/new/", views.component_list, name="component-list"),
    path("list/new/<int:component_id>/", views.publish, name="condition-create"),
    path("list/<int:pk>/", views.condition_detail, name="condition-detail"),
    path("list/<int:pk>/revise/", views.publish, name="condition-revise"),
    path("list/<int:pk>/retire/", views.retire, name="condition-retire"),
]
