from django.urls import path

from . import views

app_name = "billing"
urlpatterns = [
    path("prices/", views.prices, name="prices"),
    path("prices/new/", views.publish, name="publish"),
    path("prices/<int:pk>/", views.price, name="price"),
    path("charges/", views.charges, name="charges"),
    path("charges/<int:pk>/", views.accession, name="accession"),
    path("charges/<int:pk>/new/", views.entry, name="add"),
    path("charges/<int:pk>/<int:charge_id>/price/", views.entry, name="resolve"),
]
