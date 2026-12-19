from django.apps import AppConfig


class ImportsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "imports"
    verbose_name = "Result file import"

    def ready(self):
        from results.origins import ORIGINS

        from . import selectors

        ORIGINS.register(self.name, selectors.origins, app=self.name)
