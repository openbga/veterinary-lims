"""The accession authorization contract across the staff and portal audiences."""

import datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession, AccessionCounter, AccessionSettings, Subject
from accessions.services import cancel_accession, correct_accession, update_numbering
from animals.models import Animal
from clients.models import PortalAccess
from core.models import AuditEvent

from .test_views import correct_data, receive_data, receive_url, row

pytestmark = pytest.mark.django_db

# The highest permission each audience holds. Lower levels also apply.
NUMBER = 3
RECEIVE = 2
READ = 1
NONE = 0
AUDIENCES = [
    ("admin", NUMBER),
    ("supervisor", RECEIVE),
    ("client_services", RECEIVE),
    ("technologist", READ),
    ("pathologist", READ),
    ("billing", READ),
    ("multi_role", RECEIVE),
    ("roleless", NONE),
    ("console_superuser", NONE),
    ("inactive_admin", NONE),
    ("anonymous", NONE),
    ("portal_no_grant", NONE),
    ("portal_organization", NONE),
    ("portal_site", NONE),
    ("portal_expired", NONE),
    ("portal_other_client", NONE),
]


@pytest.fixture(params=[pytest.param(row, id=row[0]) for row in AUDIENCES])
def audience(request, make_user, clinic, site, other):
    name, level = request.param
    if name == "anonymous":
        actor = AnonymousUser()
    elif name.startswith("portal_"):
        organization = other if name == "portal_other_client" else clinic
        actor = make_user(name, client=organization)
        if name != "portal_no_grant":
            ends_at = (
                timezone.now() - datetime.timedelta(days=1) if name == "portal_expired" else None
            )
            grant = PortalAccess.objects.create(
                user=actor,
                client=organization,
                whole_organization=name != "portal_site",
                ends_at=ends_at,
            )
            if name == "portal_site":
                grant.sites.add(site)
    elif name == "console_superuser":
        actor = make_user(name, is_staff=True, is_superuser=True)
    elif name == "inactive_admin":
        actor = make_user(name, "admin", is_active=False)
    elif name == "roleless":
        actor = make_user(name)
    elif name == "multi_role":
        actor = make_user(name, "billing", "supervisor")
    else:
        actor = make_user(name, name)
    return actor, level


@pytest.fixture
def record(receive, rex, site):
    received_at = timezone.now().replace(second=0, microsecond=0)
    return receive(animals=[rex.pk], submitter_site=site, received_at=received_at)


def sign_in(client, actor):
    if actor.is_authenticated:
        client.force_login(actor)


def assert_refused(response, actor, url):
    if actor.is_authenticated and actor.is_active:
        assert response.status_code == 403, url
    else:
        assert response.status_code == 302, url
        target = urlsplit(response["Location"])
        assert target.path == reverse("account_login"), url
        assert parse_qs(target.query)["next"] == [url]


def test_accession_pages_and_lookups_follow_the_audience(
    client, audience, record, receive, rex, cow, cs, clinic, farm
):
    actor, level = audience
    sign_in(client, actor)
    second = receive(submitter=farm, animals=[cow.pk])
    listing = reverse("accessions:list")
    first_detail = reverse("accessions:detail", args=[record.pk])
    second_detail = reverse("accessions:detail", args=[second.pk])
    pages = {
        listing: (READ, (record.number, second.number)),
        first_detail: (READ, (record.number, rex.number)),
        second_detail: (READ, (second.number, cow.number)),
        reverse("accessions:receive"): (RECEIVE, ("Submitting organization",)),
        receive_url(clinic): (RECEIVE, (clinic.name, "Receive accession")),
        reverse("accessions:correct", args=[record.pk]): (RECEIVE, (record.number,)),
        reverse("accessions:cancel", args=[record.pk]): (RECEIVE, (record.number,)),
        reverse("accessions:numbering"): (NUMBER, ("Number prefix",)),
    }
    for url, (required, labels) in pages.items():
        response = client.get(url)
        if level < required:
            assert_refused(response, actor, url)
        else:
            assert response.status_code == 200, url
            for label in labels:
                assert label in response.content.decode(), (url, label)

    lookups = [
        ("accession-animals", {"client": [clinic.pk, farm.pk]}, {rex.pk, cow.pk}),
        ("clients", {"q": clinic.account_number}, {clinic.pk}),
        ("active-clients", {"q": farm.account_number}, {farm.pk}),
        ("staff", {"q": cs.username}, {cs.pk}),
    ]
    for name, query, expected_ids in lookups:
        url = reverse("lookup", args=[name], query=query)
        response = client.get(url)
        if level < READ:
            assert_refused(response, actor, url)
        else:
            assert response.status_code == 200, name
            assert {item["value"] for item in response.json()["results"]} == {
                str(pk) for pk in expected_ids
            }


def accession_state():
    records = (
        Accession.objects.all(),
        AccessionCounter.objects.all(),
        AccessionSettings.objects.all(),
        Subject.objects.all(),
        Animal.objects.all(),
        AuditEvent.objects.filter(action__startswith="accession"),
    )
    return [list(rows.order_by("pk").values()) for rows in records]


def assert_attributed(action, actor, target):
    event = AuditEvent.objects.filter(action=action, object_id=str(target.pk)).latest("pk")
    assert event.actor_id == actor.pk


def test_accession_posts_follow_the_audience(client, audience, record, rex, cs, clinic):
    actor, level = audience
    sign_in(client, actor)
    detail = reverse("accessions:detail", args=[record.pk])
    reason = "Synthetic workflow check"
    receive_target = receive_url(clinic)
    correct_target = reverse("accessions:correct", args=[record.pk])
    cancel_target = reverse("accessions:cancel", args=[record.pk])
    numbering_target = reverse("accessions:numbering")

    before = accession_state()
    receipt = client.post(
        receive_target, receive_data(cs, clinic, record.received_at, animals=[rex.pk])
    )
    if level >= RECEIVE:
        saved = Accession.objects.exclude(pk=record.pk).get()
        assert receipt.status_code == 302
        assert receipt["Location"] == reverse("accessions:detail", args=[saved.pk])
        assert saved.subjects.get().animal_id == rex.pk
        assert_attributed("accession.received", actor, saved)
    else:
        assert_refused(receipt, actor, receive_target)
        assert accession_state() == before

    before = accession_state()
    correction = client.post(
        correct_target, correct_data(record, client_reference="SYN-CORRECTED", reason=reason)
    )
    if level >= RECEIVE:
        assert correction.status_code == 302
        assert correction["Location"] == detail
        record.refresh_from_db()
        assert record.client_reference == "SYN-CORRECTED"
        assert_attributed("accession.corrected", actor, record)
    else:
        assert_refused(correction, actor, correct_target)
        assert accession_state() == before

    before = accession_state()
    cancellation = client.post(
        cancel_target, {"expected_revision": record.revision, "reason": reason}
    )
    if level >= RECEIVE:
        assert cancellation.status_code == 302
        assert cancellation["Location"] == detail
        record.refresh_from_db()
        assert record.is_cancelled
        assert_attributed("accession.cancelled", actor, record)
    else:
        assert_refused(cancellation, actor, cancel_target)
        assert accession_state() == before

    before = accession_state()
    numbering = client.post(
        numbering_target, {"expected_revision": 1, "number_prefix": "SYN", "reason": reason}
    )
    if level >= NUMBER:
        assert numbering.status_code == 302
        assert numbering["Location"] == reverse("accessions:list")
        settings = AccessionSettings.objects.get()
        assert settings.number_prefix == "SYN"
        assert_attributed("accession_numbering.updated", actor, settings)
    else:
        assert_refused(numbering, actor, numbering_target)
        assert accession_state() == before


def test_accession_non_saving_endpoints_on_post(client, audience, record, clinic):
    actor, level = audience
    sign_in(client, actor)
    before = accession_state()
    for url in (
        reverse("accessions:list"),
        reverse("accessions:detail", args=[record.pk]),
    ):
        response = client.post(url)
        if level >= READ:
            assert response.status_code == 200, url
            assert record.number in response.content.decode(), url
        else:
            assert_refused(response, actor, url)

    start = reverse("accessions:receive")
    response = client.post(start, {"submitter": clinic.pk})
    if level >= RECEIVE:
        assert response.status_code == 200
        assert "accessions/receive_start.html" in [template.name for template in response.templates]
        assert not response.context["form"].is_bound
    else:
        assert_refused(response, actor, start)

    lookup = reverse("lookup", args=["accession-animals"], query={"client": clinic.pk})
    response = client.post(lookup)
    if actor.is_authenticated and actor.is_active:
        assert response.status_code == 405
        assert response["Allow"] == "GET"
    else:
        assert_refused(response, actor, lookup)
    assert accession_state() == before


@pytest.mark.parametrize(
    ("action", "value", "expected_names"),
    [
        pytest.param("add_animal", "1", ["First animal", "Second animal", None], id="add"),
        pytest.param("remove_animal", "0", ["Second animal"], id="remove"),
    ],
)
def test_receive_animal_row_postbacks_follow_the_audience(
    client, audience, record, rex, cs, clinic, action, value, expected_names
):
    actor, level = audience
    sign_in(client, actor)
    data = receive_data(
        cs,
        clinic,
        record.received_at,
        animals=[rex.pk],
        client_reference="SYN-ROW-POSTBACK",
        **row(0, name="First animal", client=clinic.pk, species=rex.species_id, sex="male"),
        **row(1, name="Second animal", client=clinic.pk, species=rex.species_id, sex="female"),
        **{"animal-TOTAL_FORMS": "2", action: value},
    )
    before = accession_state()
    target = receive_url(clinic)
    response = client.post(target, data)
    if level >= RECEIVE:
        assert response.status_code == 200
        form = response.context["form"]
        formset = response.context["formset"]
        assert form.is_bound and formset.is_bound
        assert form["client_reference"].value() == "SYN-ROW-POSTBACK"
        assert formset.total_form_count() == len(expected_names)
        assert [form["name"].value() for form in formset] == expected_names
    else:
        assert_refused(response, actor, target)
    assert accession_state() == before


def test_revoking_the_receive_role_refuses_an_open_correction(client, make_user, record):
    actor = make_user("revoked-receiver", "supervisor", "billing")
    client.force_login(actor)
    correction = reverse("accessions:correct", args=[record.pk])
    opened = client.get(correction)
    assert opened.status_code == 200
    expected_revision = opened.context["form"]["expected_revision"].value()
    assert expected_revision == record.revision

    actor.groups.remove(actor.groups.get(name="supervisor"))
    before = accession_state()
    assert client.get(reverse("accessions:detail", args=[record.pk])).status_code == 200
    data = correct_data(record, expected_revision=expected_revision, client_reference="SYN-REVOKED")
    assert_refused(client.post(correction, data), actor, correction)
    with pytest.raises(PermissionDenied):
        correct_accession(
            actor=actor,
            accession_id=record.pk,
            expected_revision=expected_revision,
            reason=data["reason"],
            client_reference=data["client_reference"],
        )
    assert accession_state() == before


def test_accession_services_enforce_the_same_audience(audience, record, receive, rex):
    actor, level = audience
    reason = "Synthetic workflow check"
    if level >= RECEIVE:
        saved = receive(actor=actor, animals=[rex.pk])
        assert saved.created_by_id == actor.pk
        assert_attributed("accession.received", actor, saved)
        corrected = correct_accession(
            actor=actor,
            accession_id=record.pk,
            expected_revision=record.revision,
            reason=reason,
            client_reference="SYN-CORRECTED",
        )
        assert corrected.client_reference == "SYN-CORRECTED"
        assert_attributed("accession.corrected", actor, corrected)
        cancelled = cancel_accession(
            actor=actor, accession_id=record.pk, expected_revision=corrected.revision, reason=reason
        )
        assert cancelled.cancelled_by_id == actor.pk
        assert_attributed("accession.cancelled", actor, cancelled)
    else:
        before = accession_state()
        with pytest.raises(PermissionDenied):
            receive(actor=actor, animals=[rex.pk])
        with pytest.raises(PermissionDenied):
            correct_accession(
                actor=actor,
                accession_id=record.pk,
                expected_revision=record.revision,
                reason=reason,
                client_reference="SYN-CORRECTED",
            )
        with pytest.raises(PermissionDenied):
            cancel_accession(
                actor=actor,
                accession_id=record.pk,
                expected_revision=record.revision,
                reason=reason,
            )
        assert accession_state() == before

    prefix_change = {
        "actor": actor,
        "expected_revision": 1,
        "number_prefix": "SYN",
        "reason": reason,
    }
    if level >= NUMBER:
        settings = update_numbering(**prefix_change)
        assert settings.number_prefix == "SYN"
        assert_attributed("accession_numbering.updated", actor, settings)
    else:
        before = accession_state()
        with pytest.raises(PermissionDenied):
            update_numbering(**prefix_change)
        assert accession_state() == before
