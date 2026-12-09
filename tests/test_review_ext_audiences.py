"""Expected access to external identifiers through staff pages and domain services."""

import re

import pytest
from django.contrib.auth.models import AnonymousUser, Group
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.services import receive_accession
from accessions.specimens import add_specimen
from accounts.models import User
from animals.models import Animal, Species
from catalog.models import SpecimenType
from clients.models import Client, PortalAccess
from core.models import AuditEvent
from external_ids import services
from external_ids.models import ExternalIdentifier, ExternalSystem

pytestmark = pytest.mark.django_db

READERS = ("admin", "supervisor", "client_services", "technologist", "pathologist", "billing")
RECEIVERS = ("admin", "supervisor", "client_services")
CHANGERS = {
    "accession": RECEIVERS,
    "animal": (*RECEIVERS, "technologist"),
    "specimen": RECEIVERS,
}
SYSTEM_KEEPERS = ("admin", "supervisor")
AUDIENCES = (
    *READERS,
    "no-role",
    "superuser-only",
    "portal-own",
    "portal-other",
    "inactive",
    "anonymous",
)
PAGE_ROUTES = {
    "accession": "accessions:detail",
    "animal": "animal:detail",
    "specimen": "accessions:specimen-detail",
}
ORIGINAL = "REVIEW-VISIT-140"
ADDITION = "REVIEW-VISIT-141"
CORRECTION = "REVIEW-VISIT-142"
REASON = "Synthetic intake record checked"
NEW_SYSTEM = {"code": "AUD-NEW", "name": "Example Referral System", "scheme": "Referral number"}
RENAMED_SYSTEM = "Example Practice Register"


@pytest.fixture
def system():
    return ExternalSystem.objects.create(
        code="AUD-VISIT", name="Example Visit Register", scheme="Visit number"
    )


@pytest.fixture(params=AUDIENCES)
def audience(request):
    return request.param


@pytest.fixture
def account(audience, client_org):
    if audience == "anonymous":
        return AnonymousUser()
    extra = {}
    if audience == "portal-own":
        extra["client"] = client_org
    elif audience == "portal-other":
        extra["client"] = Client.objects.create(name="Example Farm", account_number="EXFARM")
    elif audience == "superuser-only":
        extra.update(is_staff=True, is_superuser=True)
    elif audience == "inactive":
        extra["is_active"] = False
    user = User.objects.create_user(audience, f"{audience}@example.invalid", **extra)
    if audience in READERS or audience == "inactive":
        role = "admin" if audience == "inactive" else audience
        user.groups.add(Group.objects.get_or_create(name=role)[0])
    if user.client_id:
        PortalAccess.objects.create(user=user, client=user.client, whole_organization=True)
    return user


@pytest.fixture(params=CHANGERS)
def kind(request):
    return request.param


@pytest.fixture
def intake(kind, client_org, staff):
    receiver = staff("example-receiver", "client_services")
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    specimen_type = None
    if kind == "specimen":
        specimen_type = SpecimenType.objects.create(
            code="SERUM", name="Serum", container="Red-top tube", coolant="cold_packs"
        )

    def make(number):
        animal = Animal.objects.create(number=number, client=client_org, species=dog)
        if kind == "animal":
            return animal
        accession = receive_accession(
            actor=receiver,
            submitter_id=client_org.pk,
            route="courier",
            collected_on=laboratory_today(),
            animals=[animal],
        )
        if specimen_type is None:
            return accession
        return add_specimen(
            actor=receiver,
            accession_id=accession.pk,
            subject=accession.subjects.get().pk,
            specimen_type=specimen_type.pk,
            type_shown=specimen_type.name,
            coolant_state="cold",
            decision="accepted",
        )

    return make, receiver


@pytest.fixture
def identified_record(kind, system, intake):
    make, receiver = intake
    record = make("AN-000901")
    existing = services.add_identifier(
        actor=receiver,
        kind=kind,
        record_id=record.pk,
        system=system.pk,
        system_shown=str(system),
        value=ORIGINAL,
    )
    return record, existing


def _state():
    return (
        list(ExternalIdentifier.objects.order_by("pk").values()),
        list(ExternalSystem.objects.order_by("pk").values()),
        list(
            AuditEvent.objects.filter(object_type__startswith="external_ids.")
            .order_by("pk")
            .values()
        ),
    )


def _assert_denied(response, audience, *private_values):
    if audience in ("anonymous", "inactive"):
        assert response.status_code == 302
        assert response["Location"].split("?", 1)[0] == reverse("account_login")
    else:
        assert response.status_code in (403, 404)
    for value in private_values:
        assert value.encode() not in response.content


def _assert_link(response, url, visible):
    assert (f'href="{url}"'.encode() in response.content) == visible


def _login(client, account):
    if account.is_authenticated:
        client.force_login(account)


def _shown(response):
    shown = re.search(rb'name="shown" value="([^"]+)"', response.content)
    assert shown is not None
    return shown.group(1).decode()


def _assert_read_only_post(client, audience, url, data, *visible_values):
    response = client.post(url, data)
    if audience in READERS:
        assert response.status_code in (200, 405)
        if response.status_code == 200:
            for value in visible_values:
                assert value.encode() in response.content
    else:
        _assert_denied(response, audience, *visible_values)


def test_identifier_pages_and_record_panel(
    client, account, audience, identified_record, kind, system
):
    record, existing = identified_record
    record_url = reverse(PAGE_ROUTES[kind], args=[record.pk])
    detail_url = reverse("external_ids:detail", args=[existing.pk])
    find_url = reverse("external_ids:find", query={"q": "review-visit"})
    add_url = reverse("external_ids:add", args=[kind, record.pk])
    correct_url = reverse("external_ids:correct", args=[existing.pk])
    end_url = reverse("external_ids:end", args=[existing.pk])
    _login(client, account)
    may_change = audience in CHANGERS[kind]

    before = _state()
    find, detail, panel = (client.get(url) for url in (find_url, detail_url, record_url))
    if audience in READERS:
        for response in (find, detail, panel):
            assert response.status_code == 200
            assert ORIGINAL.encode() in response.content
        _assert_link(find, detail_url, True)
        assert b'id="external-identifiers-heading"' in panel.content
        _assert_link(panel, detail_url, True)
        _assert_link(panel, add_url, may_change)
        for url in (correct_url, end_url):
            _assert_link(detail, url, may_change)
            _assert_link(panel, url, may_change)
    else:
        for response in (find, detail, panel):
            _assert_denied(response, audience, ORIGINAL, system.name)

    change_data = {"value": CORRECTION, "reason": REASON, "expected_revision": 1}
    for url in (find_url, detail_url, record_url):
        _assert_read_only_post(client, audience, url, change_data, ORIGINAL, system.name)
    assert _state() == before

    forms = {url: client.get(url) for url in (add_url, correct_url, end_url)}
    add_data = {"system": system.pk, "value": ADDITION}
    if may_change:
        for response in forms.values():
            assert response.status_code == 200
        add_data["shown"] = _shown(forms[add_url])
    else:
        for response in forms.values():
            _assert_denied(response, audience, ORIGINAL, system.name)

    added = client.post(add_url, add_data)
    corrected = client.post(correct_url, change_data)
    ended = client.post(end_url, {"reason": REASON, "expected_revision": 2 if may_change else 1})
    if may_change:
        for response in (added, corrected, ended):
            assert response.status_code == 302
            assert response["Location"] == record_url
        assert ExternalIdentifier.objects.get(value=ADDITION).created_by == account
        existing.refresh_from_db()
        assert existing.value == CORRECTION and existing.revision == 3
        assert existing.ended_by == account
    else:
        for response in (added, corrected, ended):
            _assert_denied(response, audience, ORIGINAL, system.name)
        assert _state() == before


def test_system_pages(client, account, audience, system):
    list_url = reverse("external_ids:system-list")
    detail_url = reverse("external_ids:system-detail", args=[system.pk])
    create_url = reverse("external_ids:system-create")
    edit_url = reverse("external_ids:system-edit", args=[system.pk])
    _login(client, account)
    may_keep = audience in SYSTEM_KEEPERS

    before = _state()
    listing, detail = (client.get(url) for url in (list_url, detail_url))
    if audience in READERS:
        for response in (listing, detail):
            assert response.status_code == 200
            assert system.name.encode() in response.content
        _assert_link(listing, create_url, may_keep)
        _assert_link(detail, edit_url, may_keep)
    else:
        for response in (listing, detail):
            _assert_denied(response, audience, system.name)

    edit_data = {
        "name": RENAMED_SYSTEM,
        "scheme": system.scheme,
        "is_active": "on",
        "expected_revision": 1,
        "reason": REASON,
    }
    for url in (list_url, detail_url):
        _assert_read_only_post(client, audience, url, edit_data, system.name)
    assert _state() == before

    for url, data in ((create_url, NEW_SYSTEM), (edit_url, edit_data)):
        get_response, post_response = client.get(url), client.post(url, data)
        if may_keep:
            assert get_response.status_code == 200
            assert post_response.status_code == 302
        else:
            _assert_denied(get_response, audience, system.name)
            _assert_denied(post_response, audience, system.name)
    if may_keep:
        assert ExternalSystem.objects.filter(
            code=NEW_SYSTEM["code"], name=NEW_SYSTEM["name"]
        ).exists()
        system.refresh_from_db()
        assert system.name == RENAMED_SYSTEM and system.revision == 2
    else:
        assert _state() == before


def test_identifier_forms_refuse_save_after_write_role_removed(
    client, staff, kind, identified_record, system
):
    record, identifier = identified_record
    actor = staff("example-reader", "billing")
    role = Group.objects.get(name="client_services")
    actor.groups.add(role)
    client.force_login(actor)

    add_url = reverse("external_ids:add", args=[kind, record.pk])
    correct_url = reverse("external_ids:correct", args=[identifier.pk])
    end_url = reverse("external_ids:end", args=[identifier.pk])
    add_form = client.get(add_url)
    assert add_form.status_code == 200
    assert client.get(correct_url).status_code == 200
    assert client.get(end_url).status_code == 200

    actor.groups.remove(role)
    assert client.get(reverse("external_ids:detail", args=[identifier.pk])).status_code == 200
    before = _state()
    add_data = {"system": system.pk, "value": ADDITION, "shown": _shown(add_form)}
    end_data = {"reason": REASON, "expected_revision": identifier.revision}
    for url, data in (
        (add_url, add_data),
        (correct_url, {**end_data, "value": CORRECTION}),
        (end_url, end_data),
    ):
        assert client.post(url, data).status_code == 403
    assert _state() == before


def test_system_forms_refuse_save_after_supervisor_role_removed(client, staff, system):
    actor = staff("example-reader", "billing")
    role = Group.objects.get_or_create(name="supervisor")[0]
    actor.groups.add(role)
    client.force_login(actor)
    create_url = reverse("external_ids:system-create")
    edit_url = reverse("external_ids:system-edit", args=[system.pk])
    assert client.get(create_url).status_code == 200
    assert client.get(edit_url).status_code == 200

    actor.groups.remove(role)
    assert client.get(reverse("external_ids:system-detail", args=[system.pk])).status_code == 200
    before = _state()
    assert client.post(create_url, NEW_SYSTEM).status_code == 403
    edit_data = {
        "name": RENAMED_SYSTEM,
        "scheme": system.scheme,
        "is_active": "on",
        "expected_revision": system.revision,
        "reason": REASON,
    }
    assert client.post(edit_url, edit_data).status_code == 403
    assert _state() == before


def test_identifier_forms_write_to_the_url_selected_record(
    client, kind, intake, identified_record, system
):
    record, identifier = identified_record
    make, actor = intake
    other_record = make("AN-000902")
    other = services.add_identifier(
        actor=actor,
        kind=kind,
        record_id=other_record.pk,
        system=system.pk,
        system_shown=str(system),
        value="REVIEW-VISIT-143",
    )
    client.force_login(actor)
    record_url = reverse(PAGE_ROUTES[kind], args=[record.pk])
    add_url = reverse("external_ids:add", args=[kind, record.pk])
    correct_url = reverse("external_ids:correct", args=[identifier.pk])
    end_url = reverse("external_ids:end", args=[identifier.pk])
    extra_fields = {"identifier_id": other.pk, "record_id": other_record.pk}

    form = client.get(add_url)
    assert form.status_code == 200
    add_data = {**extra_fields, "system": system.pk, "value": ADDITION, "shown": _shown(form)}
    added = client.post(add_url, add_data)
    change_data = {**extra_fields, "reason": REASON}
    corrected = client.post(
        correct_url, {**change_data, "value": CORRECTION, "expected_revision": identifier.revision}
    )
    ended = client.post(end_url, {**change_data, "expected_revision": identifier.revision + 1})
    for response in (added, corrected, ended):
        assert response.status_code == 302
        assert response["Location"] == record_url

    assert ExternalIdentifier.objects.get(value=ADDITION).record == record
    identifier.refresh_from_db()
    assert identifier.record == record and identifier.value == CORRECTION and identifier.is_ended
    other.refresh_from_db()
    assert other.record == other_record and other.value == "REVIEW-VISIT-143"
    assert other.revision == 1 and not other.is_ended


def _assert_audit(account, obj, action, reason):
    assert AuditEvent.objects.filter(
        actor=account,
        object_id=str(obj.pk),
        object_type=obj._meta.label_lower,
        action=action,
        reason=reason,
    ).exists()


def test_identifier_services(account, audience, identified_record, kind, system):
    record, existing = identified_record
    add_data = dict(
        actor=account,
        kind=kind,
        record_id=record.pk,
        system=system.pk,
        system_shown=str(system),
        value=ADDITION,
    )
    change_data = dict(actor=account, identifier_id=existing.pk, reason=REASON)
    if audience in CHANGERS[kind]:
        added = services.add_identifier(**add_data)
        assert added.created_by == account
        fixed = services.correct_identifier(**change_data, value=CORRECTION, expected_revision=1)
        assert fixed.value == CORRECTION and fixed.revision == 2
        ended = services.end_identifier(**change_data, expected_revision=2)
        assert ended.ended_by == account and ended.revision == 3
        _assert_audit(account, added, "external_identifier.added", "")
        _assert_audit(account, existing, "external_identifier.corrected", REASON)
        _assert_audit(account, existing, "external_identifier.ended", REASON)
    else:
        before = _state()
        with pytest.raises(PermissionDenied):
            services.add_identifier(**add_data)
        with pytest.raises(PermissionDenied):
            services.correct_identifier(**change_data, value=CORRECTION, expected_revision=1)
        with pytest.raises(PermissionDenied):
            services.end_identifier(**change_data, expected_revision=1)
        assert _state() == before


def test_system_services(account, audience, system):
    edit_data = dict(
        actor=account, system_id=system.pk, expected_revision=1, reason=REASON, name=RENAMED_SYSTEM
    )
    if audience in SYSTEM_KEEPERS:
        created = services.create_system(actor=account, **NEW_SYSTEM)
        changed = services.update_system(**edit_data)
        assert created.code == NEW_SYSTEM["code"] and created.revision == 1
        assert changed.name == RENAMED_SYSTEM and changed.revision == 2
        _assert_audit(account, created, "externalsystem.created", "")
        _assert_audit(account, changed, "externalsystem.updated", REASON)
    else:
        before = _state()
        with pytest.raises(PermissionDenied):
            services.create_system(actor=account, **NEW_SYSTEM)
        with pytest.raises(PermissionDenied):
            services.update_system(**edit_data)
        assert _state() == before
