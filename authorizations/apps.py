from django.apps import AppConfig


class AuthorizationsConfig(AppConfig):
    name = "authorizations"
    verbose_name = "Staff authorizations"

    def ready(self):
        from . import lookups  # noqa: F401
