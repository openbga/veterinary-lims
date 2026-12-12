"""Independent method-register review. Exercise the controls the browser actually receives."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from html.parser import HTMLParser

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, connections
from django.db.models.functions import Now
from django.urls import reverse

from accounts.models import AccountSession
from attachments.models import Attachment
from attachments.tests.conftest import PDF
from catalog import methods
from catalog.intervals import today
from catalog.method_models import MethodStatus

from . import method_helpers as helpers
from .method_helpers import approved, developing

reg = helpers.reg

pytestmark = pytest.mark.django_db


class FormControls(HTMLParser):
    """Read only the inputs, selected options and textareas of the visible action form."""

    def __init__(self, response):
        super().__init__()
        assert response.status_code == 200
        self.values = {}
        self.in_form = False
        self.textarea = self.select = None
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        name = attrs.get("name")
        if tag == "form":
            self.in_form = "vr-form" in attrs.get("class", "").split()
        if not self.in_form:
            return
        if tag == "input" and name and attrs.get("type") != "file":
            self.values[name] = attrs.get("value", "")
        elif tag == "textarea":
            self.textarea = name
            self.values[name] = ""
        elif tag == "select":
            self.select = name
            self.values[name] = ""
        elif tag == "option" and self.select and "selected" in attrs:
            self.values[self.select] = attrs.get("value", "")

    def handle_data(self, data):
        if self.textarea:
            self.values[self.textarea] += data

    def handle_endtag(self, tag):
        if tag == "textarea" and self.textarea:
            # HTML drops the first newline immediately after a textarea start tag.
            self.values[self.textarea] = self.values[self.textarea].removeprefix("\n")
            self.textarea = None
        elif tag == "select":
            self.select = None
        elif tag == "form":
            self.in_form = False


def expire_and_submit(browser, user, url, data):
    """Exercise the session-limit middleware's normal expiry and keep path."""
    session = AccountSession.objects.get(user=user, ended_at__isnull=True)
    AccountSession.objects.filter(pk=session.pk).update(last_active_at=Now() - timedelta(hours=1))
    sent = browser.post(url, data, HTTP_REFERER="http://testserver" + url)
    assert sent.status_code == 302 and reverse("account_login") in sent.url
    session.refresh_from_db()
    assert session.ending == AccountSession.Ending.INACTIVITY


def edit_by_colleague(register, method, **change):
    method.refresh_from_db()
    change_service = methods.correct_method if method.is_approved else methods.update_method
    change_service(
        actor=register.keeper2,
        method_id=method.pk,
        expected_revision=method.revision,
        reason="Review copy corrected against the synthetic worksheet.",
        **change,
    )


def typed_fields(page):
    if page in ("method-correct", "method-edit"):
        return {"summary": "Revised working description", "reason": "Typed before the break"}
    if page == "evidence-create":
        return {
            "kind": "other",
            "title": "Draft evidence title",
            "report_ref": "DEMO-R9",
            "completed_on": (today() - timedelta(days=4)).isoformat(),
            "statement": "The recorded synthetic readings agreed.",
            "reason": "Typed before the break",
        }
    if page == "method-approve":
        return {"note": "I reviewed the synthetic comparison and its original wording."}
    return {"reason": "Typed before the break"}


def action_url(page, method):
    args = [method.pk]
    if page == "evidence-withdraw":
        args.append(method.evidence.get().pk)
    return reverse(f"catalog:{page}", args=args)


REVISIONED_ACTIONS = (
    "method-edit",
    "method-correct",
    "evidence-create",
    "evidence-withdraw",
    "method-retire",
    "method-approve",
)


@pytest.mark.parametrize("page", REVISIONED_ACTIONS)
def test_session_limit_returns_the_typed_values_and_refuses_the_intervening_edit(
    reg,
    client,
    page,
):
    method = approved(reg) if page == "method-correct" else developing(reg)
    actor = reg.approver if page == "method-approve" else reg.keeper
    url = action_url(page, method)
    client.force_login(actor)
    first = FormControls(client.get(url)).values
    typed = typed_fields(page)
    expire_and_submit(client, actor, url, first | typed)
    edit_by_colleague(reg, method, name="Name changed while the session was closed")
    client.force_login(actor)
    recovered = FormControls(client.get(url)).values
    assert {key: recovered.get(key) for key in typed} == typed
    assert recovered["expected_revision"] == first["expected_revision"]
    method.refresh_from_db()
    current_revision = method.revision
    denied = client.post(url, recovered)
    assert denied.status_code == 200 and methods.METHOD_CHANGED in denied.content.decode()
    assert all(FormControls(denied).values[key] == value for key, value in typed.items())
    method.refresh_from_db()
    assert method.revision == current_revision


@pytest.mark.parametrize("session_ended", (False, True))
def test_recording_from_the_previous_method_detects_a_correction_of_the_copied_procedure(
    reg,
    client,
    session_ended,
):
    previous = approved(reg)
    client.force_login(reg.keeper)
    url = reverse("catalog:method-create", args=[reg.test.pk])
    first = FormControls(client.get(url)).values
    assert first["procedure_ref"] == previous.procedure_ref
    typed = {"summary": "I changed only the principle field in the prefilled form."}
    data = first | typed
    if session_ended:
        expire_and_submit(client, reg.keeper, url, data)
    edit_by_colleague(reg, previous, procedure_ref="DEMO-CORRECTED revision 3")
    if session_ended:
        client.force_login(reg.keeper)
        data = FormControls(client.get(url)).values
        assert data["summary"] == typed["summary"]
    response = client.post(url, data)
    recorded = list(reg.test.methods.order_by("version").values_list("procedure_ref", flat=True))
    assert recorded == ["DEMO-CORRECTED revision 3"], (
        "The copied procedure changed while the preparer edited the summary. "
        f"The POST returned {response.status_code} and the register now has {recorded!r}."
    )
    assert response.status_code == 200
    assert FormControls(response).values["summary"] == typed["summary"]


def test_approval_refuses_when_the_replacement_target_has_a_different_displayed_name(reg, client):
    previous = approved(reg, name="Original displayed predecessor")
    candidate = developing(reg, name="Synthetic successor")
    url = action_url("method-approve", candidate)
    client.force_login(reg.approver)
    opened = client.get(url)
    assert previous.label in opened.content.decode()
    data = FormControls(opened).values | typed_fields("method-approve")
    edit_by_colleague(reg, previous, name="Corrected predecessor label")
    response = client.post(url, data)
    candidate.refresh_from_db()
    previous.refresh_from_db()
    assert (candidate.status, previous.status) == (
        MethodStatus.DEVELOPMENT,
        MethodStatus.APPROVED,
    ), (
        f"The approver saw a different name for the method being retired. "
        f"POST returned {response.status_code}, successor {candidate.status}, "
        f"predecessor {previous.status}."
    )
    assert response.status_code == 200
    assert FormControls(response).values["note"] == data["note"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("page", REVISIONED_ACTIONS)
def test_commit_during_form_draw_preserves_the_label_and_revision_reviewed(reg, client, page):
    method = approved(reg) if page == "method-correct" else developing(reg)
    url = action_url(page, method)
    actor = reg.approver if page == "method-approve" else reg.keeper
    client.force_login(actor)
    before = method.label
    new_name = "Name committed while preparing the response"
    changed = []

    def change_on_second_connection():
        try:
            edit_by_colleague(reg, method, name=new_name)
        finally:
            connections.close_all()

    # Pause after the reading's first account query and before the method and claim queries.
    # This is a real committed update; no method row, database result or clock is replaced.
    def commit_during_reading(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if (
            not changed
            and connection.in_atomic_block
            and 'FROM "accounts_user"' in sql
            and "SET TRANSACTION" not in sql
        ):
            # Middleware can open other transactions first. Only inject into the page reading.
            from core.concurrency import _IN_OWN_READING

            if _IN_OWN_READING.get():
                changed.append(True)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pool.submit(change_on_second_connection).result()
        return result

    with connection.execute_wrapper(commit_during_reading):
        drawn = client.get(url)
    assert changed
    method.refresh_from_db()
    assert method.name == new_name
    assert before in drawn.content.decode()
    assert new_name not in drawn.content.decode()
    data = FormControls(drawn).values | typed_fields(page)
    assert int(data["expected_revision"]) == method.revision - 1
    denied = client.post(url, data)
    assert denied.status_code == 200 and methods.METHOD_CHANGED in denied.content.decode()


def test_evidence_mixed_batch_with_unreadable_pdf_stores_neither_file_nor_evidence(reg, client):
    method = developing(reg)
    url = action_url("evidence-create", method)
    client.force_login(reg.keeper)
    data = FormControls(client.get(url)).values | typed_fields("evidence-create")
    evidence_ids = list(method.evidence.values_list("id", flat=True))
    files_before = Attachment.objects.count()
    response = client.post(
        url,
        data
        | {
            "files": [
                SimpleUploadedFile("valid.pdf", PDF, content_type="application/pdf"),
                SimpleUploadedFile(
                    "invalid.pdf", b"Not a PDF document.", content_type="application/pdf"
                ),
            ]
        },
    )
    assert response.status_code == 200
    assert "invalid.pdf" in response.content.decode()
    assert FormControls(response).values["title"] == data["title"]
    assert list(method.evidence.values_list("id", flat=True)) == evidence_ids
    assert Attachment.objects.count() == files_before
    method.refresh_from_db()
    assert str(method.revision) == data["expected_revision"]


def test_stale_edit_retains_typing_when_the_operator_still_reads_the_register(reg, client):
    """Architecture: an earlier-revision form is shown again to anyone still allowed to read."""
    from django.contrib.auth.models import Group

    method = developing(reg)
    client.force_login(reg.keeper)
    url = action_url("method-edit", method)
    typed = FormControls(client.get(url)).values | typed_fields("method-edit")
    edit_by_colleague(reg, method, name="New catalog wording")
    reg.keeper.groups.set([Group.objects.get_or_create(name="technologist")[0]])
    assert client.get(reverse("catalog:method-detail", args=[method.pk])).status_code == 200
    refused = client.post(url, typed)
    method.refresh_from_db()
    assert method.name == "New catalog wording" and method.summary != typed["summary"]
    assert typed["summary"] in refused.content.decode(), (
        f"The existing reader received HTTP {refused.status_code} and lost the typed summary."
    )


@pytest.mark.django_db(transaction=True)
def test_new_form_draws_the_source_name_and_procedure_from_the_same_reading(reg, client):
    source = approved(reg, name="Original synthetic source", procedure_ref="DEMO-OLD")
    client.force_login(reg.keeper)
    url = reverse("catalog:method-create", args=[reg.test.pk])
    committed = []

    def correct_source():
        try:
            edit_by_colleague(
                reg, source, name="Corrected synthetic source", procedure_ref="DEMO-NEW"
            )
        finally:
            connections.close_all()

    def intervene(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if not committed and 'FROM "catalog_method"' in sql and sql.lstrip().startswith("SELECT"):
            committed.append(True)
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(correct_source).result()
        return result

    with connection.execute_wrapper(intervene):
        drawn = client.get(url)
    assert committed
    controls = FormControls(drawn).values
    assert controls["name"] == "Original synthetic source"
    assert controls["procedure_ref"] == "DEMO-OLD"
    assert "Corrected synthetic source" not in drawn.content.decode()
    source.refresh_from_db()
    assert source.procedure_ref == "DEMO-NEW"


def test_evidence_file_withdrawal_reason_survives_expiry_and_a_colleagues_withdrawal(reg, client):
    from attachments.inspection import inspect_bytes
    from attachments.services import withdraw_attachment

    method = helpers.record(reg.keeper, reg.test)
    evidence = helpers.add_evidence(
        reg.keeper, method, files=[inspect_bytes("review.txt", b"Synthetic report.")]
    )
    file = Attachment.objects.get(owner_type="catalog.methodevidence", owner_id=evidence.pk)
    url = reverse("catalog:method-file-withdraw", args=[file.pk])
    client.force_login(reg.keeper)
    first = FormControls(client.get(url)).values
    note = "The duplicate synthetic report was attached in error."
    expire_and_submit(client, reg.keeper, url, first | {"reason": note})
    withdraw_attachment(actor=reg.keeper2, attachment_id=file.pk, reason="Earlier withdrawal.")
    client.force_login(reg.keeper)
    recovered = FormControls(client.get(url)).values
    assert recovered["reason"] == note
    denied = client.post(url, recovered)
    assert denied.status_code == 200 and denied.context["form"].errors
    assert FormControls(denied).values["reason"] == note
    file.refresh_from_db()
    assert file.withdrawal_reason == "Earlier withdrawal."
