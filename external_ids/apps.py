from django.apps import AppConfig


class ExternalIdsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "external_ids"
    verbose_name = "External identifiers"

    def ready(self):
        # The accession and animal lists find a record by an identifier of another system
        # (accessions.selectors.ACCESSION_SEARCHES, animals.selectors.ANIMAL_SEARCHES).
        from . import selectors

        selectors.register_searches()
