"""The accession panel receives effective roles from the page's one reading."""

from django.apps import apps
from django.db.models import Count, Q

from .selectors import _lines


def accession_panel(accession, roles):
    if "billing" not in roles["user_roles"] or not apps.is_installed("billing"):
        return {}
    counts = (
        _lines()
        .filter(accession=accession)
        .aggregate(
            total=Count("pk"),
            missing=Count("pk", filter=Q(state="missing")),
            ready=Count("pk", filter=Q(state="ready")),
        )
    )
    return {"billing_counts": counts}
