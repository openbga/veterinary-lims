from django.urls import path

from . import views

app_name = "holds"
urlpatterns = [
    path("", views.register, name="register"),
    path("new/test/", views.change, name="place"),
    path("new/orders/", views.change, {"scope": "orders"}, name="place-orders"),
    path("new/run/", views.change, {"scope": "run"}, name="place-run"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/lift/", views.change, name="lift"),
    path("affected/", views.affected, name="affected"),
    path("affected/<int:pk>/", views.recipients, name="recipients"),
]
