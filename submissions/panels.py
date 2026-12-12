from django.db.models import Count, Min
from django.urls import reverse

from accessions.permissions import RECEIVE_ROLES

from .models import Submission
from .selectors import PORTAL_LIST, WAITING


def home_panel(user, roles):
    figures = PORTAL_LIST.filtered(user, WAITING).aggregate(
        waiting_requests=Count("pk"), oldest_request=Min("submitted_at")
    )
    return {**figures, "waiting_requests_url": reverse("portal_submissions:list", query=WAITING)}


def accession_panel(accession, roles):
    if not roles["user_roles"].intersection(RECEIVE_ROLES):
        return {}
    return {
        "submission_request": Submission.objects.filter(receipt__accession=accession)
        .only("number")
        .first()
    }
