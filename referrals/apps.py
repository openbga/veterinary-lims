from django.apps import AppConfig
from django.urls import reverse


class ReferralsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "referrals"

    def ready(self):
        from accessions.add_ons import RECEIPT_CHECKS
        from accessions.permissions import can_receive
        from attachments import owners
        from results.sources import PROVIDERS

        from . import evidence, services
        from .models import Referral

        owners.register(
            Referral._meta.label_lower,
            readable=evidence.readable,
            attachable=lambda actor, row: bool(row.received_on) and can_receive(actor),
            page_url=lambda row, user: reverse("referrals:detail", args=[row.order_id]),
            staff_only=True,
            change_key=services._CHANGE,
        )
        PROVIDERS.register(self.name, evidence, app=self.name)
        RECEIPT_CHECKS.register(self.name, evidence.check_receipt, app=self.name)
