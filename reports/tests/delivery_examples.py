"""Synthetic report delivery examples for browser journeys, using the regular services."""

from accessions.models import Accession
from accounts.models import User
from reports import recipients
from reports.content import content_sha256, read_accession
from reports.models import ReportVersion
from reports.services import ReleaseClaim, release_report


def grant(actor, accession, organization, method="portal", **options):
    accession.refresh_from_db()
    target = options.get("replaces_id")
    token = recipients.edit_token(actor, accession, "replace" if target else "add", target)
    return recipients.add_recipient(
        actor=actor,
        accession_id=accession.pk,
        organization_id=organization.pk,
        shown=options.pop("shown", token),
        method=method,
        **options,
    )


def revoke(actor, accession, recipient, **options):
    accession.refresh_from_db()
    token = recipients.edit_token(actor, accession, "revoke", recipient.pk)
    return recipients.revoke_recipient(
        actor=actor,
        accession_id=accession.pk,
        recipient_id=recipient.pk,
        shown=options.pop("shown", token),
        reason=options.pop("reason", "Sharing ended."),
        **options,
    )


def current_claim(accession):
    return ReleaseClaim(
        content_sha256(read_accession(accession.pk).content),
        ReportVersion.objects.filter(accession=accession).count(),
        recipients.preview(accession.pk).digest,
    )


def publish(actor, accession, shown=None):
    return release_report(
        actor=actor, accession_id=accession.pk, shown=shown or current_claim(accession)
    ).version


def pending_delivery():
    """Start with the seeded practice's reviewed accession and its first report."""
    accession = Accession.objects.get(client_reference="CAH-8821")
    actor = User.objects.get(username="demo_client_services")
    organization = User.objects.get(username="demo_client_farm").client
    route = grant(actor, accession, organization, "mail", destination="18 Example Lane, Sample, IL")
    version = publish(User.objects.get(username="demo_pathologist"), accession)
    return version.deliveries.get(recipient=route)
