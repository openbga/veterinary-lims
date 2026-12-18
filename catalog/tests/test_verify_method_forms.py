"""Verification of method forms after a session limit or an intervening catalog change."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from django.contrib.auth.models import Group
from django.db import connection
from django.urls import reverse

from attachments.inspection import inspect_bytes
from attachments.models import Attachment
from attachments.services import withdraw_attachment
from catalog.method_models import MethodStatus

from . import method_helpers as helpers
from .test_independent_method_forms import FormControls, edit_by_colleague, expire_and_submit

reg = helpers.reg
pytestmark = pytest.mark.django_db(transaction=True)


def commit_elsewhere(change):
    with ThreadPoolExecutor(max_workers=1) as pool:
        return helpers.other_thread(pool, change).result(timeout=60)


def become_reader(actor):
    role, _ = Group.objects.get_or_create(name="technologist")
    actor.groups.set([role])


def test_recovered_approval_note_still_refers_to_predecessor_seen(reg, client):
    previous = helpers.approved(reg, name="Synthetic comparison A")
    candidate = helpers.developing(reg, name="Synthetic comparison B")
    url = reverse("catalog:method-approve", args=[candidate.pk])
    client.force_login(reg.approver)
    first = FormControls(client.get(url)).values
    note = "Replacement reviewed against the comparison named Synthetic comparison A."
    expire_and_submit(client, reg.approver, url, first | {"note": note})
    commit_elsewhere(lambda: edit_by_colleague(reg, previous, name="Revised comparison name"))

    client.force_login(reg.approver)
    restored = FormControls(client.get(url)).values
    assert restored["note"] == note
    response = client.post(url, restored)
    candidate.refresh_from_db()
    previous.refresh_from_db()
    assert (candidate.status, previous.status) == (
        MethodStatus.DEVELOPMENT,
        MethodStatus.APPROVED,
    ), f"Submitting the recovered note after the rename returned {response.status_code}"
    assert response.status_code == 200 and response.context["form"].errors
    assert FormControls(response).values["note"] == note


def test_recovered_new_method_remembers_which_source_had_the_revision(reg, client):
    previous = helpers.approved(reg, name="Synthetic source A", procedure_ref="SYN-A")
    url = reverse("catalog:method-create", args=[reg.test.pk])
    client.force_login(reg.keeper)
    first = FormControls(client.get(url)).values
    assert first["procedure_ref"] == previous.procedure_ref
    typed = "Alternative reading for the synthetic first comparison."
    expire_and_submit(client, reg.keeper, url, first | {"summary": typed})

    def replace_source():
        replacement = helpers.record(reg.keeper2, reg.test, name="Source B", procedure_ref="SYN-B")
        helpers.add_evidence(reg.keeper2, replacement)
        return helpers.approve(reg.approver, replacement, replaces=previous.pk)

    replacement = commit_elsewhere(replace_source)
    assert replacement.revision == int(first["copied_revision"])
    previous.refresh_from_db()
    assert previous.is_retired
    client.force_login(reg.keeper)
    restored = FormControls(client.get(url)).values
    assert restored["summary"] == typed and restored["procedure_ref"] == "SYN-A"
    response = client.post(url, restored)
    assert reg.test.methods.count() == 2, (
        f"Recovered text from {previous.pk} was posted with source {restored['copied_from']}; "
        f"POST returned {response.status_code}."
    )
    assert response.status_code == 200 and response.context["form"].errors
    assert FormControls(response).values["summary"] == typed


@pytest.mark.parametrize("page", ["correct", "retire", "create", "approve", "file-withdraw"])
def test_readers_keep_their_stale_method_action_after_losing_the_write_role(reg, client, page):
    previous = helpers.approved(reg)
    actor = reg.approver if page == "approve" else reg.keeper
    field = "note" if page == "approve" else "reason"
    typed = "The earlier synthetic comparison used the original description."
    method = helpers.developing(reg) if page == "approve" else previous
    target = reg.test.pk if page == "create" else method.pk
    route = f"catalog:method-{page}"
    if page == "file-withdraw":
        evidence = helpers.add_evidence(
            reg.keeper, method, files=[inspect_bytes("comparison.txt", b"Synthetic comparison.")]
        )
        target = Attachment.objects.get(
            owner_type="catalog.methodevidence", owner_id=evidence.pk
        ).pk

    client.force_login(actor)
    url = reverse(route, args=[target])
    posted = FormControls(client.get(url)).values | {field: typed}

    def change_record_and_role():
        if page == "file-withdraw":
            withdraw_attachment(
                actor=reg.keeper2, attachment_id=target, reason="Earlier synthetic withdrawal."
            )
        else:
            edit_by_colleague(reg, previous, name="Corrected synthetic description")
        become_reader(actor)

    commit_elsewhere(change_record_and_role)
    assert client.get(reverse("catalog:method-detail", args=[method.pk])).status_code == 200
    response = client.post(url, posted)
    previous.refresh_from_db()
    assert previous.status == MethodStatus.APPROVED
    assert reg.test.methods.count() == (2 if page == "approve" else 1)
    if page == "file-withdraw":
        assert (
            Attachment.objects.get(pk=target).withdrawal_reason == "Earlier synthetic withdrawal."
        )
    assert response.status_code == 200, (
        f"Staff reader lost the typed {field} on HTTP {response.status_code}"
    )
    assert FormControls(response).values[field] == typed
    assert response.context["form"].errors


def test_file_confirmation_reads_one_state_while_another_keeper_withdraws(reg, client):
    method = helpers.developing(reg)
    evidence = helpers.add_evidence(
        reg.keeper, method, files=[inspect_bytes("snapshot.txt", b"Synthetic snapshot.")]
    )
    file = Attachment.objects.get(owner_type="catalog.methodevidence", owner_id=evidence.pk)
    url = reverse("catalog:method-file-withdraw", args=[file.pk])
    client.force_login(reg.keeper)
    committed = []

    def during_read(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if not committed and connection.in_atomic_block and 'FROM "attachments_attachment"' in sql:
            first = commit_elsewhere(
                lambda: withdraw_attachment(
                    actor=reg.keeper2, attachment_id=file.pk, reason="First keeper's reason."
                )
            )
            committed.append(first.pk)
        return result

    with connection.execute_wrapper(during_read):
        page = client.get(url)
    assert committed == [file.pk] and page.status_code == 200
    assert not page.context["blocked"] and "snapshot.txt" in page.content.decode()
    posted = FormControls(page).values | {"reason": "Second keeper's reason."}
    stale = client.post(url, posted)
    assert stale.status_code == 200 and stale.context["form"].errors
    assert FormControls(stale).values["reason"] == posted["reason"]
    file.refresh_from_db()
    assert file.withdrawal_reason == "First keeper's reason."


def test_prefilled_form_requires_the_source_of_its_displayed_text(reg, client):
    previous = helpers.approved(reg)
    client.force_login(reg.keeper)
    url = reverse("catalog:method-create", args=[reg.test.pk])
    displayed = client.get(url).context["form"]
    assert displayed.initial["copied_from"] == previous.pk
    # Validate the visible data of this prefilled form without its source metadata.
    # A first-ever method has no source, whereas this form did copy an existing record.
    fields = {field.name: field.value() or "" for field in displayed.visible_fields()}
    bound = type(displayed)(data=fields, initial=displayed.initial)
    assert not bound.is_valid(), "The prefilled form validated after losing both source fields."
