from django.apps import AppConfig


class CatalogConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "catalog"
    verbose_name = "Catalog"

    def ready(self):
        # Files of a method's evidence go through the attachments app (catalog.method_files).
        from .method_files import register

        register()
