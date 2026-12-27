"""Additional report recipients and the immutable record of each release and dispatch."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN


def party_label(party):
    """Staff distinguish namesakes by account or site code, otherwise by record number."""
    if party is None:
        return ""
    code = getattr(party, "account_number", "") or getattr(party, "code", "")
    return f"{party.name} ({code or f'#{party.pk}'})"


def _recipient_label(organization, site, contact):
    parts = [organization]
    if site:
        parts.append(f"Site {site}")
    if contact:
        parts.append(f"Contact {contact}")
    return " · ".join(parts)


class DeliveryMethod(models.TextChoices):
    PORTAL = "portal", "Portal"
    MAIL = "mail", "Mail"
    FAX = "fax", "Fax"


class ReportRecipient(models.Model):
    """A direction for future releases. A replacement always has a fresh identity."""

    accession = models.ForeignKey(
        "accessions.Accession", on_delete=models.PROTECT, related_name="report_recipients"
    )
    organization = models.ForeignKey(
        "clients.Client", on_delete=models.PROTECT, related_name="report_recipients"
    )
    contact = models.ForeignKey(
        "clients.ClientContact", null=True, on_delete=models.PROTECT, related_name="+"
    )
    site = models.ForeignKey(
        "clients.ClientSite", null=True, on_delete=models.PROTECT, related_name="+"
    )
    method = models.CharField(max_length=6, choices=DeliveryMethod.choices)
    destination = models.CharField(max_length=500, blank=True)
    # Optional: for example who asked for this recipient. Kept with the direction.
    note = models.CharField(max_length=500, blank=True)
    after_number = models.PositiveIntegerField()
    added_at = models.DateTimeField(default=timezone.now)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    replaces = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, related_name="replacement"
    )

    @property
    def organization_label(self):
        return party_label(self.organization)

    @property
    def site_label(self):
        return party_label(self.site)

    @property
    def contact_label(self):
        return party_label(self.contact)

    @property
    def label(self):
        return _recipient_label(self.organization_label, self.site_label, self.contact_label)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(method=DeliveryMethod.PORTAL, destination="")
                | Q(
                    method__in=(DeliveryMethod.MAIL, DeliveryMethod.FAX),
                    destination__regex=NOT_BLANK_PATTERN,
                ),
                name="report_recipient_destination",
            ),
        ]


class RecipientRevocation(models.Model):
    """Stop every release under one direction. Retain its original version range."""

    recipient = models.OneToOneField(
        ReportRecipient, on_delete=models.PROTECT, related_name="revocation"
    )
    through_number = models.PositiveIntegerField()
    revoked_at = models.DateTimeField(default=timezone.now)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.CharField(max_length=500)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(reason__regex=NOT_BLANK_PATTERN), name="report_revocation_reason"
            )
        ]


class ReportDelivery(models.Model):
    """This recipient's copy. Keep names as released. Its route and destination cannot change."""

    version = models.ForeignKey(
        "ReportVersion", on_delete=models.PROTECT, related_name="deliveries"
    )
    recipient = models.ForeignKey(
        ReportRecipient, on_delete=models.PROTECT, related_name="deliveries"
    )
    organization_name = models.CharField(max_length=160)
    contact_name = models.CharField(max_length=160, blank=True)
    site_name = models.CharField(max_length=160, blank=True)

    # Directory codes may have changed since release. The original keys remain stable.
    @property
    def organization_label(self):
        return f"{self.organization_name} (#{self.recipient.organization_id})"

    @property
    def site_label(self):
        return f"{self.site_name} (#{self.recipient.site_id})" if self.site_name else ""

    @property
    def contact_label(self):
        return f"{self.contact_name} (#{self.recipient.contact_id})" if self.contact_name else ""

    @property
    def label(self):
        return _recipient_label(self.organization_label, self.site_label, self.contact_label)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["version", "recipient"], name="report_delivery_once")
        ]


class ReportDispatch(models.Model):
    """The signed-in sender records a manual dispatch. The application sends no mail or fax."""

    delivery = models.OneToOneField(
        ReportDelivery, on_delete=models.PROTECT, related_name="dispatch"
    )
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    sent_at = models.DateTimeField()
    recorded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(sent_at__lte=models.F("recorded_at")), name="report_dispatch_time"
            )
        ]
