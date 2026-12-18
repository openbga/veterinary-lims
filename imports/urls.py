from django.urls import path

from . import views

app_name = "imports"
urlpatterns = [
    path("mappings/", views.mapping_list, name="mappings"),
    path("mappings/new/", views.mapping_new, name="mapping-new"),
    path("mappings/<int:pk>/", views.mapping_detail, name="mapping"),
    path("mappings/<int:pk>/edit/", views.mapping_edit, name="mapping-edit"),
    path("runs/<int:pk>/", views.import_file, name="import"),
    path("files/<int:pk>/", views.file_detail, name="file"),
    path("files/<int:pk>/original", views.file_download, name="file-download"),
]
