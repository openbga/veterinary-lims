from django.apps import AppConfig


class RunsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "runs"

    def ready(self):
        from results.sources import PROVIDERS

        from . import evidence

        # What a run says about its orders' results: waiting for acceptance, or entered again
        # after a rejection (runs.evidence).
        PROVIDERS.register(self.name, evidence, app=self.name)
