"""The method register's pages: who reaches each address by GET and by POST, the actions each page
offers by role and status, stale forms refused with the typing kept (also after a session limit),
ids that do not name a record, the approval page's refusals and its claim of the method it
replaces, evidence files uploaded and downloaded, and demonstration marking.

Synthetic data only."""

import html
import re
import threading
from datetime import timedelta
from itertools import count

import pytest
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError, connection, transaction
from django.db.models.functions import Now
from django.test import Client as BrowserClient
from django.urls import reverse

from accounts.models import AccountSession, KeptDraft
from attachments import owners
from attachments.inspection import inspect_bytes
from attachments.models import Attachment
from attachments.services import attach
from attachments.tests.conftest import PDF, image_bytes
from catalog import method_views, methods
from catalog.intervals import today
from catalog.lab_tests import add_component, create_test
from catalog.method_forms import replaces_value
from catalog.method_models import Method, MethodEvidence, MethodStatus
from catalog.models import ResultKind, Test, TestRevision
from clients.models import Client
from core.models import AuditEvent

from .conftest import KEEPERS, READERS
from .test_independent_method_forms import FormControls, expire_and_submit

pytestmark = pytest.mark.django_db
APPROVERS = ("admin", "supervisor", "pathologist")
CODES = count(1)


def body(response):
    """The page's text with HTML entities read, so a sentence with an apostrophe matches, without
    the page help (its labels name every action, whether or not the page offers it)."""
    page = re.sub(
        r"<template data-vr-documentation-source>.*?</template>",
        "",
        response.content.decode(),
        flags=re.S,
    )
    return html.unescape(page)


# Building the register through its services -----------------------------------------------------


@pytest.fixture
def approver(make_user):
    return make_user("approver", "pathologist", first_name="Pat", last_name="Approver")


def new_test(keeper, section, specimen_type, name=None):
    number = next(CODES)
    return create_test(
        actor=keeper,
        code=f"MV-{number}",
        name=name or f"Example test {number}",
        section=section,
        specimen_types=[specimen_type],
    )


def record(keeper, test, **extra):
    values = {"name": "Synthetic method A", "procedure_ref": "SOP-SER-001 rev 2", **extra}
    return methods.record_method(actor=keeper, test_id=test.pk, **values)


def add_evidence(keeper, method, files=(), **extra):
    method.refresh_from_db()
    values = {
        "kind": "verification",
        "title": "Synthetic verification report",
        "report_ref": "VR-2026-04 rev 1",
        "completed_on": today() - timedelta(days=3),
        "statement": "The synthetic record met the stated criteria.",
        **extra,
    }
    return methods.record_evidence(
        actor=keeper,
        method_id=method.pk,
        expected_revision=method.revision,
        files=list(files),
        **values,
    )


def approve(actor, method, replaces=None):
    method.refresh_from_db()
    return methods.approve_method(
        actor=actor, method_id=method.pk, expected_revision=method.revision, replaces_shown=replaces
    )


def build(keeper, approver, section, specimen_type):
    """A test with method 1 approved and method 2 in development, whose two evidence records are
    current, the first with a PDF file; and a second test with no method."""
    test = new_test(keeper, section, specimen_type)
    first = record(keeper, test)
    add_evidence(keeper, first)
    approve(approver, first)
    second = record(keeper, test, name="Synthetic method B", procedure_ref="SOP-SER-009 rev 1")
    with_file = add_evidence(keeper, second, files=[inspect_bytes("report.pdf", PDF)])
    add_evidence(keeper, second, title="Repeatability study", kind="validation")
    for item in (first, second):
        item.refresh_from_db()
    return {
        "test": test,
        "bare": new_test(keeper, section, specimen_type),
        "approved": first,
        "developing": second,
        "evidence": with_file,
        "file": Attachment.objects.get(owner_type="catalog.methodevidence", owner_id=with_file.pk),
    }


@pytest.fixture
def world(keeper, approver, serology, serum):
    return build(keeper, approver, serology, serum)


def urls(w):
    developing, approved = w["developing"], w["approved"]
    return {
        "method-list": reverse("catalog:method-list"),
        "method-create": reverse("catalog:method-create", args=[w["bare"].pk]),
        "method-detail": reverse("catalog:method-detail", args=[developing.pk]),
        "method-edit": reverse("catalog:method-edit", args=[developing.pk]),
        "method-correct": reverse("catalog:method-correct", args=[approved.pk]),
        "evidence-create": reverse("catalog:evidence-create", args=[developing.pk]),
        "evidence-withdraw": reverse(
            "catalog:evidence-withdraw", args=[developing.pk, w["evidence"].pk]
        ),
        "method-approve": reverse("catalog:method-approve", args=[developing.pk]),
        "method-retire": reverse("catalog:method-retire", args=[developing.pk]),
        "method-file-withdraw": reverse("catalog:method-file-withdraw", args=[w["file"].pk]),
    }


def valid_post(page, w):
    """A post each change page accepts from a reader allowed to make it."""
    developing, approved = w["developing"], w["approved"]
    for item in (developing, approved):
        item.refresh_from_db()
    return {
        "method-list": {},
        "method-detail": {},
        "method-create": {"name": "Synthetic method C", "procedure_ref": "SOP-SER-011 rev 1"},
        "method-edit": {
            "name": "Revised synthetic method B",
            "procedure_ref": developing.procedure_ref,
            "summary": "",
            "reason": "Clarify the synthetic name",
            "expected_revision": developing.revision,
        },
        "method-correct": {
            "name": "Synthetic method A test",
            "procedure_ref": approved.procedure_ref,
            "summary": "",
            "reason": "The name was shortened by mistake",
            "expected_revision": approved.revision,
        },
        "evidence-create": {
            "kind": "validation",
            "title": "Method comparison",
            "report_ref": "VAL-2026-02 rev 1",
            "completed_on": today().isoformat(),
            "statement": "The synthetic record met the criteria.",
            "expected_revision": developing.revision,
        },
        "evidence-withdraw": {"reason": "Superseded", "expected_revision": developing.revision},
        "method-approve": {
            "expected_revision": developing.revision,
            "test_revision_shown": developing.test.revision,
            "frozen_revision_shown": developing.test.current_revision_number,
            "replaces_shown": replaces_value(approved),
            "note": "",
        },
        "method-retire": {"reason": "Not pursued", "expected_revision": developing.revision},
        "method-file-withdraw": {"reason": "The wrong report was attached"},
    }[page]


READ_PAGES = ("method-list", "method-detail")
KEEPER_PAGES = (
    "method-create",
    "method-edit",
    "method-correct",
    "evidence-create",
    "evidence-withdraw",
    "method-retire",
)


def expected(role, page):
    """(GET status, POST status) for a staff role on a page."""
    if page in READ_PAGES:
        return 200, None
    if page in KEEPER_PAGES:
        return (200, 302) if role in KEEPERS else (403, 403)
    if page == "method-approve":
        return (200, 302) if role in APPROVERS else (403, 403)
    # Withdrawing a file is the attachments app's: supervisors (and the admin role) only; it
    # answers as not found for any other staff role.
    return (200, 302) if role in KEEPERS else (404, 404)


def state():
    return (
        sorted(Method.objects.values_list("pk", "name", "status", "revision")),
        sorted(MethodEvidence.objects.values_list("pk", "withdrawn_at")),
        sorted(Attachment.objects.values_list("pk", "withdrawn_at")),
        AuditEvent.objects.count(),
    )


# Who reaches each address ------------------------------------------------------------------------


@pytest.mark.parametrize("role", READERS)
def test_each_staff_role_on_every_address_by_get_and_post(
    client, make_user, keeper, approver, serology, serum, role
):
    """Every staff role reads the register and a method's page; the catalog's keepers open and
    submit the change pages; a supervisor, a pathologist or the admin role approves. Each POST is
    made against a fresh register, by an account that is none of the method's authors. A refused
    POST changes nothing and records nothing."""
    client.force_login(make_user(f"r-{role}", role))
    for page in urls(build(keeper, approver, serology, serum)):
        w = build(keeper, approver, serology, serum)
        url = urls(w)[page]
        get_status, post_status = expected(role, page)
        assert client.get(url).status_code == get_status, (role, page, "GET")
        if post_status is None:
            continue
        before = state()
        response = client.post(url, valid_post(page, w))
        assert response.status_code == post_status, (role, page, response.content[:600])
        if post_status != 302:
            assert state() == before, (role, page)


@pytest.mark.parametrize("audience", ["no-role", "superuser", "portal", "inactive", "anonymous"])
def test_accounts_without_a_laboratory_role_are_refused_on_every_address(
    client, make_user, world, audience
):
    accounts = {
        "no-role": lambda: make_user("plain", is_staff=True),
        "superuser": lambda: make_user("root", is_staff=True, is_superuser=True),
        "portal": lambda: make_user(
            "portal", client=Client.objects.create(name="Example Clinic", account_number="EXC")
        ),
        "inactive": lambda: make_user("gone", "supervisor", is_active=False),
        "anonymous": lambda: None,
    }
    account = accounts[audience]()
    if account is not None:
        client.force_login(account)
    before = state()
    for page, url in urls(world).items():
        for response in (client.get(url), client.post(url, valid_post(page, world))):
            if audience in ("inactive", "anonymous"):
                assert response.status_code == 302, (page, audience)
                assert reverse("account_login") in response["Location"]
            else:
                assert response.status_code == 403, (page, audience, response.status_code)
    assert state() == before


def test_a_role_removed_after_the_page_was_drawn_refuses_the_save(client, make_user, world):
    actor = make_user("leaving", "supervisor")
    client.force_login(actor)
    pages = urls(world)
    assert client.get(pages["method-edit"]).status_code == 200
    actor.groups.remove(Group.objects.get(name="supervisor"))
    before = state()
    for page in KEEPER_PAGES + ("method-approve",):
        assert client.post(pages[page], valid_post(page, world)).status_code == 403, page
    assert state() == before


# Missing and malformed ids -----------------------------------------------------------------------


def test_missing_and_malformed_ids_are_not_found(client, keeper, world):
    client.force_login(keeper)
    other = record(keeper, world["bare"])
    developing = world["developing"]
    missing = [
        reverse("catalog:method-detail", args=[999_999]),
        reverse("catalog:method-edit", args=[999_999]),
        reverse("catalog:method-correct", args=[999_999]),
        reverse("catalog:evidence-create", args=[999_999]),
        reverse("catalog:method-approve", args=[999_999]),
        reverse("catalog:method-retire", args=[999_999]),
        reverse("catalog:method-create", args=[999_999]),
        reverse("catalog:method-file-withdraw", args=[999_999]),
        # An evidence record of another method.
        reverse("catalog:evidence-withdraw", args=[other.pk, world["evidence"].pk]),
        reverse("catalog:evidence-withdraw", args=[developing.pk, 999_999]),
        # More digits than any id.
        "/catalog/methods/99999999999999999999999/",
        "/catalog/methods/99999999999999999999999/approve/",
        "/catalog/methods/abc/",
        "/catalog/methods/-1/edit/",
    ]
    before = state()
    for url in missing:
        assert client.get(url).status_code == 404, url
        assert client.post(url, {"reason": "x", "expected_revision": "1"}).status_code == 404, url
    assert state() == before


def test_a_file_of_another_kind_of_record_is_not_found_on_the_register(client, keeper):
    """A supervisor reaches the attachments app's withdrawal of any file they may read; the
    register's address answers only for files of method evidence."""
    farm = Client.objects.create(name="Example Farm")
    owners.register(
        "clients.client",
        readable=lambda user: Client.objects.all(),
        attachable=lambda user, record: True,
        page_url=lambda record, user: "/",
    )
    try:
        with transaction.atomic():
            attach(actor=keeper, owner=farm, files=[inspect_bytes("letter.pdf", PDF)])
        other = Attachment.objects.get(owner_type="clients.client")
        client.force_login(keeper)
        url = reverse("catalog:method-file-withdraw", args=[other.pk])
        assert client.get(url).status_code == 404
        assert client.post(url, {"reason": "Not this one"}).status_code == 404
        other.refresh_from_db()
        assert other.withdrawn_at is None
    finally:
        owners.unregister("clients.client")


@pytest.mark.parametrize(
    "page,field,value",
    [
        ("method-edit", "expected_revision", "abc"),
        ("method-edit", "expected_revision", "٣"),
        ("method-edit", "expected_revision", "9" * 40),
        ("method-retire", "expected_revision", ""),
        ("evidence-create", "completed_on", "2026-13-45"),
        ("evidence-create", "kind", "made-up"),
        ("method-approve", "replaces_shown", "abc"),
        ("method-approve", "replaces_shown", "9" * 40),
        ("method-approve", "expected_revision", "1e3"),
    ],
)
def test_malformed_posted_values_are_form_errors_not_server_errors(
    client, make_user, world, page, field, value
):
    client.force_login(make_user("other-supervisor", "supervisor"))
    data = valid_post(page, world) | {field: value}
    before = state()
    response = client.post(urls(world)[page], data)
    assert response.status_code == 200
    assert 'role="alert"' in body(response)
    assert state() == before


# Actions offered ---------------------------------------------------------------------------------


def actions(response):
    page = body(response)
    names = (
        "Edit method",
        "Correct method",
        "Add evidence",
        "Withdraw evidence",
        "Approve method",
        "Retire method",
        "Withdraw file",
    )
    return {name for name in names if f">{name}<" in page}


def test_actions_offered_by_role_and_status(client, make_user, keeper, approver, world):
    developing, approved = world["developing"], world["approved"]
    detail = lambda method: reverse("catalog:method-detail", args=[method.pk])  # noqa: E731
    # The keeper recorded the method in development and its evidence: an author.
    client.force_login(keeper)
    response = client.get(detail(developing))
    assert actions(response) == {
        "Edit method",
        "Add evidence",
        "Withdraw evidence",
        "Retire method",
        "Withdraw file",
    }
    assert method_views.AUTHOR_NOTE in body(response)
    # Another supervisor approves; a pathologist approves but changes nothing.
    client.force_login(make_user("second-supervisor", "supervisor"))
    assert "Approve method" in actions(client.get(detail(developing)))
    client.force_login(approver)
    response = client.get(detail(developing))
    assert actions(response) == {"Approve method"}
    assert method_views.AUTHOR_NOTE not in body(response)
    # Other staff read only.
    for role in ("technologist", "client_services", "billing"):
        client.force_login(make_user(f"reader-{role}", role))
        assert actions(client.get(detail(developing))) == set(), role
    # An approved method is corrected, given evidence or retired; its files are kept.
    client.force_login(keeper)
    assert actions(client.get(detail(approved))) == {
        "Correct method",
        "Add evidence",
        "Retire method",
    }
    # A retired method offers nothing but a supervisor's withdrawal of a file, which keeps it.
    developing.refresh_from_db()
    methods.retire_method(
        actor=keeper, method_id=developing.pk, expected_revision=developing.revision, reason="No"
    )
    assert actions(client.get(detail(developing))) == {"Withdraw file"}


def test_approve_is_not_offered_without_current_evidence_and_says_why(
    client, keeper, approver, world
):
    method = record(keeper, world["bare"])
    client.force_login(approver)
    response = client.get(reverse("catalog:method-detail", args=[method.pk]))
    assert "Approve method" not in actions(response)
    assert method_views.NEEDS_EVIDENCE_NOTE in body(response)


def test_the_method_page_says_what_approval_means_and_never_claims_more(client, keeper, world):
    client.force_login(keeper)
    for method in (world["approved"], world["developing"]):
        page = body(client.get(reverse("catalog:method-detail", args=[method.pk])))
        assert method_views.APPROVAL_MEANING in page
    page = client.get(reverse("catalog:method-detail", args=[world["approved"].pk]))
    text = re.sub(r"<[^>]+>", " ", body(page)).lower()
    for claim in ("is accredited", "is compliant", "is validated", "makes the laboratory"):
        assert claim not in text


def test_the_method_page_shows_evidence_corrections_revisions_and_history(
    client, keeper, approver, world
):
    approved = world["approved"]
    methods.correct_method(
        actor=keeper,
        method_id=approved.pk,
        expected_revision=approved.revision,
        reason="Typing error in the procedure",
        procedure_ref="SOP-SER-001 rev 3",
    )
    client.force_login(keeper)
    page = body(client.get(reverse("catalog:method-detail", args=[approved.pk])))
    assert "Synthetic verification report" in page
    assert "SOP-SER-001 rev 2" in page and "SOP-SER-001 rev 3" in page
    assert "Typing error in the procedure" in page
    assert "Pat Approver" in page  # approved by: the account's display name
    revision = world["test"].revisions.get(method=approved)
    assert reverse("catalog:test-revision", args=[world["test"].pk, revision.number]) in page
    for title in ("Method recorded", "Evidence recorded", "Method approved", "Method corrected"):
        assert title in page


# Stale forms keep the typing ---------------------------------------------------------------------


def bump(keeper, method):
    """Another person's save of the method meanwhile: its revision moves on."""
    method.refresh_from_db()
    methods.update_method(
        actor=keeper,
        method_id=method.pk,
        expected_revision=method.revision,
        reason="Meanwhile",
        summary=f"Changed meanwhile {next(CODES)}",
    )


@pytest.mark.parametrize(
    "page,typed",
    [
        ("method-edit", ("name", "Typed name kept after a refusal")),
        ("evidence-create", ("title", "Typed title kept after a refusal")),
        ("evidence-withdraw", ("reason", "Typed reason kept after a refusal")),
        ("method-retire", ("reason", "Typed reason kept after a refusal")),
    ],
)
def test_a_stale_form_is_refused_with_the_typing_kept(
    client, make_user, keeper, world, page, typed
):
    client.force_login(make_user("other-supervisor", "supervisor"))
    data = valid_post(page, world) | dict([typed])
    bump(keeper, world["developing"])
    before = state()
    response = client.post(urls(world)[page], data)
    assert response.status_code == 200
    text = body(response)
    assert methods.METHOD_CHANGED in text
    assert typed[1] in text
    assert state() == before


def test_a_correction_from_a_stale_page_is_refused_with_the_typing_kept(
    client, make_user, keeper, world
):
    approved = world["approved"]
    data = valid_post("method-correct", world) | {"name": "Typed correction kept"}
    methods.correct_method(
        actor=keeper,
        method_id=approved.pk,
        expected_revision=approved.revision,
        reason="Meanwhile",
        summary="Corrected meanwhile",
    )
    client.force_login(make_user("other-supervisor", "supervisor"))
    response = client.post(urls(world)["method-correct"], data)
    assert response.status_code == 200
    assert methods.METHOD_CHANGED in body(response)
    assert "Typed correction kept" in body(response)
    approved.refresh_from_db()
    assert approved.name == "Synthetic method A"


def test_a_deadlock_is_answered_like_a_stale_form(client, keeper, world, monkeypatch):
    class Deadlock(Exception):
        sqlstate = "40P01"

    def deadlocked(**kwargs):
        try:
            raise Deadlock
        except Deadlock as cause:
            raise OperationalError("deadlock detected") from cause

    monkeypatch.setattr(methods, "update_method", deadlocked)
    client.force_login(keeper)
    data = valid_post("method-edit", world) | {"name": "Kept through a deadlock"}
    response = client.post(urls(world)["method-edit"], data)
    assert response.status_code == 200
    text = body(response)
    assert "changed at the same moment" in text and "Kept through a deadlock" in text


def test_the_service_refusal_is_shown_on_the_form(client, keeper, world):
    """A method in development already: recording another is refused by the service, with what
    was typed kept."""
    client.force_login(keeper)
    url = reverse("catalog:method-create", args=[world["test"].pk])
    page = body(client.get(url))
    assert "Method 2 of this test is in development" in page  # said before typing
    response = client.post(url, {"name": "Typed anyway", "procedure_ref": "SOP-X"})
    assert response.status_code == 200
    assert "Typed anyway" in body(response)
    assert world["test"].methods.count() == 2


# Typing kept across a session limit --------------------------------------------------------------


def field_value(page, name):
    match = re.search(rf'name="{name}"[^>]*value="([^"]*)"', page) or re.search(
        rf'value="([^"]*)"[^>]*name="{name}"', page
    )
    return match.group(1) if match else None


def test_typing_kept_after_a_session_limit_is_saved_against_the_method_as_it_stood(keeper, world):
    """The page is drawn; the session passes its inactivity limit; the form is sent and kept;
    another person changes the method; the person signs in again and the form is drawn with what
    they typed and the revision they typed against; the save is refused as changed, with the
    typing kept."""
    developing = world["developing"]
    url = reverse("catalog:method-edit", args=[developing.pk])
    browser = BrowserClient()
    browser.force_login(keeper)
    page = body(browser.get(url))
    token = field_value(page, "_vr_kept")
    assert token, "the edit form keeps typing"
    drawn_revision = developing.revision
    AccountSession.objects.filter(user=keeper, ended_at__isnull=True).update(
        last_active_at=Now() - timedelta(minutes=31)
    )
    typed = {
        "_vr_kept": token,
        "name": "Typed before the session ended",
        "procedure_ref": developing.procedure_ref,
        "summary": "",
        "reason": "Typed reason",
        "expected_revision": str(drawn_revision),
    }
    sent = browser.post(url, typed, HTTP_REFERER="http://testserver" + url)
    assert sent.status_code == 302 and reverse("account_login") in sent["Location"]
    assert KeptDraft.objects.filter(user=keeper).exists()
    bump(keeper, developing)  # another person's save in between
    browser.force_login(keeper)
    page = body(browser.get(url))
    assert "Typed before the session ended" in page
    assert "This record changed after you typed it" in page
    assert field_value(page, "expected_revision") == str(drawn_revision)
    resent = {
        **typed,
        "_vr_kept": field_value(page, "_vr_kept"),
        "expected_revision": field_value(page, "expected_revision"),
    }
    response = browser.post(url, resent)
    assert response.status_code == 200
    assert methods.METHOD_CHANGED in body(response)
    assert "Typed before the session ended" in body(response)
    developing.refresh_from_db()
    assert developing.name == "Synthetic method B"


def bump_approved(keeper, method):
    """Another person's correction of the approved method meanwhile: its revision moves on."""
    method.refresh_from_db()
    methods.correct_method(
        actor=keeper,
        method_id=method.pk,
        expected_revision=method.revision,
        reason="Meanwhile",
        summary=f"Corrected meanwhile {next(CODES)}",
    )


@pytest.mark.parametrize(
    "page,typed,record",
    [
        ("method-correct", ("reason", "Correction typed before the limit"), "approved"),
        ("evidence-create", ("title", "Evidence typed before the limit"), "developing"),
        ("evidence-withdraw", ("reason", "Withdrawal typed before the limit"), "developing"),
        ("method-retire", ("reason", "Retirement typed before the limit"), "developing"),
    ],
)
def test_every_kept_form_saves_typing_against_the_method_as_it_stood(
    keeper, world, page, typed, record
):
    """For each form that keeps typing, as for the edit form above: drawn, the session
    passes its limit, the form is sent and kept, another person saves the method, sign in, the
    form is drawn again with the typing and the revision it was typed against, and the save is
    refused as changed with the typing kept and nothing saved."""
    method = world[record]
    url = urls(world)[page]
    browser = BrowserClient()
    browser.force_login(keeper)
    page_text = body(browser.get(url))
    token = field_value(page_text, "_vr_kept")
    assert token, f"{page} keeps typing"
    method.refresh_from_db()
    drawn_revision = method.revision
    AccountSession.objects.filter(user=keeper, ended_at__isnull=True).update(
        last_active_at=Now() - timedelta(minutes=31)
    )
    sent_data = {
        **{key: str(value) for key, value in valid_post(page, world).items()},
        typed[0]: typed[1],
        "_vr_kept": token,
        "expected_revision": str(drawn_revision),
    }
    sent = browser.post(url, sent_data, HTTP_REFERER="http://testserver" + url)
    assert sent.status_code == 302 and reverse("account_login") in sent["Location"]
    (bump_approved if record == "approved" else bump)(keeper, method)
    before = state()
    browser.force_login(keeper)
    page_text = body(browser.get(url))
    assert typed[1] in page_text
    assert field_value(page_text, "expected_revision") == str(drawn_revision)
    resent = {
        **sent_data,
        "_vr_kept": field_value(page_text, "_vr_kept"),
        "expected_revision": field_value(page_text, "expected_revision"),
    }
    response = browser.post(url, resent)
    assert response.status_code == 200
    assert methods.METHOD_CHANGED in body(response)
    assert typed[1] in body(response)
    assert state() == before


# Approval ----------------------------------------------------------------------------------------


def test_the_approval_page_refuses_an_author(client, keeper, world):
    """The keeper recorded the method and its evidence: the page says why, offers no submit, and a
    post is refused by the service with nothing saved."""
    client.force_login(keeper)
    url = urls(world)["method-approve"]
    page = body(client.get(url))
    assert method_views.AUTHOR_NOTE in page
    assert ">Approve method</button>" not in page
    before = state()
    response = client.post(url, valid_post("method-approve", world))
    assert response.status_code == 200
    assert methods.NOT_INDEPENDENT in body(response)
    assert state() == before


def test_the_approval_page_shows_what_it_replaces_and_posts_that_claim(client, approver, world):
    client.force_login(approver)
    url = urls(world)["method-approve"]
    page = body(client.get(url))
    approved = world["approved"]
    assert world["test"].name in page and world["test"].code in page
    assert approved.label in page and "Approving this method retires it" in page
    assert field_value(page, "replaces_shown") == replaces_value(approved)
    assert "Repeatability study" in page  # current evidence
    response = client.post(url, valid_post("method-approve", world))
    assert response.status_code == 302
    approved.refresh_from_db()
    world["developing"].refresh_from_db()
    assert approved.status == MethodStatus.RETIRED
    assert world["developing"].status == MethodStatus.APPROVED


@pytest.mark.parametrize("when", ["open", "recovered", "role-changed"])
def test_approval_is_refused_when_a_component_changes_after_the_page_is_drawn(
    client, keeper, approver, world, when
):
    test = world["test"]
    test.refresh_from_db()
    original_revision = test.current_revision.number
    client.force_login(approver)
    url = urls(world)["method-approve"]
    response = client.get(url)
    original_link = reverse("catalog:test-revision", args=[test.pk, original_revision])
    assert f'href="{original_link}">Revision {original_revision}</a>' in body(response)
    note = "Synthetic approval note typed before the component was added."
    posted = FormControls(response).values | {"note": note}
    assert posted["frozen_revision_shown"] == str(original_revision)
    if when == "recovered":
        expire_and_submit(client, approver, url, posted)

    add_component(actor=keeper, test_id=test.pk, code="NEW", name="New field", kind=ResultKind.TEXT)
    test.refresh_from_db()
    assert str(test.revision) == posted["test_revision_shown"]
    assert test.current_revision.number == original_revision + 1
    if when == "recovered":
        client.force_login(approver)
        recovered = FormControls(client.get(url)).values
        for name in ("note", "frozen_revision_shown", "approval_claim", "replaces_shown"):
            assert recovered[name] == posted[name]
        posted = recovered
    if when == "role-changed":
        role, _ = Group.objects.get_or_create(name="technologist")
        approver.groups.set([role])
    before = state()
    revisions = list(test.revisions.values_list("number", "method_id", "content"))

    response = client.post(url, posted)
    assert response.status_code == 200
    assert methods.APPROVAL_TEST_CHANGED in body(response)
    current_link = reverse("catalog:test-revision", args=[test.pk, test.current_revision.number])
    assert f'href="{current_link}">Revision {test.current_revision.number}</a>' in body(response)
    reviewed = FormControls(response).values
    assert reviewed["note"] == note
    assert reviewed["frozen_revision_shown"] == str(test.current_revision.number)
    assert state() == before
    assert list(test.revisions.values_list("number", "method_id", "content")) == revisions
    if when == "role-changed":
        assert "Your role does not permit method approval." in body(response)
        assert ">Approve method</button>" not in body(response)
        assert client.post(url, reviewed).status_code == 403
        assert state() == before
    else:
        assert client.post(url, reviewed).status_code == 302
        test.refresh_from_db()
        assert test.current_revision.method_id == world["developing"].pk
        assert test.current_revision.reason == note


@pytest.mark.parametrize("invalid", [None, "", "wrong", "0", "9" * 40])
def test_approval_refuses_a_missing_or_invalid_frozen_revision(client, approver, world, invalid):
    url = urls(world)["method-approve"]
    client.force_login(approver)
    posted = FormControls(client.get(url)).values
    before = state()
    posted["note"] = "Synthetic approval note."
    if invalid is None:
        del posted["frozen_revision_shown"]
    else:
        posted["frozen_revision_shown"] = invalid
    response = client.post(url, posted)
    assert response.status_code == 200
    assert methods.APPROVAL_TEST_CHANGED in body(response)
    assert FormControls(response).values["note"] == posted["note"]
    assert state() == before


@pytest.mark.parametrize("imported_revision", [False, True], ids=["no-revision", "pk-zero"])
def test_approval_shows_the_exact_test_revision_or_its_absence(
    client, keeper, approver, serology, serum, imported_revision
):
    if imported_revision:
        test = new_test(keeper, serology, serum)
        previous = test.current_revision
        with transaction.atomic():
            revision = TestRevision.objects.create(
                id=0,
                test=test,
                number=previous.number + 1,
                content=previous.content,
                created_by=keeper,
                reason="Imported synthetic revision",
            )
            test.current_revision = revision
            test.save(update_fields=["current_revision"])
        assert test.current_revision_id == 0
        shown_number = revision.number
    else:
        test = Test.objects.create(
            code="IMPORTED", name="Synthetic imported test", section=serology
        )
        assert test.current_revision_id is None
        shown_number = 0
    method = record(keeper, test)
    add_evidence(keeper, method)
    client.force_login(approver)
    url = reverse("catalog:method-approve", args=[method.pk])
    response = client.get(url)
    posted = FormControls(response).values
    assert posted["frozen_revision_shown"] == str(shown_number)
    assert posted["approval_claim"] == f"{test.revision}|{shown_number}|none"
    if imported_revision:
        link = reverse("catalog:test-revision", args=[test.pk, shown_number])
        assert f'href="{link}">Revision {shown_number}</a>' in body(response)
    else:
        assert "No revision yet" in body(response)
    assert client.post(url, posted).status_code == 302
    test.refresh_from_db()
    assert test.current_revision.number == shown_number + 1
    assert test.current_revision.method_id == method.pk


def test_an_approval_without_its_claim_or_with_another_is_refused(client, approver, world):
    client.force_login(approver)
    url = urls(world)["method-approve"]
    before = state()
    data = valid_post("method-approve", world)
    approved = world["approved"]
    stale = f"{approved.pk}:{approved.revision + 1}"  # the approved method as it no longer is
    for claim in (None, "none", str(world["developing"].pk), str(approved.pk), stale):
        posted = {key: value for key, value in data.items() if key != "replaces_shown"}
        if claim is not None:
            posted["replaces_shown"] = claim
        response = client.post(url, posted)
        assert response.status_code == 200, claim
        page = body(response)
        assert methods.APPROVED_ELSEWHERE in page, claim
        # Drawn again with the claim of what the page now shows.
        assert field_value(page, "replaces_shown") == replaces_value(world["approved"])
    assert state() == before


def test_a_method_with_no_approved_method_before_claims_none(
    client, keeper, approver, serology, serum
):
    test = new_test(keeper, serology, serum)
    method = record(keeper, test)
    add_evidence(keeper, method)
    client.force_login(approver)
    url = reverse("catalog:method-approve", args=[method.pk])
    page = body(client.get(url))
    assert field_value(page, "replaces_shown") == "none"
    assert "has no approved method now" in page
    method.refresh_from_db()
    response = client.post(
        url,
        {
            "expected_revision": method.revision,
            "test_revision_shown": test.revision,
            "frozen_revision_shown": test.current_revision_number,
            "replaces_shown": "none",
            "note": "First",
        },
    )
    assert response.status_code == 302
    method.refresh_from_db()
    assert method.status == MethodStatus.APPROVED


@pytest.mark.django_db(transaction=True)
def test_what_the_approval_page_shows_and_its_claim_come_from_one_reading(
    client, keeper, approver, serology, serum, monkeypatch
):
    """A second connection retires the approved method while the page is being drawn, after it
    read the method it replaces: the page still shows and claims that one (one snapshot), and the
    approval posted from it is refused; drawn again, the page shows no approved method and claims
    none, and that approval saves."""
    w = build(keeper, approver, serology, serum)
    approved, developing = w["approved"], w["developing"]
    original = method_views.replaces_value
    done = []

    def retire_meanwhile(method):
        if not done:
            done.append(True)

            def other():
                try:
                    approved.refresh_from_db()
                    methods.retire_method(
                        actor=keeper,
                        method_id=approved.pk,
                        expected_revision=approved.revision,
                        reason="Withdrawn by the manufacturer",
                    )
                finally:
                    connection.close()

            thread = threading.Thread(target=other)
            thread.start()
            thread.join()
        return original(method)

    monkeypatch.setattr(method_views, "replaces_value", retire_meanwhile)
    client.force_login(approver)
    url = reverse("catalog:method-approve", args=[developing.pk])
    page = body(client.get(url))
    assert done
    approved.refresh_from_db()
    assert approved.status == MethodStatus.RETIRED  # committed while the page was drawn
    assert "Approving this method retires it" in page  # as the reading saw it
    # The claim is the approved method as that reading saw it: the revision before its retirement.
    assert field_value(page, "replaces_shown") == f"{approved.pk}:{approved.revision - 1}"
    developing.refresh_from_db()
    posted = {
        "expected_revision": field_value(page, "expected_revision"),
        "test_revision_shown": field_value(page, "test_revision_shown"),
        "frozen_revision_shown": field_value(page, "frozen_revision_shown"),
        "replaces_shown": field_value(page, "replaces_shown"),
        "note": "",
    }
    response = client.post(url, posted)
    assert response.status_code == 200
    page = body(response)
    assert methods.APPROVED_ELSEWHERE in page
    assert "has no approved method now" in page
    assert field_value(page, "replaces_shown") == "none"
    posted["replaces_shown"] = "none"
    posted["frozen_revision_shown"] = field_value(page, "frozen_revision_shown")
    assert client.post(url, posted).status_code == 302
    developing.refresh_from_db()
    assert developing.status == MethodStatus.APPROVED


# Evidence files ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,data,content_type",
    [("report.pdf", PDF, "application/pdf"), ("chart.png", image_bytes("PNG"), "image/png")],
)
def test_evidence_uploaded_with_a_file_is_downloaded_by_staff_and_not_by_a_portal_account(
    client, make_user, keeper, world, name, data, content_type
):
    client.force_login(keeper)
    developing = world["developing"]
    upload = SimpleUploadedFile(name, data, content_type=content_type)
    post = valid_post("evidence-create", world) | {"files": [upload]}
    response = client.post(urls(world)["evidence-create"], post)
    assert response.status_code == 302, response.content[:800]
    evidence = developing.evidence.get(title="Method comparison")
    stored = Attachment.objects.get(owner_type="catalog.methodevidence", owner_id=evidence.pk)
    assert stored.original_name == name
    page = body(client.get(reverse("catalog:method-detail", args=[developing.pk])))
    download = reverse("attachments:download", args=[stored.pk])
    assert download in page
    for role in READERS:
        client.force_login(make_user(f"dl-{role}", role))
        answer = client.get(download)
        assert answer.status_code == 200, role
        assert b"".join(answer.streaming_content if answer.streaming else [answer.content]) == data
    portal = make_user("dl-portal", client=Client.objects.create(name="Example Farm"))
    client.force_login(portal)
    assert client.get(download).status_code == 404


def test_a_refused_file_keeps_the_typing_and_saves_nothing(client, keeper, world):
    client.force_login(keeper)
    upload = SimpleUploadedFile("report.pdf", b"%PDF-1.4\n<html>", content_type="application/pdf")
    post = valid_post("evidence-create", world) | {"files": [upload], "title": "Kept title"}
    before = state()
    response = client.post(urls(world)["evidence-create"], post)
    assert response.status_code == 200
    page = body(response)
    assert "Choose the files again" in page and "Kept title" in page
    assert state() == before


def test_evidence_cannot_be_completed_in_the_future(client, keeper, world):
    client.force_login(keeper)
    post = valid_post("evidence-create", world) | {
        "completed_on": (today() + timedelta(days=1)).isoformat()
    }
    response = client.post(urls(world)["evidence-create"], post)
    assert response.status_code == 200
    assert methods.EVIDENCE_FUTURE in body(response)


def test_a_supervisor_withdraws_a_file_of_a_method_in_development(client, keeper, world):
    client.force_login(keeper)
    response = client.post(urls(world)["method-file-withdraw"], {"reason": "Wrong report"})
    assert response.status_code == 302
    assert response["Location"] == reverse("catalog:method-detail", args=[world["developing"].pk])
    world["file"].refresh_from_db()
    assert world["file"].withdrawn_at is not None


# The register, the test page and the revision page -----------------------------------------------


def test_the_register_lists_every_method_filters_by_status_and_searches(client, keeper, world):
    client.force_login(keeper)
    url = reverse("catalog:method-list")
    page = body(client.get(url))
    test = world["test"]
    assert page.index("Method 2 · Synthetic method B") < page.index(
        "Method 1 · Synthetic method A"
    )  # each test's newest first
    approved_only = body(client.get(url, {"status": "approved"}))
    assert "Method 1 · Synthetic method A" in approved_only
    assert "Method 2 · Synthetic method B" not in approved_only
    assert "Method 2" in body(client.get(url, {"q": test.code}))
    nothing = body(client.get(url, {"q": "no-such-test"}))
    assert "No methods match these filters" in nothing
    assert client.get(url, {"status": "invented"}).status_code == 200


def test_the_register_is_empty_before_any_method(client, keeper):
    client.force_login(keeper)
    page = body(client.get(reverse("catalog:method-list")))
    assert "No methods recorded yet" in page


def test_the_test_page_shows_its_method_or_why_it_cannot_be_ordered(
    client, keeper, approver, serology, serum, settings
):
    client.force_login(keeper)
    test = new_test(keeper, serology, serum, name="Example test")
    detail = reverse("catalog:test-detail", args=[test.pk])
    create = reverse("catalog:method-create", args=[test.pk])
    page = body(client.get(detail))
    assert "none has been recorded" in page and create in page
    settings.ORDER_TESTS_WITHOUT_METHOD = True
    assert "none has been recorded" in body(client.get(detail))
    settings.ORDER_TESTS_WITHOUT_METHOD = False
    method = record(keeper, test)
    page = body(client.get(detail))
    assert "method 1 is in development" in page
    assert create not in page  # hidden while one is in development
    add_evidence(keeper, method)
    approve(approver, method)
    page = body(client.get(detail))
    assert "Performed under" in page and "Method 1 · Synthetic method A" in page
    assert "Pat Approver" in page and create in page
    method.refresh_from_db()
    methods.retire_method(
        actor=keeper, method_id=method.pk, expected_revision=method.revision, reason="Withdrawn"
    )
    assert "method 1 was retired on" in body(client.get(detail))
    client.force_login(approver)
    assert create not in body(client.get(detail))  # not a keeper


def test_the_revision_page_names_its_method(client, keeper, world):
    client.force_login(keeper)
    test = world["test"]
    named = test.revisions.get(method=world["approved"])
    page = client.get(reverse("catalog:test-revision", args=[test.pk, named.number]))
    assert world["approved"].label in body(page)
    first = test.revisions.get(number=1)
    page = client.get(reverse("catalog:test-revision", args=[test.pk, first.number]))
    assert "No method recorded" in body(page)


# Demonstration values ----------------------------------------------------------------------------


def test_a_demonstration_method_is_marked_wherever_it_is_shown(
    client, keeper, approver, serology, serum
):
    test = new_test(keeper, serology, serum)
    method = record(keeper, test, is_demo=True)
    add_evidence(keeper, method)
    mark = method_views.DEMO
    client.force_login(approver)
    pages = [
        reverse("catalog:method-list"),
        reverse("catalog:method-detail", args=[method.pk]),
        reverse("catalog:test-detail", args=[test.pk]),
        reverse("catalog:method-approve", args=[method.pk]),
    ]
    for url in pages:
        assert mark in body(client.get(url)), url
    method.refresh_from_db()
    response = client.post(
        reverse("catalog:method-approve", args=[method.pk]),
        {
            "expected_revision": method.revision,
            "test_revision_shown": test.revision,
            "frozen_revision_shown": test.current_revision_number,
            "replaces_shown": "none",
        },
        follow=True,
    )
    messages = [str(message) for message in response.context["messages"]]
    assert any(mark in message for message in messages), messages
    test.refresh_from_db()
    revision = reverse("catalog:test-revision", args=[test.pk, test.current_revision.number])
    assert mark in body(client.get(revision))
    client.force_login(keeper)
    for url in (
        reverse("catalog:method-correct", args=[method.pk]),
        reverse("catalog:evidence-create", args=[method.pk]),
        reverse("catalog:method-retire", args=[method.pk]),
    ):
        assert mark in body(client.get(url)), url
    other = record(keeper, new_test(keeper, serology, serum))
    page = body(client.get(reverse("catalog:method-detail", args=[other.pk])))
    assert mark not in page


@pytest.mark.parametrize("descending", [True, False])
def test_undated_methods_follow_the_approval_dates_in_both_sort_directions(
    client, keeper, approver, serology, serum, monkeypatch, settings, descending
):
    from datetime import timedelta

    from django.utils import timezone

    settings.TIME_ZONE = "UTC"
    test = new_test(keeper, serology, serum)
    earlier = record(keeper, test)
    add_evidence(keeper, earlier)
    yesterday = timezone.now() - timedelta(days=1)
    with monkeypatch.context() as clock:
        clock.setattr(timezone, "now", lambda: yesterday)
        approve(approver, earlier)
    later = record(keeper, test)
    add_evidence(keeper, later)
    approve(approver, later, replaces=earlier.pk)
    undated = record(keeper, test)
    client.force_login(keeper)
    sort = "-approved_on" if descending else "approved_on"
    response = client.get(reverse("catalog:method-list"), {"sort": sort})
    dates = [later.pk, earlier.pk] if descending else [earlier.pk, later.pk]
    assert [m.pk for m in response.context["page_obj"]] == [*dates, undated.pk]
