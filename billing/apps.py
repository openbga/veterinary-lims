from django.apps import AppConfig


class BillingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "billing"

    def ready(self):
        from accessions import orders, services
        from reports.services import RELEASED

        from . import (
            charges,
            dashboard_filters,
            lookups,  # noqa: F401  Register the billing-only payer lookup.
            pricing,
        )

        dashboard_filters.register(self.name)

        for registry, callback in (
            (orders.BEFORE_PLACEMENT, pricing.hold_lists),
            (orders.ORDERS_PLACED, charges._placed),
            (orders.ORDER_CANCELLED, charges._cancelled_order),
            (services.ACCESSION_CANCELLED, charges._cancelled_accession),
            (services.ACCESSION_CORRECTED, charges._corrected),
            (RELEASED, charges._released),
        ):
            registry.register(self.name, callback, app=self.name)
