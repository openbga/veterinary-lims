from django.apps import AppConfig


class ResultsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "results"
    verbose_name = "Results"

    def ready(self):
        # While an order is reviewed, a correction of its accession or specimen that would change
        # what its numbers are judged from is refused (accessions.orders.
        # refuse_changing_what_was_reviewed): worked out with result entry's own function.
        from accessions.derived import register_kind_check
        from accessions.orders import register_judgement_inputs
        from accessions.receipt_checks import RECEIPT_CHECKS

        from . import case_selectors, order_images, pathology_forms  # noqa: F401
        from .findings import keep_reference_kind
        from .intervals import order_judgement_inputs

        RECEIPT_CHECKS.register(self.name, case_selectors.check_receipt, app=self.name)
        register_kind_check(keep_reference_kind, app=self.name)
        register_judgement_inputs(order_judgement_inputs, app=self.name)
        order_images.register()
