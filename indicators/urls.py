from django.urls import path

from . import views

app_name = "indicators"

urlpatterns = [
    path("", views.overview, name="overview"),
    path("history/", views.history, name="history"),
    path("history/<int:pk>/", views.revision, name="revision"),
    path("history/<int:pk>/recount/", views.recount, name="recount"),
    path("records/<str:month>/<slug:measure>/", views.records, name="records"),
]
