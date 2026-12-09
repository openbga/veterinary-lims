"""Code map form recovery and consistent render-time claims on synthetic records."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from html import unescape
from queue import Queue
from time import monotonic, sleep

import pytest
from django.core import signing
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.models.functions import Now
from django.test import Client
from django.urls import reverse

from accounts import kept, sessions
from accounts.models import AccountSession
from terminology import importing, services, views
from terminology.tests.conftest import PASSWORD
from terminology.tests.pages import CREATE, IMPORT, content, create_post, edit, field_value, state
from terminology.tests.test_concurrency import backend_pid, in_thread
from terminology.tests.test_import_views import csv_bytes, good_row, upload

pytestmark = pytest.mark.django_db(transaction=True)


def sign_in(browser, user, url=None):
    url = url or reverse("account_login")
    page = browser.get(url)
    response = post_form(browser, url, page, {"login": user.username, "password": PASSWORD})
    assert response.status_code == 302
    return response.url


def post_form(browser, url, page, data):
    token = field_value(page, "csrfmiddlewaretoken")
    assert token
    return browser.post(
        url, {**data, "csrfmiddlewaretoken": token}, HTTP_REFERER=f"http://testserver{url}"
    )


def browser_for(user):
    browser = Client(enforce_csrf_checks=True)
    sign_in(browser, user)
    return browser


def expire_while_posting(browser, url, page, data):
    """Age activity timestamps as the shared session-limit tests do. Let middleware end it."""
    session_id = browser.session[sessions.SESSION_KEY]
    assert (
        AccountSession.objects.filter(pk=session_id, ended_at__isnull=True).update(
            started_at=Now() - timedelta(hours=2), last_active_at=Now() - timedelta(hours=1)
        )
        == 1
    )
    response = post_form(browser, url, page, data)
    assert response.status_code == 302
    assert response.url.startswith(reverse("account_login") + "?next=")
    assert AccountSession.objects.get(pk=session_id).ending == AccountSession.Ending.INACTIVITY
    return response.url


def displayed_values(page, fields):
    values = {name: field_value(page, name) for name in fields}
    if "local_kind" in values:
        choice = re.search(
            r'<select[^>]*name="local_kind"[^>]*>(.*?)</select>', content(page), re.S
        )
        assert choice
        selected = re.search(r'<option value="([^"]*)"[^>]*\sselected(?:\s|>|=)', choice.group(1))
        values["local_kind"] = selected.group(1) if selected else ""
    assert all(value is not None for value in values.values()), values
    return {name: unescape(value) for name, value in values.items()}


def edit_fields(page, **changes):
    return (
        displayed_values(
            page,
            (
                "code",
                "display",
                "system_release",
                "valid_to",
                "note",
                "reason",
                "expected_revision",
            ),
        )
        | changes
    )


def confirm_fields(page):
    return {"step": "commit", **displayed_values(page, ("payload", "token"))}


@pytest.mark.parametrize("prefilled", [False, True], ids=["blank", "from-unmapped-list"])
def test_new_map_restores_kind_and_system_and_rechecks_current_maps(
    keeper, make_user, day, prefilled
):
    browser = browser_for(keeper)
    initial = {
        "local_kind": "breed",
        "local_code": "DOG/OTHER",
        "system": "Original synthetic terms",
    }
    url = (
        reverse(
            "terminology:map-create",
            query={
                "kind": initial["local_kind"],
                "local_code": initial["local_code"],
                "system": initial["system"],
            },
        )
        if prefilled
        else CREATE
    )
    page = browser.get(url)
    if prefilled:
        assert displayed_values(page, initial) == initial
    typed = create_post(
        day,
        local_kind="breed",
        local_code="DOG/EXAMPLE",
        system="Synthetic terms in use",
        note="Map from the laboratory's synthetic reference",
    )
    marker = field_value(page, kept.FIELD)
    assert marker
    login_url = expire_while_posting(browser, url, page, {**typed, kept.FIELD: marker})

    other_browser = browser_for(make_user("map-new-other", "supervisor"))
    other = post_form(
        other_browser, CREATE, other_browser.get(CREATE), {**typed, "code": "EX-SECOND"}
    )
    assert other.status_code == 302
    back = sign_in(browser, keeper, login_url)
    assert back == url
    recovered = browser.get(back)
    assert "is back in the form" in content(recovered)
    values = displayed_values(recovered, typed)
    before = state()
    if not prefilled and values["system"] == "":
        refused = post_form(browser, url, recovered, values)
        assert refused.status_code == 200
        assert "This field is required." in refused.context["form"].errors["system"]
        assert state() == before
    assert values == typed

    refused = post_form(browser, url, recovered, values)
    assert refused.status_code == 200
    assert "already has a map" in content(refused)
    assert displayed_values(refused, typed) == typed
    assert state() == before


@pytest.mark.parametrize("action", ["correct", "end"])
def test_map_edit_restores_original_revision_and_refuses_stale_changes(
    keeper, make_user, add_map, day, action
):
    record = add_map(display="Initial synthetic display", note="Initial map note")
    url = edit(record)
    browser = browser_for(keeper)
    page = browser.get(url)
    changes = (
        {"display": "Corrected synthetic display"}
        if action == "correct"
        else {"valid_to": (day + timedelta(days=10)).isoformat()}
    )
    typed = edit_fields(page, reason=f"Synthetic change to {action} this map", **changes)
    assert typed["expected_revision"] == str(record.revision)
    marker = field_value(page, kept.FIELD)
    assert marker
    login_url = expire_while_posting(browser, url, page, {**typed, kept.FIELD: marker})

    other_browser = browser_for(make_user(f"map-{action}-other", "supervisor"))
    other_page = other_browser.get(url)
    other_edit = edit_fields(other_page, note="Another supervisor's update", reason="Updated note")
    assert post_form(other_browser, url, other_page, other_edit).status_code == 302
    back = sign_in(browser, keeper, login_url)
    assert back == url
    recovered = browser.get(back)
    assert "This record changed after you typed it" in content(recovered)
    values = displayed_values(recovered, typed)
    assert values == typed

    before = state()
    refused = post_form(browser, url, recovered, values)
    assert refused.status_code == 200
    assert services.MAP_CHANGED in content(refused)
    assert displayed_values(refused, typed) == typed
    assert state() == before


def test_import_confirmation_leaves_file_unselected_after_session_limit(keeper, make_user, day):
    browser = browser_for(keeper)
    data = csv_bytes([good_row(day)])
    page = browser.get(IMPORT)
    preview = post_form(
        browser,
        IMPORT,
        page,
        {"step": "preview", "file": SimpleUploadedFile("synthetic-maps.csv", data, "text/csv")},
    )
    assert "Will be added" in content(preview)
    before = state()
    login_url = expire_while_posting(browser, IMPORT, preview, confirm_fields(preview))
    assert state() == before

    other_browser = browser_for(make_user("map-import-other", "supervisor"))
    assert (
        post_form(other_browser, CREATE, other_browser.get(CREATE), create_post(day)).status_code
        == 302
    )
    back = sign_in(browser, keeper, login_url)
    assert back == IMPORT
    reopened = browser.get(back)
    assert field_value(reopened, "file") == ""
    assert field_value(reopened, "token") is None
    assert field_value(reopened, "payload") is None
    assert "The file is read, not kept" in content(reopened)

    before = state()
    refreshed = post_form(
        browser,
        IMPORT,
        reopened,
        {"step": "preview", "file": SimpleUploadedFile("synthetic-maps.csv", data, "text/csv")},
    )
    assert "Already mapped" in content(refreshed)
    assert "Nothing new" in content(refreshed)
    assert field_value(refreshed, "token") is None
    assert state() == before


def save_map(editor, record, **changes):
    assert connection.get_autocommit()
    browser = browser_for(editor)
    url = edit(record)
    page = browser.get(url)
    assert post_form(browser, url, page, edit_fields(page, **changes)).status_code == 302


def test_edit_status_and_revision_agree_when_an_end_commits_during_render(
    client, keeper, make_user, add_map, day, monkeypatch
):
    record = add_map()
    editor = make_user("map-render-edit-other", "supervisor")
    client.force_login(keeper)
    original_revision = record.revision
    url = edit(record)
    render = views.render
    reader_pid = backend_pid()

    def end_map():
        assert backend_pid() != reader_pid
        save_map(editor, record, valid_to=day.isoformat(), reason="Ended synthetic map today")

    def commit_before_render(request, template_name, context):
        if request.user.pk == keeper.pk and template_name == "terminology/map_form.html":
            with ThreadPoolExecutor(max_workers=1) as pool:
                in_thread(pool, end_map).result(timeout=20)
        return render(request, template_name, context)

    monkeypatch.setattr(views, "render", commit_before_render)
    response = client.get(url)
    assert response.status_code == 200
    record.refresh_from_db()
    assert record.revision == original_revision + 1 and record.valid_to == day
    page = content(response)
    assert "(in use)" in page or "(ended)" in page
    assert displayed_values(response, ("expected_revision", "valid_to")) == (
        {"expected_revision": str(original_revision), "valid_to": ""}
        if "(in use)" in page
        else {"expected_revision": str(record.revision), "valid_to": day.isoformat()}
    )


def wait_for_write_or_key_lock(writer, writer_pid):
    deadline = monotonic() + 20
    while monotonic() < deadline:
        if writer.done():
            writer.result()
            return
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT EXISTS (SELECT FROM pg_locks WHERE pid = %s "
                "AND locktype = 'advisory' AND NOT granted)",
                [writer_pid],
            )
            if cursor.fetchone()[0]:
                return
        sleep(0.05)
    pytest.fail("The editor neither reached the key lock nor saved promptly")


def test_import_render_keeps_row_results_and_claim_from_the_same_reading(
    client, keeper, make_user, add_map, day, monkeypatch
):
    original = add_map(display="Dog (example)", system_release="2026.1")
    editor = make_user("map-render-import-other", "supervisor")
    client.force_login(keeper)
    data = csv_bytes([good_row(day), good_row(day, local_code="CAT", code="EX-OTHER")])
    baseline = upload(client, data)
    assert "Already mapped" in content(baseline)
    claim = signing.loads(field_value(baseline, "token"), salt=importing.TOKEN_SALT)
    render = views.render
    fingerprint = importing._state
    reader_pid = backend_pid()
    connected = Queue(maxsize=1)
    writer = None

    def correct_map():
        connected.put(backend_pid())
        save_map(
            editor, original, note="The other supervisor corrected this map", reason="Added note"
        )

    def start_write_after_fingerprint(keys):
        nonlocal writer
        result = fingerprint(keys)
        writer = in_thread(pool, correct_map)
        writer_pid = connected.get(timeout=20)
        assert writer_pid != reader_pid
        wait_for_write_or_key_lock(writer, writer_pid)
        return result

    def commit_before_render(request, template_name, context, **kwargs):
        if template_name == "terminology/map_import.html":
            assert writer is not None
            writer.result(timeout=20)
        return render(request, template_name, context, **kwargs)

    with ThreadPoolExecutor(max_workers=1) as pool, monkeypatch.context() as pause:
        pause.setattr(importing, "_state", start_write_after_fingerprint)
        pause.setattr(views, "render", commit_before_render)
        response = upload(client, data)
    assert response.status_code == 200
    original.refresh_from_db()
    assert original.revision == 2
    assert "Already mapped" in content(response)
    assert "Will be added" in content(response)
    assert signing.loads(field_value(response, "token"), salt=importing.TOKEN_SALT) == claim

    before = state()
    refused = client.post(IMPORT, confirm_fields(response))
    assert refused.status_code == 200
    assert importing.STALE in content(refused)
    assert "Rows refused" in content(refused)
    assert field_value(refused, "token") is None
    assert state() == before
