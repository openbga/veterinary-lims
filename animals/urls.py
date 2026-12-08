from django.urls import path

from . import views

app_name = "animals"
urlpatterns = [
    path("", views.species_list, name="species-list"),
    path("new/", views.species_create, name="species-create"),
    path("<int:pk>/", views.species_detail, name="species-detail"),
    path("<int:pk>/edit/", views.species_edit, name="species-edit"),
    path("<int:pk>/breeds/new/", views.breed_edit, name="breed-create"),
    path("<int:pk>/breeds/<int:breed_pk>/", views.breed_edit, name="breed-edit"),
]
