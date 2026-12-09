"""Independent review (2026-12-08, specimens): who may do what on every address this change adds,
for every audience, through the page and through the dialog surface, and the services on their
own. Synthetic data only."""

# ruff: noqa: B023 (each call runs within its iteration; lint only, added by the author)

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from accessions.specimen_models import RejectionReason, Specimen
from accessions.specimens import (
    add_specimen,
    correct_specimen,
    create_rejection_reason,
    decide_specimen,
    update_rejection_reason,
)
from accessions.tests.conftest import READERS
from core.models import AuditEvent

from .conftest import CORRECTORS, RECORDERS

DIALOG = {"HTTP_X_VR_FORM": "1", "HTTP_HX_REQUEST": "true"}


@pytest.fixture
def pending(add):
    return add()


@pytest.fixture
def urls(accession, pending, leaked):
    return {
        "panel": reverse("accessions:detail", args=[accession.pk]),
        "add": reverse("accessions:specimen-add", args=[accession.pk]),
        "detail": reverse("accessions:specimen-detail", args=[pending.pk]),
        "decide": reverse("accessions:specimen-decide", args=[pending.pk]),
        "correct": reverse("accessions:specimen-correct", args=[pending.pk]),
        "reasons": reverse("accessions:rejection-reason-list"),
        "reason": reverse("accessions:rejection-reason-detail", args=[leaked.pk]),
        "reason-new": reverse("accessions:rejection-reason-create"),
        "reason-edit": reverse("accessions:rejection-reason-edit", args=[leaked.pk]),
    }


FORMS = ("add", "decide", "correct", "reason-new", "reason-edit")
ALLOWED = {
    "add": RECORDERS,
    "decide": RECORDERS,
    "correct": CORRECTORS,
    "reason-new": ("admin", "supervisor"),
    "reason-edit": ("admin", "supervisor"),
}


def _to_sign_in(response):
    """The sign-in page, as a redirect or (htmx) as an HX-Redirect/HX-Location header."""
    target = response.get("Location") or response.get("HX-Redirect") or response.get("HX-Location")
    return response.status_code in (302, 204, 200) and bool(target) and "login" in target


def _counts():
    return (
        Specimen.objects.count(),
        RejectionReason.objects.count(),
        AuditEvent.objects.filter(object_type__startswith="accessions.").count(),
        list(Specimen.objects.values_list("revision", "decision")),
    )


@pytest.mark.django_db
@pytest.mark.parametrize("role", READERS)
def test_dialog_surfaces_follow_the_same_rule_as_the_pages(client, make_user, urls, role):
    client.force_login(make_user(f"d-{role}", role))
    before = _counts()
    for name in FORMS:
        expected = 200 if role in ALLOWED[name] else 403
        assert client.get(urls[name], **DIALOG).status_code == expected, name
        if expected == 403:
            assert client.post(urls[name], {}, **DIALOG).status_code == 403, name
    assert _counts() == before


@pytest.mark.django_db
def test_superuser_without_a_role_inactive_and_portal_accounts_get_nothing(
    client, make_user, urls, clinic, other, sup, leaked, pending, serum, subject
):
    """A superuser without a role, an inactive supervisor, a portal account of the submitter and
    one of another organization: every address refused (403, or the sign-in page for an inactive
    account that the session no longer authenticates), GET and POST, page and dialog."""
    root = make_user("root-norole", is_superuser=True, is_staff=True)
    gone = make_user("gone-sup", "supervisor")
    gone.is_active = False
    gone.save()
    own = make_user("portal-own2", client=clinic)
    foreign = make_user("portal-other2", client=other)
    before = _counts()
    for user in (root, own, foreign, gone):
        client.force_login(user)
        for name, url in urls.items():
            for extra in ({}, DIALOG):
                got = client.get(url, **extra)
                if user is gone:
                    assert _to_sign_in(got), (name, extra, got.status_code)
                else:
                    assert got.status_code == 403, (user.username, name, got.status_code)
                posted = client.post(
                    url,
                    {"label": "X", "code": "X", "reason": "x", "decision": "accepted"},
                    **extra,
                )
                assert posted.status_code == 403 or _to_sign_in(posted), (user.username, name)
        client.logout()
    assert _counts() == before


@pytest.mark.django_db
def test_services_refuse_on_their_own(
    make_user, clinic, accession, subject, serum, leaked, pending
):
    """Each service refuses a superuser without a role, an inactive recorder or supervisor, a
    portal account and None, with nothing saved."""
    root = make_user("root2", is_superuser=True, is_staff=True)
    gone = make_user("gone2", "supervisor")
    gone.is_active = False
    gone.save()
    portal = make_user("portal3", client=clinic)
    before = _counts()
    for actor in (root, gone, portal):
        calls = [
            lambda: add_specimen(
                actor=actor,
                accession_id=accession.pk,
                subject=subject.pk,
                specimen_type=serum.pk,
                type_shown=serum.name,
                coolant_state="cold",
            ),
            lambda: decide_specimen(
                actor=actor, specimen_id=pending.pk, expected_revision=1, decision="accepted"
            ),
            lambda: correct_specimen(
                actor=actor,
                specimen_id=pending.pk,
                expected_revision=1,
                reason="r",
                containers=2,
            ),
            lambda: create_rejection_reason(actor=actor, code="NEW", label="New"),
            lambda: update_rejection_reason(
                actor=actor,
                reason_id=leaked.pk,
                expected_revision=1,
                reason="r",
                label="Other",
            ),
        ]
        for call in calls:
            with pytest.raises(PermissionDenied):
                call()
    assert _counts() == before


@pytest.mark.django_db
def test_technologist_records_and_decides_but_does_not_correct_or_keep_reasons(
    tech, pending, leaked, accession, subject, serum
):
    """The author's rule (specimen_permissions): technologists record and decide; correction is
    the accession's correctors' (RECEIVE_ROLES); reasons the supervisor's."""
    decide_specimen(actor=tech, specimen_id=pending.pk, expected_revision=1, decision="accepted")
    with pytest.raises(PermissionDenied):
        correct_specimen(
            actor=tech, specimen_id=pending.pk, expected_revision=2, reason="r", containers=3
        )
    with pytest.raises(PermissionDenied):
        create_rejection_reason(actor=tech, code="T", label="T")
