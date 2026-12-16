"""Every look-up answers within its declaration, applies its page's rules and returns optional
classes only when both the laboratory and the person allowed them. Synthetic demonstration
records only."""

from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction
from django.utils import timezone

from accessions.models import Accession
from accounts.models import User
from assistants import base, registry
from assistants.models import OPTIONAL_CLASSES, Activity, Connection, Disclosure, Group, Policy
from assistants.policy import save_policy
from assistants.schema import Field, InvalidArguments, Result, Tool
from catalog.models import Section, Test
from clients.models import Client
from external_ids.models import ExternalIdentifier
from reports.models import ReportVersion
from reports.portal import portal_accessions

ISSUER = "https://lab.example"


def _fields(fields):
    for name, item in fields.items():
        yield name, item
        if item.children:
            yield from _fields(item.children)


def test_every_field_of_every_look_up_is_declared_with_a_class():
    for tool in registry.TOOLS:
        for _name, item in _fields(tool.fields):
            assert item.disclosure in Disclosure.values
        assert tool.audience in {"staff", "portal", "all"}
        assert tool.name == "whoami" or tool.groups
    assert len({tool.name for tool in registry.TOOLS}) == len(registry.TOOLS)
    # Each class the roadmap names is used, and the groups each have a look-up.
    used = {item.disclosure for tool in registry.TOOLS for _n, item in _fields(tool.fields)}
    assert used == set(Disclosure.values)
    assert {group for tool in registry.TOOLS for group in tool.groups} == set(Group.values)


def test_a_field_without_a_class_or_an_undeclared_answer_is_refused():
    with pytest.raises(ValueError):
        Field("Name", "")
    with pytest.raises(ValueError):
        Field("Name", "everything")
    tool = Tool(
        "probe",
        "Probe",
        "A synthetic look-up.",
        (Group.ANIMALS,),
        "staff",
        {},
        {"number": Field("Number", Disclosure.FACTS)},
        lambda context, args: None,
    )
    with pytest.raises(ValueError, match="undeclared"):
        tool.project(Result({"number": "AN-1", "owner": "Jane Example"}), {Disclosure.FACTS})
    with pytest.raises(ValueError, match="type"):
        tool.project(Result({"number": 1}), {Disclosure.FACTS})
    data, sent = tool.project(Result({"number": "AN-1"}), {Disclosure.FACTS})
    assert data == {"number": "AN-1"} and sent == ("facts",)


@pytest.mark.parametrize(
    "arguments",
    [
        {"number": 5},
        {"number": ""},
        {"number": "x" * 31},
        {"number": "26-1\x00"},
        {"status": "lost"},
        {"received_from": "2026-02-30"},
        {"received_from": "yesterday"},
        {"limit": 51},
        {"limit": 0},
        {"offset": -1},
        {"limit": True},
        {"other": "x"},
        [],
    ],
)
def test_arguments_outside_the_declaration_are_refused(arguments):
    with pytest.raises(InvalidArguments):
        registry.BY_NAME["find_accessions"].arguments_of(arguments)


def test_a_list_fills_in_its_page():
    tool = registry.BY_NAME["find_accessions"]
    assert tool.arguments_of({}) == {"offset": 0, "limit": 25}
    assert tool.arguments_of({"limit": 50.0, "status": "final"})["limit"] == 50
    assert tool.describe({Disclosure.FACTS})["inputSchema"]["properties"]["limit"]["maximum"] == 50


def _policy(admin, **values):
    settings = {
        "is_enabled": True,
        "roles": ["supervisor", "technologist"],
        "allow_portal": True,
        "metadata_hosts": [],
        "lifetime_days": 30,
        "idle_days": 7,
        "calls_per_minute": 600,
        "groups": list(Group.values),
        "classes": list(OPTIONAL_CLASSES),
    }
    settings.update(values)
    current = Policy.objects.filter(pk=1).first()
    save_policy(
        actor=admin,
        expected_revision=current.revision if current else 0,
        new=settings,
        reason="Synthetic look-up test",
    )
    return Policy.objects.get(pk=1)


def _connect(user, policy, registration=None):
    offer = registry.offer(user, policy)
    return Connection.objects.create(
        user=user,
        client_id=registration.client_id if registration else "https://assistant.example/client",
        client_name=registration.name if registration else "Example assistant",
        registration=registration,
        redirect_uri="https://assistant.example/back",
        resource=ISSUER + "/mcp",
        tools=list(offer.tools),
        classes=list(offer.classes),
        expires_at=timezone.now() + timedelta(days=1),
        standing=base.standing(user),
    )


def _call(connection, name, arguments=None):
    policy = Policy.objects.get(pk=1)
    with transaction.atomic():
        return registry.invoke(connection, policy, name, arguments or {})


def _data(call):
    assert not call.result["isError"], call.result
    return call.result["structuredContent"]


@pytest.fixture
def seeded(db, settings, monkeypatch):
    settings.PUBLIC_URL = ISSUER
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-demo-password-for-tests")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    call_command("seed_demo", verbosity=0)
    admin = User.objects.get(username="demo_admin")
    admin.groups.add(*User.objects.get(username="demo_supervisor").groups.all())
    return admin


def test_every_look_up_answers_as_its_page_would(seeded):
    policy = _policy(seeded)
    supervisor = User.objects.get(username="demo_supervisor")
    staff = _connect(supervisor, policy)
    assert set(staff.tools) == {
        tool.name for tool in registry.TOOLS if tool.audience in {"staff", "all"}
    }
    assert set(staff.classes) == set(OPTIONAL_CLASSES)

    whoami = _data(_call(staff, "whoami"))
    assert whoami["organization"] is None and "Open an accession" in whoami["look_ups"]

    released = ReportVersion.objects.order_by("pk").first().accession
    listed = _data(_call(staff, "find_accessions", {"number": released.number[-6:]}))
    assert released.number in [row["number"] for row in listed["items"]]
    received = timezone.localdate(released.received_at).isoformat()
    by_day = _call(
        staff,
        "find_accessions",
        {"received_from": received, "received_to": received, "purpose": released.purpose},
    )
    assert released.number in [row["number"] for row in _data(by_day)["items"]]
    assert by_day.row_count == len(_data(by_day)["items"]) and by_day.object_type == ""
    by_client = _data(_call(staff, "find_accessions", {"client": released.submitter.name}))
    assert by_client["items"] and all(
        row["submitter"]["name"] == released.submitter.name
        or Accession.objects.get(number=row["number"]).owner_id == released.submitter_id
        for row in by_client["items"]
    )

    opened = _call(staff, "get_accession", {"number": released.number.lower()})
    accession = _data(opened)
    assert opened.object_type == "accessions.accession"
    assert opened.object_id == str(released.pk)
    assert accession["animals"] and accession["specimens"] and accession["orders"]
    assert accession["specimen_count"] == len(accession["specimens"])
    assert set(opened.classes) >= {"facts"}
    assert accession["url"] == f"{ISSUER}/accessions/{released.pk}/"

    order_id = accession["orders"][0]["order_id"]
    results = _call(staff, "get_order_results", {"order_id": order_id})
    assert _data(results)["lines"] and results.object_type == "accessions.orderedtest"
    versions = _data(_call(staff, "list_report_versions", {"number": released.number}))
    assert versions["versions"][0]["current"] is True

    animal_number = accession["animals"][0]["animal_number"]
    assert animal_number in [
        row["number"]
        for row in _data(_call(staff, "find_animals", {"text": animal_number}))["items"]
    ]
    animal = _data(_call(staff, "get_animal", {"number": animal_number}))
    assert animal["number"] == animal_number and "owner_name" in animal

    section = Section.objects.filter(tests__isnull=False).order_by("pk").first()
    worklist = _call(staff, "read_worklist", {"section": section.code, "limit": 50})
    assert worklist.row_count == len(_data(worklist)["items"])

    test = Test.objects.filter(components__reference_intervals__isnull=False).first() or (
        Test.objects.first()
    )
    assert test.code in [
        row["code"] for row in _data(_call(staff, "find_tests", {"text": test.code}))["items"]
    ]
    assert _data(_call(staff, "get_test", {"code": test.code}))["lines"]

    organization = released.submitter
    found = _data(_call(staff, "find_clients", {"text": organization.name}))
    assert organization.pk in [row["client_id"] for row in found["items"]]
    client = _data(_call(staff, "get_client", {"client_id": organization.pk}))
    assert client["site_count"] == len(client["sites"]) and "email" in client

    identifier = ExternalIdentifier.objects.filter(ended_at=None).select_related("system").first()
    carriers = _data(
        _call(
            staff,
            "find_by_identifier",
            {"system": identifier.system.code, "value": identifier.value},
        )
    )
    assert carriers["items"]

    # A record that does not exist and a look-up the person may not use.
    missing = _call(staff, "get_accession", {"number": "99-999999"})
    assert missing.result["isError"] and missing.outcome == Activity.Outcome.NOT_FOUND
    assert missing.result["content"][0]["text"] == "Record not found."
    with pytest.raises(registry.UnknownTool):
        _call(staff, "portal_accessions")

    # Portal accounts: their own organization's released versions, nothing else.
    for user in User.objects.filter(client__isnull=False, username__startswith="demo_client"):
        portal = _connect(user, policy)
        assert set(portal.tools) == {"whoami", "portal_accessions", "portal_report_versions"}
        listed = _data(_call(portal, "portal_accessions", {"limit": 50}))
        visible = set(portal_accessions(user).values_list("number", flat=True))
        assert {row["number"] for row in listed["items"]} <= visible
        others = Accession.objects.exclude(number__in=visible).first()
        refused = _call(portal, "portal_report_versions", {"number": others.number})
        assert refused.outcome == Activity.Outcome.NOT_FOUND
        with pytest.raises(registry.UnknownTool):
            _call(portal, "get_accession", {"number": others.number})
        own = ReportVersion.objects.filter(accession__number__in=visible).first()
        if own is not None:
            shown = _data(_call(portal, "portal_report_versions", {"number": own.accession.number}))
            assert shown["versions"] and all(
                "/portal/accessions/" in version["url"] for version in shown["versions"]
            )


def test_optional_classes_follow_the_laboratory_and_the_approval(seeded):
    policy = _policy(seeded, classes=[])
    supervisor = User.objects.get(username="demo_supervisor")
    narrow = _connect(supervisor, policy)
    assert narrow.classes == []
    released = ReportVersion.objects.order_by("pk").first().accession
    opened = _call(narrow, "get_accession", {"number": released.number})
    data = _data(opened)
    for name in ("owner_name", "veterinarian", "history", "premises_number", "submitting_site"):
        assert name not in data
    assert opened.classes == ("facts",)
    described = next(
        tool for tool in registry.list_tools(narrow, policy) if tool["name"] == "get_accession"
    )
    assert "history" not in described["outputSchema"]["properties"]

    # Widening the policy later never widens what the person approved.
    policy = _policy(seeded, classes=list(OPTIONAL_CLASSES))
    assert "history" not in _data(_call(narrow, "get_accession", {"number": released.number}))

    wide = _connect(supervisor, policy)
    assert "history" in _data(_call(wide, "get_accession", {"number": released.number}))
    # Clearing a class or a group ends the connections approved with it; allowing it again
    # reaches only new approvals.
    policy = _policy(seeded, classes=[Disclosure.TEXT], groups=[Group.ANIMALS])
    for row in (narrow, wide):
        row.refresh_from_db()
        assert row.ended_at is not None
        with pytest.raises(registry.UnknownTool):
            _call(row, "whoami")
    animals = _connect(supervisor, policy)
    data = _data(_call(animals, "whoami"))
    assert data["look_ups"] == [
        registry.BY_NAME[name].title
        for name in ("find_animals", "get_animal", "find_by_identifier")
    ]
    animal = _data(_call(animals, "find_animals", {"text": "AN-"}))["items"][0]["number"]
    shown = _data(_call(animals, "get_animal", {"number": animal}))
    assert "markings" in shown and "owner_name" not in shown
    # Another system's identifier finds only the kinds of record the connection may open.
    held = ExternalIdentifier.objects.filter(ended_at=None, kind="accession").first()
    found = _call(animals, "find_by_identifier", {"system": held.system.code, "value": held.value})
    assert all(row["kind"] != "Accession" for row in _data(found)["items"])
    # Switching accessions on again does not widen the animals connection.
    policy = _policy(seeded, classes=[Disclosure.TEXT], groups=list(Group.values))
    with pytest.raises(registry.UnknownTool):
        _call(animals, "get_accession", {"number": released.number})
    found = _call(animals, "find_by_identifier", {"system": held.system.code, "value": held.value})
    assert all(row["kind"] != "Accession" for row in _data(found)["items"])
    # Removing a class or group this connection was not approved with leaves it open.
    _policy(seeded, classes=[Disclosure.TEXT], groups=[Group.ANIMALS, Group.CLIENTS])
    _policy(seeded, classes=[Disclosure.TEXT, Disclosure.OWNERS], groups=[Group.ANIMALS])
    _policy(seeded, classes=[Disclosure.TEXT], groups=[Group.ANIMALS])
    animals.refresh_from_db()
    assert animals.ended_at is None and _data(_call(animals, "whoami"))["look_ups"]


def test_an_owner_who_is_a_person_is_named_only_with_owner_details(seeded):
    policy = _policy(seeded, classes=[])
    supervisor = User.objects.get(username="demo_supervisor")
    person = Client.objects.create(
        name="Jane Example", organization_type="animal_owner", account_number="OWN-7"
    )
    facts = _connect(supervisor, policy)
    rows = _data(_call(facts, "find_clients", {"text": "OWN-7"}))["items"]
    assert rows == [
        {
            "client_id": person.pk,
            "name": None,
            "code": "OWN-7",
            "type": "Animal owner",
            "active": True,
            "url": f"{ISSUER}/clients/{person.pk}/",
        }
    ]
    assert "Jane Example" not in str(_data(_call(facts, "get_client", {"client_id": person.pk})))
    # Nor does a search by the person's name find them or their accessions.
    assert _data(_call(facts, "find_clients", {"text": "Jane Example"}))["items"] == []
    assert _data(_call(facts, "find_accessions", {"client": "Jane Example"}))["items"] == []
    policy = _policy(seeded, classes=[Disclosure.OWNERS])
    owners = _connect(supervisor, policy)
    shown = _data(_call(owners, "get_client", {"client_id": person.pk}))
    assert shown["owner_name"] == "Jane Example" and shown["name"] is None
    found = _data(_call(owners, "find_clients", {"text": "Jane Example"}))["items"]
    assert [row["client_id"] for row in found] == [person.pk]


def test_a_text_result_is_text_people_wrote():
    from types import SimpleNamespace

    from assistants.lookups import _line
    from results.models import Result as Value

    component = SimpleNamespace(code="NOTE", name="Smear comment", kind="text")
    written = Value(value_text="Clumped platelets seen", kind="text", revision=1)
    line = _line(SimpleNamespace(component=component, result=written))
    assert line["value"] is None and line["text_value"] == "Clumped platelets seen"
    narrative = SimpleNamespace(code="HISTO", name="Histopathology", kind="narrative")
    diagnosed = Value(value_text="Mild lymphoplasmacytic enteritis", kind="narrative", revision=1)
    line = _line(SimpleNamespace(component=narrative, result=diagnosed))
    assert line["value"] is None and line["text_value"] == "Mild lymphoplasmacytic enteritis"
    numeric = SimpleNamespace(code="ALB", name="Albumin", kind="numeric")
    measured = Value(value_text="31", kind="numeric", revision=1)
    line = _line(SimpleNamespace(component=numeric, result=measured))
    assert line["value"] == "31" and line["text_value"] is None
    tool = registry.BY_NAME["get_order_results"]
    assert tool.fields["lines"].children["text_value"].disclosure == Disclosure.TEXT


def test_policy_lists_each_look_up_with_the_fields_it_returns(seeded, client):
    policy = _policy(seeded, groups=[Group.CLIENTS], classes=[Disclosure.PREMISES])
    rows = {row["name"]: row for row in registry.catalog(policy)}
    assert rows["get_client"]["enabled"] and not rows["get_accession"]["enabled"]
    assert rows["get_accession"]["fields"] == []
    fields = rows["get_client"]["fields"]
    sites = next(label for label in fields if label.startswith("Sites: "))
    assert "Premises identification number" in sites and "Address" not in sites
    assert "Email" not in fields and "Notes" not in fields
    client.force_login(seeded)
    page = client.get("/lab/assistants/", secure=True)
    assert page.status_code == 200
    assert "Premises identification number" in page.text
    with pytest.raises(ValidationError):
        _policy(seeded, groups=["everything"])
    with pytest.raises(ValidationError):
        _policy(seeded, classes=[Disclosure.FACTS])


def test_a_look_up_is_recorded_without_what_was_asked_or_returned(seeded, client, settings):
    import hashlib
    import secrets

    from assistants.models import Client as Registration
    from assistants.models import Credential

    settings.ASSISTANT_DEMO_CLIENTS = ["reader"]
    settings.SECURE_SSL_REDIRECT = False
    policy = _policy(seeded)
    registration = Registration.objects.create(
        client_id="reader",
        name="Example reader",
        redirect_uris=["https://assistant.example/back"],
        changed_by=seeded,
    )
    supervisor = User.objects.get(username="demo_supervisor")
    connection = _connect(supervisor, policy, registration)
    token = secrets.token_urlsafe(32)
    Credential.objects.create(
        connection=connection,
        digest=hashlib.sha256(token.encode()).hexdigest(),
        kind=Credential.Kind.ACCESS,
        expires_at=timezone.now() + timedelta(minutes=10),
    )
    released = ReportVersion.objects.order_by("pk").first().accession
    reply = client.post(
        "/mcp",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "get_accession", "arguments": {"number": released.number}},
        },
        "application/json",
        secure=True,
        headers={
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
            "MCP-Protocol-Version": "2025-11-25",
        },
    )
    assert reply.status_code == 200 and not reply.json()["result"]["isError"]
    row = Activity.objects.filter(connection=connection).latest("pk")
    assert (row.operation, row.object_type, row.object_id) == (
        "get_accession",
        "accessions.accession",
        str(released.pk),
    )
    assert row.row_count is None and "facts" in row.classes
    assert released.number not in str(Activity.objects.filter(pk=row.pk).values().get())
    listed = client.post(
        "/mcp",
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        "application/json",
        secure=True,
        headers={
            "Accept": "application/json, text/event-stream",
            "Authorization": f"Bearer {token}",
            "MCP-Protocol-Version": "2025-11-25",
        },
    )
    names = {tool["name"] for tool in listed.json()["result"]["tools"]}
    assert names == set(connection.tools)
    assert Client.objects.exists()
