from django.urls import path

from . import views

app_name = "results"

urlpatterns = [
    path("worklists/", views.worklist_index, name="worklists"),
    path("worklists/<int:pk>/", views.worklist, name="worklist"),
    path("orders/<int:pk>/", views.order_page, name="order"),
    path("orders/<int:pk>/enter/", views.enter, name="enter"),
    path("orders/<int:pk>/comment/", views.comment, name="comment"),
    path("orders/<int:pk>/complete/", views.complete, name="complete"),
]
