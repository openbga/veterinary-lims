from django.apps import AppConfig


class ExportsConfig(AppConfig):
    name = "exports"
    verbose_name = "Export outbox"

    def ready(self):
        from reports.services import RELEASED

        from .services import record_release

        RELEASED.register("export-outbox", record_release, app=self.name)
