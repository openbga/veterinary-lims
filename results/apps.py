from django.apps import AppConfig


class ResultsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "results"
    verbose_name = "Results"

    def ready(self):
        # While an order is reviewed, a correction of its accession or specimen that would change
        # what its numbers are judged from is refused (accessions.orders.
        # refuse_changing_what_was_reviewed): worked out with result entry's own function.
        from accessions.orders import register_judgement_inputs

        from .intervals import order_judgement_inputs

        register_judgement_inputs(order_judgement_inputs, app=self.name)
