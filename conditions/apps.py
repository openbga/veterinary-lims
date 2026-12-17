from django.apps import AppConfig


class ConditionsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "conditions"

    def ready(self):
        from results.review_seed import REVIEW_EXAMPLES
        from results.reviews import ACCEPTED, BEFORE_ACCEPTANCE

        from .seed import demonstration
        from .services import hold_policy, record_matches

        BEFORE_ACCEPTANCE.register(self.name, hold_policy, app=self.name)
        ACCEPTED.register(self.name, record_matches, app=self.name)
        REVIEW_EXAMPLES.register(self.name, demonstration, app=self.name)
