from django.apps import AppConfig


class AccessionsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accessions"
    verbose_name = "Accessions"

    def ready(self):
        from . import lookups  # noqa: F401  registers the accession-animals lookup
