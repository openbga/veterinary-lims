"""Authorization, signed snapshots and preservation of private records through the actual forms."""

import json

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.urls import reverse

from accessions.services import cancel_accession
from accessions.specimens import correct_specimen
from accessions.tests.conftest import PASSWORD
from accounts.models import SignInEvent
from accounts.tests.test_confirm_identity import records
from core import signoffs
from core.models import AccessKind, AccessRecord, AuditEvent, SignOff
from custody import services
from custody.chain import STALE, read_chains
from custody.models import CustodyEvent, LegalCase
from reports.tests.conftest import pdf_text

from .examples import handover, moment, shown, signed, transfer, url

pytestmark = [pytest.mark.django_db, pytest.mark.confirmation]


def test_mark_is_attributed_permanent_and_separate_from_accession(client, accession, cs):
    client.force_login(cs)
    record = reverse("accessions:detail", args=[accession.pk])
    path = url("mark", accession)
    assert path in client.get(record).content.decode()
    token = shown(client, path)
    assert client.post(path, {"shown": token}).status_code == 200
    assert not LegalCase.objects.exists()
    saved = client.post(path, {"shown": token, "confirm": "on"})
    assert saved.url == url("detail", accession)
    case = LegalCase.objects.get()
    assert case.pk == accession.pk and case.marked_by == cs
    assert AuditEvent.objects.get(action="custody.marked").actor == cs
    assert saved.url in client.get(record).content.decode()
    assert "No specimens yet" in client.get(saved.url).content.decode()
    assert client.post(path, {"shown": token, "confirm": "on"}).status_code == 200
    assert AuditEvent.objects.filter(action="custody.marked").count() == 1
    revision = accession.revision
    accession.refresh_from_db()
    assert accession.revision == revision and not SignOff.objects.exists()


def test_real_password_required_despite_recent_confirmation_and_privacy(
    client, marked, specimen, cs, caplog
):
    client.force_login(cs)
    records(client, cs, "password")
    path = url("record", marked, specimen)
    data = transfer(client, path)
    for bad in ("", "not-the-password"):
        refused = client.post(path, {**data, "confirm_password": bad})
        assert refused.status_code == 200
        html = refused.content.decode()
        assert "Sky Example" in html and "EX-16" in html and "not-the-password" not in html
        assert "confirm_password" in refused.context["form"].errors
        assert not CustodyEvent.objects.exists() and not SignOff.objects.exists()
    assert SignInEvent.objects.filter(kind=SignInEvent.Kind.REAUTHENTICATION_FAILED).exists()
    response = client.post(path, data)
    assert response.status_code == 302
    event = CustodyEvent.objects.select_related("signature").get()
    sig = event.signature
    assert signoffs.intact(sig)
    assert sig.signed_by_id == event.recorded_by_id == cs.pk
    assert sig.record_id == event.pk and sig.record_type == "custody.custodyevent"
    assert sig.meaning == "approved" and sig.signer_roles == "Client services"
    facts = signoffs.signed(sig)["record"]
    assert facts["accession"] == marked.accession.number and facts["specimen"] == specimen.code
    assert facts["handed_by"] == data["handed_by"] and facts["seal"] == data["seal"]
    assert facts["entry"] == facts["transfer"] == 1
    audit = AuditEvent.objects.get(action="custody.recorded")
    assert audit.actor == cs and audit.request_ref == sig.request_ref == response["X-Request-ID"]
    assert audit.after["signature"] == sig.pk
    history = json.dumps([audit.before, audit.after, audit.reason])
    for private in ("EX-16", "Sky Example", "Lee Example", "not-the-password", PASSWORD):
        assert private not in history and private not in caplog.text
    assert PASSWORD not in sig.content
    assert "confirm_password" in client.get(path).context["form"].fields


def test_chain_keeps_original_corrections_and_links(client, marked, specimen, cs, tech):
    client.force_login(tech)
    path = url("record", marked, specimen)
    first = signed(client, path)
    assert client.get(path).context["form"]["handed_by"].value() == "Lee Example"
    second = signed(
        client, path, handed_by="Lee Example", handed_to="Jo Example", occurred_at=moment(hour=12)
    )
    assert (
        signoffs.signed(second.signature)["record"]["previous_checksum"] == first.signature.checksum
    )
    correction = url("correct", marked, specimen, first)
    assert client.get(correction).status_code == 403
    assert client.post(correction, {}).status_code == 403
    client.force_login(cs)
    changes = {"seal": "EX-17", "reason": "Transcribed reference incorrectly"}
    for invalid in (
        {"reason": "   "},
        {"seal": first.seal},
        {"handed_to": "Different Example"},
        {"occurred_at": moment(hour=13)},
        {"confirm_password": ""},
    ):
        refused = client.post(correction, transfer(client, correction, **(changes | invalid)))
        assert refused.status_code == 200 and refused.context["form"].errors
    corrected = signed(client, correction, **changes)
    assert corrected.corrects_id == first.pk and corrected.transfer == 1 and corrected.number == 3
    assert corrected.signature.signed_by_id == cs.pk
    assert signoffs.signed(corrected.signature)["record"]["reason"] == changes["reason"]
    first.refresh_from_db()
    assert first.seal == "EX-16" and first.recorded_by == tech and signoffs.intact(first.signature)
    current = read_chains(marked.accession)[specimen.pk]
    assert current.holder == "Jo Example" and list(current.transfers.values()) == [
        corrected,
        second,
    ]
    assert changes["reason"] not in str(AuditEvent.objects.get(action="custody.corrected").after)
    page = client.get(url("detail", marked))
    html = page.content.decode()
    for text in (
        "EX-16",
        "EX-17",
        "Corrects entry 1",
        changes["reason"],
        "Technologist",
        "Client services",
    ):
        assert text in html
    assert "already been corrected" in client.get(correction).content.decode()
    assert url("correct", marked, specimen, corrected) in html
    assert AccessRecord.objects.filter(
        account=cs,
        kind=AccessKind.HISTORY,
        object_id=str(marked.pk),
        object_type="custody.legalcase",
    ).exists()


@pytest.mark.parametrize("role", ["billing", "pathologist", "none", "own_portal", "other_portal"])
def test_private_routes_refuse_other_roles_and_clients(
    client, marked, specimen, cs, make_user, role, clinic, other
):
    client.force_login(cs)
    event = signed(client, url("record", marked, specimen))
    if role.endswith("portal"):
        user = make_user(role, client=clinic if role == "own_portal" else other)
    elif role == "none":
        user = make_user(role, is_superuser=True, is_staff=True)
    else:
        user = make_user(role, role)
    client.force_login(user)
    for path in (
        url("detail", marked),
        url("pdf", marked),
        url("mark", marked),
        url("record", marked, specimen),
        url("correct", marked, specimen, event),
        url("handover", marked, specimen, event),
    ):
        assert client.get(path).status_code == 403
        assert client.post(path, {}).status_code in (403, 405)
    if role in ("billing", "pathologist"):
        page = client.get(reverse("accessions:detail", args=[marked.pk]))
        assert "custody-heading" not in page.content.decode()
    assert not AccessRecord.objects.filter(
        account=user, object_type__startswith="custody."
    ).exists()
    assert CustodyEvent.objects.count() == 1


def test_receiver_gate_checks_current_role_and_unmarked_records(
    client, accession, tech, specimen, cs
):
    client.force_login(tech)
    mark = url("mark", accession)
    assert client.get(mark).status_code == client.post(mark, {}).status_code == 403
    for path in (
        url("detail", accession),
        url("record", accession, specimen),
        url("pdf", accession),
    ):
        assert client.get(path).status_code == 404
    token = services.claim(cs, accession)
    cs.groups.clear()
    with pytest.raises(PermissionDenied):
        services.mark_case(actor=cs, accession_id=accession.pk, shown=token)
    assert not LegalCase.objects.exists()


def test_stale_and_cross_specimen_forms_preserve_input_without_password(
    client, cs, marked, specimen, add, receive, rex
):
    client.force_login(cs)
    path = url("record", marked, specimen)
    second_specimen = add()
    other = receive(animals=[rex])
    other_case = services.mark_case(
        actor=cs, accession_id=other.pk, shown=services.claim(cs, other)
    )
    data = transfer(client, path)
    other_path = url("record", marked, second_specimen)
    assert STALE in client.post(other_path, data).content.decode()
    for request in (client.get, client.post):
        assert request(url("record", other_case, specimen)).status_code == 404
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason="New count",
        containers=2,
    )
    assert STALE in client.post(path, data).content.decode()
    event = signed(client, path)
    assert client.get(url("correct", marked, second_specimen, event)).status_code == 404
    old = transfer(client, path, handed_by=event.handed_to, handed_to="Last Example")
    signed(client, path, handed_by=event.handed_to, handed_to="Next Example")
    refused = client.post(path, old)
    html = refused.content.decode()
    assert STALE in html and "Last Example" in html and PASSWORD not in html
    assert "Sign transfer</button>" not in html
    independent = signed(client, other_path)
    assert independent.number == independent.transfer == 1


def test_cancelled_case_is_read_only_and_unmarked_cancellation_cannot_start_one(
    client, marked, specimen, cs, receive, rex
):
    client.force_login(cs)
    path = url("record", marked, specimen)
    event = signed(client, path)
    correction = url("correct", marked, specimen, event)
    pending = transfer(client, correction, seal="Changed", reason="Example")
    unmarked = receive(animals=[rex])
    token = services.claim(cs, unmarked)
    for accession in (marked.accession, unmarked):
        cancel_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Duplicate",
        )
    assert services.CANCELLED in client.post(correction, pending).content.decode()
    assert services.CANCELLED in client.post(path, transfer(client, path)).content.decode()
    assert (
        services.CANCELLED in client.get(url("handover", marked, specimen, event)).content.decode()
    )
    assert client.get(url("pdf", marked)).status_code == 200
    detail = client.get(url("detail", marked)).content.decode()
    assert "read-only after cancellation" in detail and event.seal in detail
    with pytest.raises(ValidationError, match="cancelled"):
        services.mark_case(actor=cs, accession_id=unmarked.pk, shown=token)
    assert LegalCase.objects.count() == CustodyEvent.objects.count() == SignOff.objects.count() == 1


def test_validation_of_parties_times_seal_and_no_password_account(
    client, marked, specimen, cs, tech
):
    client.force_login(cs)
    path = url("record", marked, specimen)
    first = signed(client, path)
    for changed in (
        {"handed_by": "Other Example"},
        {"handed_to": first.handed_to},
        {"handed_to": " "},
        {"seal": " "},
        {"seal": "x" * 121},
        {"occurred_at": moment(hour=8)},
        {"occurred_at": moment(days=-1)},
        {"occurred_at": "2020-01-01"},
    ):
        data = transfer(
            client, path, **({"handed_by": first.handed_to, "handed_to": "New"} | changed)
        )
        result = client.post(path, data)
        assert result.status_code == 200 and result.context["form"].errors
    tech.set_unusable_password()
    tech.save(update_fields=["password"])
    client.force_login(tech)
    assert services.NO_PASSWORD in client.post(path, transfer(client, path)).content.decode()
    assert CustodyEvent.objects.count() == SignOff.objects.count() == 1


def test_designation_logged_only_when_actually_shown(client, accession, cs, tech, make_user):
    client.force_login(cs)
    record = reverse("accessions:detail", args=[accession.pk])
    reads = AccessRecord.objects.filter(object_type="custody.legalcase", kind=AccessKind.RECORD)
    assert client.get(record).status_code == 200
    assert client.get(url("mark", accession)).status_code == 200
    assert not reads.exists()
    case = services.mark_case(
        actor=cs, accession_id=accession.pk, shown=services.claim(cs, accession)
    )
    assert client.head(record).status_code == 200
    assert not reads.exists()
    for actor in (cs, tech):
        client.force_login(actor)
        page = client.get(record)
        assert url("detail", case) in page.content.decode()
        note = reads.get(account=actor)
        assert note.object_id == str(case.pk) and note.request_ref == page["X-Request-ID"]
    client.force_login(make_user("billing_only", "billing"))
    assert "custody-heading" not in client.get(record).content.decode()
    assert reads.count() == 2


def test_cancel_after_password_check_is_rechecked_under_lock(
    client, marked, specimen, cs, monkeypatch
):
    client.force_login(cs)
    path = url("record", marked, specimen)
    confirm = services._confirm_password

    def cancel_first(request, password):
        checked = confirm(request, password)
        cancel_accession(
            actor=cs,
            accession_id=marked.pk,
            expected_revision=marked.accession.revision,
            reason="Duplicate submission",
        )
        return checked

    monkeypatch.setattr(services, "_confirm_password", cancel_first)
    result = client.post(path, transfer(client, path))
    assert services.CANCELLED in result.content.decode()
    assert not CustodyEvent.objects.exists() and not SignOff.objects.exists()


def test_password_replaced_after_confirmation_cannot_sign(
    client, marked, specimen, cs, monkeypatch
):
    client.force_login(cs)
    path = url("record", marked, specimen)
    confirm = services._confirm_password

    def change_password(request, password):
        checked = confirm(request, password)
        cs.set_password(PASSWORD + "-changed")
        cs.save(update_fields=["password"])
        return checked

    monkeypatch.setattr(services, "_confirm_password", change_password)
    result = client.post(path, transfer(client, path))
    assert result.status_code == 200
    assert "Your password changed" in result.content.decode()
    assert not CustodyEvent.objects.exists() and not SignOff.objects.exists()
    assert not AuditEvent.objects.filter(action="custody.recorded").exists()


def test_role_removed_after_password_check_blocks_signature(
    client, marked, specimen, cs, monkeypatch
):
    client.force_login(cs)
    path = url("record", marked, specimen)
    confirm = services._confirm_password

    def withdraw_role(request, password):
        checked = confirm(request, password)
        cs.groups.clear()
        return checked

    monkeypatch.setattr(services, "_confirm_password", withdraw_role)
    assert client.post(path, transfer(client, path)).status_code == 403
    assert not CustodyEvent.objects.exists() and not SignOff.objects.exists()


def test_custody_does_not_disclose_to_authorized_portal_or_change_released_content(
    client, monkeypatch
):
    from django.core.management import call_command

    from accessions.models import Accession
    from accounts.models import User

    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-test-password-825")
    call_command("seed_demo", verbosity=0)
    accession = Accession.objects.get(client_reference="CAH-8904")
    versions = list(accession.report_versions.values_list("pk", "content", "pdf"))
    assert len(versions) >= 2
    client.force_login(User.objects.get(username="demo_supervisor"))
    mark = url("mark", accession)
    assert client.post(mark, {"shown": shown(client, mark), "confirm": "on"}).status_code == 302
    signed(
        client,
        url("record", accession, accession.specimens.first()),
        confirm_password="Synthetic-test-password-825",
    )
    assert versions == list(accession.report_versions.values_list("pk", "content", "pdf"))
    client.force_login(User.objects.get(username="demo_client"))
    response = client.get(reverse("portal_reports:accession", args=[accession.pk]))
    assert response.status_code == 200
    for private in ("custody-heading", "Sky Example", "EX-16", "Legal case"):
        assert private not in response.content.decode()
    for pk, _, pdf in versions:
        assert client.get(reverse("portal_reports:pdf", args=[pk])).content == bytes(pdf)
    assert client.get(url("pdf", accession)).status_code == 403
    assert client.get(url("detail", accession)).status_code == 403


def misspelled(client, marked, specimen):
    """Two transfers that both name "Lee Exmple": the recipient of the first, who hands over the
    second (the form fills in the last recipient)."""
    path = url("record", marked, specimen)
    first = signed(client, path, handed_to="Lee Exmple")
    assert client.get(path).context["form"]["handed_by"].value() == "Lee Exmple"
    second = signed(
        client, path, handed_by="Lee Exmple", handed_to="Jo Example", occurred_at=moment(hour=12)
    )
    return first, second


def test_handover_correction_renames_the_party_between_two_transfers(
    client, marked, specimen, cs, tech
):
    client.force_login(tech)
    first, second = misspelled(client, marked, specimen)
    path = url("handover", marked, specimen, first)
    assert client.get(path).status_code == 403
    assert client.post(path, {}).status_code == 403
    assert path not in client.get(url("detail", marked)).content.decode()
    client.force_login(cs)
    # Either correction alone still breaks the chain and is refused.
    for entry, change in (
        (first, {"handed_to": "Lee Example"}),
        (
            second,
            {"handed_by": "Lee Example", "handed_to": "Jo Example", "occurred_at": moment(hour=12)},
        ),
    ):
        correction = url("correct", marked, specimen, entry)
        data = transfer(client, correction, reason="Misspelled the recipient", **change)
        refused = client.post(correction, data)
        assert refused.status_code == 200 and refused.context["form"].errors
    page = client.get(path)
    assert page.context["form"]["name"].value() == "Lee Exmple"
    assert "confirm_password" in page.context["form"].fields
    for invalid in (
        {"reason": "   "},
        {"name": "Lee Exmple"},
        {"name": first.handed_by},
        {"name": second.handed_to},
        {"confirm_password": ""},
        {"confirm_password": "not-the-password"},
    ):
        refused = client.post(path, handover(client, path, **invalid))
        assert refused.status_code == 200 and refused.context["form"].errors
        assert "not-the-password" not in refused.content.decode()
    assert CustodyEvent.objects.count() == SignOff.objects.count() == 2
    assert client.post(path, handover(client, path)).status_code == 302
    # The database's check at commit accepts the pair.
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS custody_handover IMMEDIATE")
    third, fourth = CustodyEvent.objects.select_related("signature").order_by("number")[2:]
    assert (third.number, third.transfer, third.corrects_id) == (3, 1, first.pk)
    assert (fourth.number, fourth.transfer, fourth.corrects_id) == (4, 2, second.pk)
    assert third.handed_to == fourth.handed_by == "Lee Example"
    assert (third.handed_by, fourth.handed_to) == (first.handed_by, second.handed_to)
    for new, old in ((third, first), (fourth, second)):
        assert (new.occurred_at, new.seal) == (old.occurred_at, old.seal)
        assert new.reason == "Misspelled the recipient"
        assert new.recorded_by == cs and new.signature.signed_by_id == cs.pk
        assert signoffs.intact(new.signature)
        assert signoffs.signed(new.signature)["record"]["reason"] == new.reason
    previous = [
        signoffs.signed(e.signature)["record"]["previous_checksum"] for e in (third, fourth)
    ]
    assert previous == [second.signature.checksum, third.signature.checksum]
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.handed_to == second.handed_by == "Lee Exmple"
    chain = read_chains(marked.accession)[specimen.pk]
    assert list(chain.transfers.values()) == [third, fourth] and chain.holder == "Jo Example"
    assert chain.corrected == {first.pk: 3, second.pk: 4}
    # Audit ids are random UUIDs, so order the pair by entry number.
    audits = AuditEvent.objects.filter(action="custody.handover_corrected")
    pairs = [(a.actor, a.after["entry"], a.after["paired_with"]) for a in audits]
    assert sorted(pairs, key=lambda pair: pair[1]) == [
        (cs, 3, 4),
        (cs, 4, 3),
    ]
    assert "Lee Example" not in json.dumps([a.after for a in audits])
    detail = client.get(url("detail", marked)).content.decode()
    for text in (
        "Lee Exmple",
        "Lee Example",
        "Handover corrected with entry 4",
        "Handover corrected with entry 3",
        "Misspelled the recipient",
        url("handover", marked, specimen, third),
    ):
        assert text in detail
    last = url("handover", marked, specimen, fourth)
    assert last not in detail
    assert services.LAST_TRANSFER in client.get(last).content.decode()
    assert "already been corrected" in client.get(path).content.decode()
    pdf = " ".join("\n".join(pdf_text(client.get(url("pdf", marked)).content)).split())
    for text in ("Lee Exmple", "Lee Example", "Handover corrected with entry 4"):
        assert text in pdf


def test_handover_form_is_stale_after_another_signature_or_with_another_forms_token(
    client, marked, specimen, cs
):
    client.force_login(cs)
    first, _ = misspelled(client, marked, specimen)
    path = url("handover", marked, specimen, first)
    swapped = handover(client, path, shown=shown(client, url("correct", marked, specimen, first)))
    assert STALE in client.post(path, swapped).content.decode()
    pending = handover(client, path)
    signed(
        client,
        url("record", marked, specimen),
        handed_by="Jo Example",
        handed_to="Sam Example",
        occurred_at=moment(hour=14),
    )
    refused = client.post(path, pending)
    html = refused.content.decode()
    assert STALE in html and "Misspelled the recipient" in html and PASSWORD not in html
    assert "Sign both corrections</button>" not in html
    assert CustodyEvent.objects.count() == SignOff.objects.count() == 3
    assert not AuditEvent.objects.filter(action="custody.handover_corrected").exists()


def test_handover_rechecks_the_specimen_under_lock(client, marked, specimen, cs, monkeypatch):
    client.force_login(cs)
    first, _ = misspelled(client, marked, specimen)
    path = url("handover", marked, specimen, first)
    confirm = services._confirm_password

    def change_specimen(request, password):
        checked = confirm(request, password)
        specimen.refresh_from_db()
        correct_specimen(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            reason="New count",
            containers=2,
        )
        return checked

    data = handover(client, path)
    monkeypatch.setattr(services, "_confirm_password", change_specimen)
    result = client.post(path, data)
    assert result.status_code == 200 and STALE in result.content.decode()
    assert CustodyEvent.objects.count() == SignOff.objects.count() == 2
    assert not AuditEvent.objects.filter(action="custody.handover_corrected").exists()
