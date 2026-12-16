from django.urls import path

from . import views

app_name = "custody"
urlpatterns = [
    path("<int:pk>/mark/", views.mark, name="mark"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/record.pdf", views.pdf, name="pdf"),
    path("<int:pk>/specimens/<int:specimen_id>/record/", views.record, name="record"),
    path(
        "<int:pk>/specimens/<int:specimen_id>/correct/<int:event_id>/",
        views.correct,
        name="correct",
    ),
    path(
        "<int:pk>/specimens/<int:specimen_id>/handover/<int:event_id>/",
        views.handover,
        name="handover",
    ),
]
