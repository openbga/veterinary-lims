from django.apps import AppConfig


class AnimalsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "animals"
    verbose_name = "Species and animals"

    def ready(self):
        from . import group_lookups  # noqa: F401  register the group form's premises lookup
