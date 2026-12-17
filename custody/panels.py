"""Only the status and link belong on the accession. The private record has its own access log."""

from django.apps import apps

from accessions.permissions import RECEIVE_ROLES
from accessions.specimen_permissions import RECORD_ROLES


def accession_panel(accession, roles):
    held = roles["user_roles"]
    if not held.intersection(RECORD_ROLES) or not apps.is_installed("custody"):
        return {}
    from .models import LegalCase

    return {
        "legal_case": LegalCase.objects.only("pk").filter(pk=accession.pk).first(),
        "can_mark_case": bool(held.intersection(RECEIVE_ROLES)),
    }
