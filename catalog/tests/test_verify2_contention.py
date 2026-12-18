"""The register's response to contention on a normal save or method evidence download."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import DatabaseError, connection
from django.urls import reverse
from psycopg import errors

from accounts.models import User
from attachments import views as attachment_views
from catalog import method_views, methods
from catalog.revisions import CHANGED_MEANWHILE

from . import method_helpers as helpers
from . import test_method_views as pages

approver = pages.approver
world = pages.world
pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("error", [errors.LockNotAvailable, errors.DeadlockDetected])
@pytest.mark.parametrize(
    ("page", "service", "typed_field"),
    [
        ("method-create", "record_method", "name"),
        ("method-edit", "update_method", "reason"),
        ("method-correct", "correct_method", "reason"),
        ("evidence-create", "record_evidence", "statement"),
        ("evidence-withdraw", "withdraw_evidence", "reason"),
        ("method-approve", "approve_method", "note"),
        ("method-retire", "retire_method", "reason"),
        ("method-file-withdraw", "withdraw_attachment", "reason"),
    ],
)
def test_method_form_answers_contention_at_save(
    client, keeper, approver, world, monkeypatch, page, service, typed_field, error
):
    """Submit through the real form and inject the driver's error at its write boundary."""

    def busy(**kwargs):
        raise DatabaseError() from error()

    owner = method_views if service == "withdraw_attachment" else methods
    monkeypatch.setattr(owner, service, busy)
    client.force_login(approver if page == "method-approve" else keeper)
    typed = f"Synthetic entry retained for {page}"
    data = pages.valid_post(page, world) | {typed_field: typed}
    before = pages.state()
    response = client.post(pages.urls(world)[page], data)
    assert response.status_code == 200
    assert CHANGED_MEANWHILE in response.context["form"].non_field_errors()
    assert typed in pages.body(response)
    assert before == pages.state()


@pytest.mark.django_db(transaction=True)
def test_method_evidence_download_answers_ordinary_account_lock_timeout(
    client, keeper, world, monkeypatch
):
    """A change of the reader's own sign-in factors holds the account FOR UPDATE."""
    original_read = attachment_views.readable_attachment
    holder = helpers.Holder()
    observed = []

    def hold_account():
        return User.objects.select_for_update().only("pk").get(pk=keeper.pk)

    with ThreadPoolExecutor(max_workers=1) as pool:

        def read_during_account_change(*args):
            # Start the other transaction when the request reaches its file read.
            # Its lock stays until PostgreSQL has actually answered the request.
            job = helpers.other_thread(pool, holder(hold_account))
            try:
                assert holder.held.wait(60)
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '250ms'")
                return original_read(*args)
            except DatabaseError as exc:
                observed.append(exc.__cause__.sqlstate)
                raise
            finally:
                holder.release()
                job.result(60)

        monkeypatch.setattr(attachment_views, "readable_attachment", read_during_account_change)
        client.force_login(keeper)
        client.raise_request_exception = False
        response = client.get(reverse("attachments:download", args=[world["file"].pk]))

    # As for other pages, the timeout during a plain read surfaces as an error.
    # The download attempted to hold the current account and timed out.
    assert observed == ["55P03"]
    assert response.status_code == 500


@pytest.mark.parametrize("error", [errors.LockNotAvailable, errors.DeadlockDetected])
@pytest.mark.parametrize("phase", ["list", "detail", "before-save", "redisplay"])
def test_method_page_answers_contention_while_reading(
    client, keeper, world, monkeypatch, phase, error
):
    """Inject a driver error at a register SELECT, outside the write service."""
    page = {"list": "method-list", "detail": "method-detail"}.get(phase, "method-edit")
    urls = pages.urls(world)
    data = {}
    typed = ""
    ready = phase != "redisplay"
    injected = False
    if page == "method-edit":
        typed = "Synthetic reason from the open edit form"
        data = pages.valid_post(page, world) | {"reason": typed}
        if phase == "redisplay":
            # An incomplete name makes the page draw the bound form a second time.
            # Let the preliminary SELECT finish and arm the fault only after validation.
            data["name"] = ""
            original_validate = method_views.MethodEditForm.is_valid

            def validate(form):
                nonlocal ready
                valid = original_validate(form)
                if not valid:
                    ready = True
                return valid

            monkeypatch.setattr(method_views.MethodEditForm, "is_valid", validate)
    elif phase == "list":
        typed = "Synthetic register query"
        data = {"q": typed}

    def fail_one_read(execute, sql, params, many, context):
        nonlocal injected
        if ready and not injected and 'FROM "catalog_method"' in sql and sql.startswith("SELECT"):
            injected = True
            raise DatabaseError() from error()
        return execute(sql, params, many, context)

    client.force_login(keeper)
    client.raise_request_exception = False
    before = pages.state()
    with connection.execute_wrapper(fail_one_read):
        submit = client.post if page == "method-edit" else client.get
        response = submit(urls[page], data)

    assert injected, f"The expected register read was not reached during {phase}."
    assert pages.state() == before
    # Plain reads use the same error handling as the rest of the catalog.
    # The write paths answer contention as a stale form. Nothing was saved.
    assert response.status_code == 500, f"{phase} with SQLSTATE {error.sqlstate}"
