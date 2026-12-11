from django.apps import AppConfig


class ReportsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "reports"
    verbose_name = "Reports"

    def ready(self):
        # The Accessions list's filter Reviewed, not yet released (accessions.forms.LIST_FILTERS).
        from . import selectors

        selectors.register_list_filter()
        # The accession's status once a version is released (accessions.orders.REPORTED_STATUS).
        selectors.register_reported_status()
