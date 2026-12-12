from django.apps import AppConfig


class ReportsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "reports"
    verbose_name = "Reports"

    def ready(self):
        # The Accessions list's filter Reviewed, not yet released (accessions.forms.LIST_FILTERS).
        from accessions.add_ons import REPORT_READERS
        from accessions.orders import AMENDMENT_ORDERS
        from results.corrections import NEEDS_CORRECTION, READERS

        from . import add_ons, amendments, selectors

        REPORT_READERS.register(self.name, add_ons.report_state, app=self.name)
        AMENDMENT_ORDERS.register(self.name, amendments.amendment_orders, app=self.name)
        READERS.register(self.name, amendments.correction_of, app=self.name)
        NEEDS_CORRECTION.register(self.name, amendments.needs_correction, app=self.name)

        selectors.register_list_filter(app=self.name)
        # The Specimens list's filter Final report (accessions.specimen_list.LIST_FILTERS), which
        # narrows Deviations without client consultation (reports.dashboard).
        selectors.register_specimen_filter(app=self.name)
        # The accession's status once a version is released (accessions.orders.REPORTED_STATUS).
        selectors.register_reported_status(app=self.name)
