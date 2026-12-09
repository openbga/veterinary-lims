"""Independent review of the code maps: who may reach each address and each service function, how
commit tokens and removed roles behave, and what is audited (and what is not written) on every
path.

Synthetic data only; every external code is an invented EX-nnnn in "Example terms".
"""

import csv
import io
import json
from datetime import timedelta

import pytest
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.shortcuts import resolve_url

from clients.models import Client
from core.models import AuditEvent
from terminology import importing, services
from terminology.models import CodeMap
from terminology.tests.conftest import KEEPERS, NOT_KEEPERS, READERS
from terminology.tests.pages import (
    CREATE,
    IMPORT,
    LIST,
    TEMPLATE,
    UNMAPPED,
    create_post,
    detail,
    edit,
    edit_post,
    state,
    text,
)

pytestmark = pytest.mark.django_db

MARKER = "Marker display QQ"  # display text of the map every test starts with

# --- Audiences -----------------------------------------------------------------------------------

NO_ROLE_AUDIENCES = (
    "no_role",
    "superuser_no_role",
    "portal_with_role",
    "portal_plain",
    "inactive_keeper",
    "inactive_admin",
)
DENIED_EVERYWHERE = NO_ROLE_AUDIENCES  # nothing at all, not even the readable pages
AUDIENCES = READERS + NO_ROLE_AUDIENCES
NON_KEEPER_AUDIENCES = NOT_KEEPERS + NO_ROLE_AUDIENCES


def build_account(make_user, audience):
    name = f"aud-{audience}".replace("_", "-")
    if audience in READERS:
        return make_user(name, audience)
    if audience == "no_role":
        return make_user(name)
    if audience == "superuser_no_role":
        return make_user(name, is_superuser=True, is_staff=True)
    organization = Client.objects.create(name="Example Clinic", account_number="EXCLIN")
    if audience == "portal_with_role":
        return make_user(name, "supervisor", client=organization)
    if audience == "portal_plain":
        return make_user(name, client=organization)
    if audience == "inactive_keeper":
        return make_user(name, "supervisor", is_active=False)
    if audience == "inactive_admin":
        return make_user(name, "admin", is_active=False)
    raise AssertionError(audience)


@pytest.fixture
def account(request, make_user):
    return build_account(make_user, request.param)


# --- Data ----------------------------------------------------------------------------------------


def csv_bytes(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=importing.NAMES, lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def file_row(day, **over):
    row = {
        "kind": "species",
        "local_code": "ZEBRA",
        "system": "Example terms",
        "code": "EX-0077",
        "display": "Zebra display text",
        "release": "rel-9.9",
        "valid_from": (day - timedelta(days=5)).isoformat(),
        "valid_to": "",
        "note": "Private note text",
    }
    return row | over


class World:
    """One existing map, the keeper who made it and a file with a token the keeper earned."""

    def __init__(self, keeper, code_map, day):
        self.keeper, self.code_map, self.day = keeper, code_map, day
        self.rows = [
            file_row(day),
            file_row(day, local_code="OKAPI", code="EX-0078", display="Okapi display text"),
        ]
        self.data = csv_bytes(self.rows)
        self.token = importing.preview_file(actor=keeper, data=self.data).token

    def commit_post(self):
        return {
            "step": "commit",
            "payload": importing.encode_payload(self.data),
            "token": self.token,
        }

    def preview_post(self, data=None):
        file = SimpleUploadedFile("maps.csv", data or self.data, content_type="text/csv")
        return {"step": "preview", "file": file}


@pytest.fixture
def world(keeper, add_map, day):
    return World(keeper, add_map(display=MARKER), day)


# --- Who reaches which address -------------------------------------------------------------------

READ_ADDRESSES = ("list", "detail", "unmapped", "unmapped-retired")
KEEP_ADDRESSES = ("create", "edit", "import", "import-preview", "import-commit", "template")
UNMAPPED_QUERY = "?kind=species&system=Example+terms"


def address(name, world):
    """(url, data of a POST) of an address."""
    day = world.day
    return {
        "list": (LIST, {}),
        "detail": (detail(world.code_map), {}),
        "unmapped": (UNMAPPED + UNMAPPED_QUERY, {}),
        "unmapped-retired": (UNMAPPED + UNMAPPED_QUERY + "&retired=on", {}),
        "create": (CREATE, create_post(day, local_code="CAT", code="EX-0002")),
        "edit": (edit(world.code_map), edit_post(world.code_map)),
        "import": (IMPORT, {"step": "preview"}),
        "import-preview": (IMPORT, world.preview_post()),
        "import-commit": (IMPORT, world.commit_post()),
        "template": (TEMPLATE, {}),
    }[name]


def permitted(audience, name):
    return audience in (READERS if name in READ_ADDRESSES else KEEPERS)


def matrix():
    cases = []
    for audience in AUDIENCES:
        for name in READ_ADDRESSES + KEEP_ADDRESSES:
            for method in ("GET", "POST"):
                if name in ("import-preview", "import-commit") and method == "GET":
                    continue  # these two exist only as posts of the import address
                if method == "POST" and permitted(audience, name):
                    continue  # a keeper's own post writes; the tests of the service cover it
                cases.append(pytest.param(audience, name, method, id=f"{audience}-{name}-{method}"))
    return cases


@pytest.mark.parametrize(("audience", "name", "method"), matrix())
def test_each_audience_reaches_only_its_addresses(client, make_user, world, audience, name, method):
    """Permitted: 200 on GET. Not permitted: 403 or 404 and no data (an inactive account is
    signed out: a redirect to the sign-in page); a refused request writes nothing."""
    client.force_login(build_account(make_user, audience))
    url, data = address(name, world)
    before = state()
    response = client.get(url) if method == "GET" else client.post(url, data)
    if method == "GET" and permitted(audience, name):
        assert response.status_code == 200
        return
    if audience.startswith("inactive"):
        assert response.status_code == 302
        assert response["Location"].startswith(resolve_url(settings.LOGIN_URL))
    else:
        assert response.status_code in (403, 404), response.status_code
        body = text(response)
        for datum in ("EX-0001", MARKER, "EX-0077", "Zebra display text"):
            assert datum not in body, datum
    assert state() == before


@pytest.mark.parametrize(
    ("name", "method"),
    [
        (name, method)
        for name in READ_ADDRESSES + KEEP_ADDRESSES
        for method in ("GET", "POST")
        if not (name in ("import-preview", "import-commit") and method == "GET")
    ],
)
def test_a_visitor_who_is_not_signed_in_goes_to_the_sign_in_page(client, world, name, method):
    url, data = address(name, world)
    before = state()
    response = client.get(url) if method == "GET" else client.post(url, data)
    assert response.status_code == 302
    assert response["Location"].startswith(resolve_url(settings.LOGIN_URL))
    assert state() == before


@pytest.mark.parametrize("role", KEEPERS)
def test_keepers_post_the_forms_and_the_import(client, make_user, world, role):
    """The keepers' own posts work (so the refusals above are not a broken address)."""
    client.force_login(make_user(f"k-{role}", role))
    assert (
        client.post(CREATE, create_post(world.day, local_code="CAT", code="EX-0002")).status_code
        == 302
    )
    preview = client.post(IMPORT, world.preview_post())
    assert preview.status_code == 200 and "ZEBRA" in text(preview)


# --- Services refuse by themselves ---------------------------------------------------------------


def call_service(name, world, actor):
    day = world.day
    if name == "create_map":
        return services.create_map(
            actor=actor,
            local_kind="species",
            local_code="CAT",
            system="Example terms",
            code="EX-0002",
            valid_from=day,
        )
    if name == "update_map":
        return services.update_map(
            actor=actor,
            map_id=world.code_map.pk,
            expected_revision=world.code_map.revision,
            reason="Corrected",
            display="Changed display",
        )
    if name == "preview_file":
        return importing.preview_file(actor=actor, data=world.data)
    if name == "commit_file":
        return importing.commit_file(actor=actor, data=world.data, token=world.token)
    raise AssertionError(name)


SERVICES = ("create_map", "update_map", "preview_file", "commit_file")


@pytest.mark.parametrize("name", SERVICES)
@pytest.mark.parametrize("audience", NON_KEEPER_AUDIENCES)
def test_the_services_refuse_every_non_keeper_and_write_nothing(make_user, world, audience, name):
    actor = build_account(make_user, audience)
    before = state()
    with pytest.raises(PermissionDenied):
        call_service(name, world, actor)
    assert state() == before


@pytest.mark.parametrize("name", SERVICES)
@pytest.mark.parametrize("role", KEEPERS)
def test_a_keeper_whose_role_is_removed_is_refused_by_the_services(make_user, world, role, name):
    actor = make_user(f"gone-{role}", role)
    actor.groups.clear()  # the object a caller holds still remembers nothing: groups are read now
    before = state()
    with pytest.raises(PermissionDenied):
        call_service(name, world, actor)
    assert state() == before


# --- Tokens and removed roles --------------------------------------------------------------------


@pytest.mark.parametrize("second", KEEPERS)
def test_a_token_of_one_keeper_does_not_let_another_keeper_commit(make_user, world, second):
    other = make_user(f"other-{second}", second)
    before = state()
    with pytest.raises(ValidationError):
        importing.commit_file(actor=other, data=world.data, token=world.token)
    assert state() == before


@pytest.mark.parametrize("second", KEEPERS)
def test_a_token_of_one_keeper_through_the_page_is_refused_with_a_message(
    client, make_user, world, second
):
    client.force_login(make_user(f"other-{second}", second))
    before = state()
    response = client.post(IMPORT, world.commit_post())
    assert response.status_code == 200
    messages = [str(m) for m in response.context["messages"]]
    assert any("changed since the preview, or the preview is too old" in m for m in messages)
    assert state() == before and CodeMap.objects.count() == 1


def test_a_tampered_or_foreign_token_commits_nothing(make_user, world):
    before = state()
    for token in ("", "not-a-token", world.token[:-3] + "xyz"):
        with pytest.raises(ValidationError):
            importing.commit_file(actor=world.keeper, data=world.data, token=token)
    other_file = csv_bytes([file_row(world.day, local_code="LLAMA", code="EX-0099")])
    with pytest.raises(ValidationError):  # the token belongs to another file
        importing.commit_file(actor=world.keeper, data=other_file, token=world.token)
    assert state() == before


def test_a_role_removed_between_preview_and_commit_refuses_the_commit(world):
    keeper = world.keeper
    keeper.groups.clear()
    before = state()
    with pytest.raises(PermissionDenied):
        importing.commit_file(actor=keeper, data=world.data, token=world.token)
    assert state() == before


def test_a_role_removed_between_preview_and_commit_through_the_pages(client, world):
    client.force_login(world.keeper)
    preview = client.post(IMPORT, world.preview_post())
    assert preview.status_code == 200
    world.keeper.groups.clear()
    before = state()
    response = client.post(IMPORT, world.commit_post())
    assert response.status_code in (403, 404)
    assert state() == before


def mark():
    """The events so far (never deleted; their ids are UUIDs): later ones are `newer(mark)`."""
    return set(AuditEvent.objects.values_list("pk", flat=True))


def newer(since):
    return AuditEvent.objects.exclude(pk__in=since)


# --- Audit of an added and a corrected map -------------------------------------------------------


def test_a_map_saved_has_exactly_one_audit_event_with_its_fields(keeper, day):
    since = mark()
    code_map = services.create_map(
        actor=keeper,
        local_kind="species",
        local_code="CAT",
        system="Example terms",
        code="EX-0002",
        display="Cat (example)",
        system_release="r1",
        valid_from=day,
        note="a note",
        reason="Why it is added",
    )
    event = newer(since).get()  # exactly one
    assert event.action == "codemap.created"
    assert event.object_type == "terminology.codemap"
    assert event.object_id == str(code_map.pk)
    assert event.actor == keeper
    assert event.reason == "Why it is added"
    assert event.after["is_demo"] is False
    expected = {
        "local_kind": "species",
        "local_code": "CAT",
        "system": "Example terms",
        "code": "EX-0002",
        "display": "Cat (example)",
        "system_release": "r1",
        "valid_from": day.isoformat(),
        "valid_to": None,
        "note": "a note",
    }
    assert {name: event.after.get(name) for name in expected} == expected


def test_a_map_added_through_the_form_has_one_event_by_the_account(client, keeper, day):
    client.force_login(keeper)
    since = mark()
    assert client.post(CREATE, create_post(day)).status_code == 302
    code_map = CodeMap.objects.get()
    event = newer(since).get()
    assert (event.action, event.actor, event.object_id) == (
        "codemap.created",
        keeper,
        str(code_map.pk),
    )
    assert event.after["code"] == "EX-0001" and event.after["is_demo"] is False


def test_a_correction_has_exactly_one_event_with_before_after_and_reason(world):
    code_map = world.code_map
    since = mark()
    services.update_map(
        actor=world.keeper,
        map_id=code_map.pk,
        expected_revision=code_map.revision,
        reason="Fixed the display",
        display="New display",
    )
    event = newer(since).get()  # exactly one
    assert event.action == "codemap.updated"
    assert event.object_type == "terminology.codemap" and event.object_id == str(code_map.pk)
    assert event.actor == world.keeper and event.reason == "Fixed the display"
    assert event.before["display"] == MARKER and event.after["display"] == "New display"
    assert event.before["code"] == event.after["code"] == "EX-0001"
    assert "is_demo" in event.before and "is_demo" in event.after


def test_a_correction_through_the_form_records_the_reason_as_given(client, world):
    client.force_login(world.keeper)
    since = mark()
    response = client.post(edit(world.code_map), edit_post(world.code_map, reason="Because I say"))
    assert response.status_code == 302
    event = newer(since).get()
    assert (event.action, event.reason, event.actor) == (
        "codemap.updated",
        "Because I say",
        world.keeper,
    )


# --- Audit of an import --------------------------------------------------------------------------

CELL_VALUES = (
    "ZEBRA",
    "OKAPI",
    "EX-0077",
    "EX-0078",
    "Zebra display text",
    "Okapi display text",
    "Private note text",
    "rel-9.9",
    "Example terms",
)


def test_an_import_has_one_summary_without_cell_values_and_an_event_per_map(world):
    since = mark()
    done = importing.commit_file(actor=world.keeper, data=world.data, token=world.token)
    assert done.counts["created"] == 2
    summary = newer(since).get(action="codemap.file_imported")  # exactly one
    assert summary.object_type == "terminology.import"
    assert summary.object_id == done.sha256 and len(summary.object_id) == 64
    assert summary.actor == world.keeper
    assert summary.after["created"] == 2
    assert summary.after["file_sha256"] == done.sha256
    assert summary.after["file_bytes"] == len(world.data)
    allowed = {"file_sha256", "file_bytes", "rows", "created", "unchanged", "refused"}
    assert set(summary.after) <= allowed, set(summary.after) - allowed
    dumped = json.dumps([summary.after, summary.before, summary.reason])
    for value in CELL_VALUES:
        assert value not in dumped, value
    created = newer(since).filter(action="codemap.created")
    assert created.count() == 2
    assert {e.object_id for e in created} == {
        str(pk)
        for pk in CodeMap.objects.filter(local_code__in=("ZEBRA", "OKAPI")).values_list(
            "pk", flat=True
        )
    }
    assert {e.actor for e in created} == {world.keeper}
    assert {e.after["local_code"] for e in created} == {"ZEBRA", "OKAPI"}
    assert newer(since).count() == 3


def test_an_import_through_the_pages_audits_the_same(client, world):
    client.force_login(world.keeper)
    since = mark()
    preview = client.post(IMPORT, world.preview_post())
    assert preview.status_code == 200 and not newer(since).exists()
    assert client.post(IMPORT, world.commit_post()).status_code == 302
    assert newer(since).filter(action="codemap.file_imported").count() == 1
    assert newer(since).filter(action="codemap.created").count() == 2
    summary = newer(since).get(action="codemap.file_imported")
    assert not any(value in json.dumps(summary.after) for value in CELL_VALUES)


def test_a_preview_writes_nothing(world):
    before = state()
    preview = importing.preview_file(actor=world.keeper, data=world.data)
    assert preview.ok and preview.counts["created"] == 2
    assert state() == before and not CodeMap.objects.filter(local_code="ZEBRA").exists()


def test_the_rows_of_a_file_with_a_refused_row_write_nothing(world):
    """A file of a good row and a row that overlaps a map saved earlier: preview and commit
    leave no map and no event."""
    rows = [
        file_row(world.day),
        {  # the setup map (DOG in Example terms, open-ended) is in use on these days
            **file_row(world.day, local_code="DOG", code="EX-0555"),
            "valid_from": (world.day - timedelta(days=3)).isoformat(),
        },
    ]
    data = csv_bytes(rows)
    before = state()
    preview = importing.preview_file(actor=world.keeper, data=data)
    assert not preview.ok and preview.counts["refused"] == 1
    assert state() == before
    with pytest.raises(ValidationError):
        importing.commit_file(actor=world.keeper, data=data, token=preview.token)
    assert state() == before


def test_a_file_with_an_unreadable_row_commits_nothing_through_the_page(client, world):
    client.force_login(world.keeper)
    rows = [
        file_row(world.day),
        file_row(world.day, kind="nonsense", local_code="BAD", code="EX-1"),
    ]
    data = csv_bytes(rows)
    before = state()
    preview = client.post(IMPORT, world.preview_post(data))
    assert preview.status_code == 200 and state() == before
    # Even a token the preview of the good rows alone earned does not commit this file.
    good = csv_bytes(rows[:1])
    token = importing.preview_file(actor=world.keeper, data=good).token
    response = client.post(
        IMPORT,
        {"step": "commit", "payload": importing.encode_payload(data), "token": token},
    )
    assert response.status_code == 200
    assert state() == before


# --- Nothing is written when a save is refused ---------------------------------------------------


def refusal_cases(world):
    day, code_map, keeper = world.day, world.code_map, world.keeper
    later = services.create_map(
        actor=keeper,
        local_kind="species",
        local_code="CAT",
        system="Example terms",
        code="EX-0010",
        valid_from=day - timedelta(days=30),
        valid_to=day + timedelta(days=10),
    )
    services.create_map(
        actor=keeper,
        local_kind="species",
        local_code="CAT",
        system="Example terms",
        code="EX-0011",
        valid_from=day + timedelta(days=10),
    )
    ended = services.create_map(
        actor=keeper,
        local_kind="species",
        local_code="COW",
        system="Example terms",
        code="EX-0012",
        valid_from=day - timedelta(days=30),
        valid_to=day + timedelta(days=5),
    )
    new = {
        "actor": keeper,
        "local_kind": "species",
        "local_code": "CAT",
        "system": "Example terms",
        "code": "EX-0099",
    }

    def update(target, **over):
        values = {
            "actor": keeper,
            "map_id": target.pk,
            "expected_revision": target.revision,
            "reason": "A reason",
            "display": "x display",
        } | over
        return lambda: services.update_map(**values)

    return {
        "overlap": lambda: services.create_map(
            **{**new, "local_code": "DOG", "valid_from": day - timedelta(days=1)}
        ),
        "end-not-after-start": lambda: services.create_map(**new, valid_from=day, valid_to=day),
        "no-first-day": lambda: services.create_map(**new, valid_from=None),
        "revision-mismatch": update(code_map, expected_revision=code_map.revision + 1),
        "no-change": update(code_map, display=code_map.display),
        "missing-reason": update(code_map, reason=""),
        "blank-reason": update(code_map, reason="   "),
        "end-in-the-past": update(ended, display=ended.display, valid_to=day - timedelta(days=1)),
        "end-removed": update(ended, display=ended.display, valid_to=None),
        "end-before-start": update(
            ended, display=ended.display, valid_to=ended.valid_from - timedelta(days=1)
        ),
        "end-moved-into-overlap": update(
            later, display=later.display, valid_to=day + timedelta(days=20)
        ),
        "fixed-field": update(code_map, local_code="CAT"),
        "unknown-field": update(code_map, valid_from=day),
    }


@pytest.mark.parametrize(
    "case",
    [
        "overlap",
        "end-not-after-start",
        "no-first-day",
        "revision-mismatch",
        "no-change",
        "missing-reason",
        "blank-reason",
        "end-in-the-past",
        "end-removed",
        "end-before-start",
        "end-moved-into-overlap",
        "fixed-field",
        "unknown-field",
    ],
)
def test_a_refused_save_writes_no_map_and_no_event(world, case):
    attempt = refusal_cases(world)[case]
    before = state()
    with pytest.raises(ValidationError):
        attempt()
    assert state() == before


def test_a_correction_of_a_map_that_is_not_there_writes_nothing(world):
    before = state()
    with pytest.raises(CodeMap.DoesNotExist):
        services.update_map(
            actor=world.keeper,
            map_id=world.code_map.pk + 1000,
            expected_revision=1,
            reason="x",
            display="y",
        )
    assert state() == before


@pytest.mark.parametrize(
    "case",
    ["overlap", "stale-revision", "no-change", "no-reason", "end-in-the-past"],
)
def test_a_refused_form_post_writes_nothing(client, world, case):
    client.force_login(world.keeper)
    day, code_map = world.day, world.code_map
    if case == "overlap":
        url, data = CREATE, create_post(day, display="Another display")
    elif case == "stale-revision":
        url = edit(code_map)
        data = edit_post(code_map, expected_revision=str(code_map.revision + 4))
    elif case == "no-change":
        url, data = edit(code_map), edit_post(code_map, display=code_map.display)
    elif case == "no-reason":
        url, data = edit(code_map), edit_post(code_map, reason="")
    else:
        url = edit(code_map)
        data = edit_post(code_map, valid_to=(day - timedelta(days=1)).isoformat())
    before = state()
    response = client.post(url, data)
    assert response.status_code == 200
    assert state() == before
