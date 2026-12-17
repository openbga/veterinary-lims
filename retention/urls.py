from django.urls import path

from . import views
from .models import Kind

app_name = "retention"
urlpatterns = [
    path("", views.specimen_list, name="queue"),
    path("classes/", views.class_list, name="classes"),
    path("classes/<int:pk>/", views.class_detail, name="class-detail"),
    path("classes/<int:pk>/set/", views.change, {"action": "set-class"}, name="set-class"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/location/", views.change, {"action": Kind.LOCATION}, name="location"),
    path(
        "<int:pk>/correct-location/",
        views.change,
        {"action": Kind.CORRECTION},
        name="correct-location",
    ),
    path("<int:pk>/review/", views.change, {"action": "review"}, name="review"),
    path("<int:pk>/disposal/", views.change, {"action": Kind.DISPOSAL}, name="disposal"),
    path("<int:pk>/withdraw/", views.change, {"action": Kind.WITHDRAWAL}, name="withdraw"),
]
