"""Method-register review of demonstration provenance and operator-facing descriptions."""

import re
from html import unescape
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse

from accounts.models import User
from attachments.inspection import inspect_bytes
from attachments.models import Attachment
from catalog.lab_tests import create_test
from catalog.method_models import Method
from core import demo
from core.management.commands.seed_demo import DEMO_LAB_NAME
from core.models import Announcement, AuditEvent, Lab
from core.page_docs import document_for_route

from . import method_helpers, test_method_seed
from .method_helpers import add_evidence, approve, ask, record, retire

reg = method_helpers.reg
demo_env = test_method_seed.demo_env

pytestmark = pytest.mark.django_db(transaction=True)


def test_demo_seed_preserves_staff_test_with_same_code(serology, serum, demo_env, monkeypatch):
    # A setup_lab laboratory bearing the demo name is supported but remains unsealed.
    # Staff use CBC as a local code for a different procedure before running seed_demo.
    monkeypatch.setenv("SETUP_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    call_command(
        "setup_lab",
        lab_name=DEMO_LAB_NAME,
        admin_username="review_operator",
        admin_email="review@example.invalid",
        stdout=StringIO(),
    )
    operator = User.objects.get(username="review_operator")
    local = create_test(
        actor=operator,
        code="CBC",
        name="Synthetic local comparison panel",
        section=serology,
        specimen_types=[serum],
        reason="Locally configured test",
    )
    original_revision = local.current_revision_id
    assert not Method.objects.exists() and not ask(local).allowed
    call_command("seed_demo", stdout=StringIO(), verbosity=0)
    assert not demo.is_sealed(Lab.objects.get())
    local.refresh_from_db()
    methods = list(local.methods.values_list("name", "status", "approved_by__username"))
    assert (methods, local.current_revision_id, ask(local).allowed) == (
        [],
        original_revision,
        False,
    )


def test_unsealed_laboratory_with_method_history_stays_ineligible_for_reset(reg, monkeypatch):
    method = record(reg.keeper, reg.test)
    add_evidence(reg.keeper, method)
    approve(reg.approver, method)
    before = list(AuditEvent.objects.order_by("pk").values_list("pk", "action"))
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    with pytest.raises(CommandError, match="Refusing to reset"):
        call_command("reset_demo", interactive=False, stdout=StringIO())
    assert reg.test.methods.get().approved_by == reg.approver
    assert list(AuditEvent.objects.order_by("pk").values_list("pk", "action")) == before


def test_test_page_marks_development_method_in_the_supervisor_notice(reg, client):
    method = record(reg.keeper, reg.test, is_demo=True)
    client.force_login(reg.keeper)
    response = client.get(reverse("catalog:test-detail", args=[reg.test.pk]))
    assert response.status_code == 200
    paragraphs = [
        unescape(re.sub(r"<[^>]+>", " ", paragraph))
        for paragraph in re.findall(r"<p\b[^>]*>(.*?)</p>", response.content.decode(), re.S)
    ]
    notice = next(paragraph for paragraph in paragraphs if "before recording another" in paragraph)
    assert method.name in notice
    assert "Demonstration value" in notice


def test_file_help_matches_retired_method_with_an_attachment(reg, client):
    method = record(reg.keeper, reg.test)
    evidence = add_evidence(
        reg.keeper,
        method,
        files=[inspect_bytes("review-report.txt", b"Synthetic observation.\n")],
    )
    approve(reg.approver, method)
    retire(reg.keeper, method)
    file = Attachment.objects.get(owner_type="catalog.methodevidence", owner_id=evidence.pk)
    url = reverse("catalog:method-file-withdraw", args=[file.pk])
    client.force_login(reg.keeper)
    page = client.get(reverse("catalog:method-detail", args=[method.pk]))
    assert page.status_code == 200 and f'href="{url}"' in page.content.decode()
    assert client.get(url).status_code == 200
    help_notes = document_for_route("catalog:method-file-withdraw")["good_to_know"]
    assert not any("only while the method is in development" in note for note in help_notes), (
        help_notes
    )


def test_register_help_explains_refusal_even_with_the_obsolete_setting(reg, settings):
    settings.ORDER_TESTS_WITHOUT_METHOD = True
    assert not reg.test.methods.exists() and not ask(reg.test).allowed
    notes = document_for_route("catalog:method-list")["good_to_know"]
    unconditional = "A test with no approved method cannot be ordered."
    assert any(note.startswith(unconditional) for note in notes), notes


def test_invalid_register_filter_describes_the_rows_it_withheld(reg, client):
    method = record(reg.keeper, reg.test)
    client.force_login(reg.keeper)
    response = client.get(reverse("catalog:method-list"), {"status": "unrecognized"})
    assert response.status_code == 200 and response.context["filter_form"].errors
    assert response.context["page_obj"].paginator.count == 0
    visible = response.content.decode().partition("<template data-vr-documentation-source>")[0]
    assert method.name not in visible
    assert "No methods are hidden by an invalid filter." not in visible


def test_public_demo_announces_the_pathologists_method_approval_authority(demo_env):
    call_command("seed_demo", announce_accounts=True, stdout=StringIO(), verbosity=0)
    assert Method.objects.filter(
        status="approved", approved_by__username="demo_pathologist"
    ).exists()
    summary = next(
        line
        for line in Announcement.objects.get(title="Demo accounts").body.splitlines()
        if line.startswith("**demo_pathologist**:")
    )
    assert "approv" in summary.casefold() and "method" in summary.casefold(), summary


def test_withdrawing_an_internal_file_describes_its_actual_audience(reg, client, clinic, make_user):
    method = record(reg.keeper, reg.test)
    evidence = add_evidence(
        reg.keeper, method, files=[inspect_bytes("review.txt", b"Synthetic evidence.\n")]
    )
    file = Attachment.objects.get(owner_type="catalog.methodevidence", owner_id=evidence.pk)
    portal = make_user("synthetic-portal-reader", client=clinic)
    download = reverse("attachments:download", args=[file.pk])
    client.force_login(portal)
    assert client.get(download).status_code == 404
    client.force_login(reg.keeper)
    withdraw = reverse("catalog:method-file-withdraw", args=[file.pk])
    form = client.get(withdraw)
    assert form.status_code == 200
    reason_help = form.context["form"].fields["reason"].help_text
    response = client.post(withdraw, {"reason": "Superseded report copy"}, follow=True)
    file.refresh_from_db()
    assert file.withdrawn_at is not None
    messages = [str(message) for message in response.context["messages"]]
    assert not any("Clients no longer reach" in line for line in [reason_help, *messages]), (
        reason_help,
        messages,
    )
