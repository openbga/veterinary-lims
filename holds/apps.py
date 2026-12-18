from django.apps import AppConfig


class HoldsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "holds"

    def ready(self):
        from results.reviews import RESULT_HOLDS

        from . import rules

        RESULT_HOLDS.register(self.name, rules, app=self.name)
