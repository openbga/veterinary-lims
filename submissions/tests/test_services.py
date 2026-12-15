from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import uuid4

import pypdfium2 as pdfium
import pytest
import zxingcpp
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor

from accessions.models import Accession, AccessionCounter, Subject
from accessions.order_models import OrderedTest
from accessions.specimen_models import Specimen
from accessions.tests.test_verify_premises_site_rules import overlap
from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter, Species
from catalog.lab_tests import update_test
from catalog.panels import create_panel
from clients.models import ClientSite, PortalAccess
from core.models import AuditEvent
from submissions import services
from submissions.choices import Choices, label
from submissions.models import Receipt, RequestCounter, Submission

pytestmark = pytest.mark.django_db


def _empty():
    for model in (
        Accession,
        Animal,
        AnimalIdentifier,
        Specimen,
        Subject,
        OrderedTest,
        Receipt,
        AccessionCounter,
        AnimalNumberCounter,
    ):
        assert not model.objects.exists(), model


def test_submission_only_with_original_requisition_and_unique_retry(submit, draft, sender):
    token = uuid4()
    record = submit(token=token)
    assert submit(token=token) == record
    assert Submission.objects.count() == RequestCounter.objects.get().last == 1
    assert record.number == "RQ-000001"
    assert record.sender == "Morgan Example"
    with pytest.raises(ValidationError, match="already submitted"):
        submit(token=token, data=replace(draft, reference="Different"))
    _empty()
    event = AuditEvent.objects.get(action="submission.submitted")
    assert event.actor == sender
    assert event.after == {
        "number": record.number,
        "client": sender.client_id,
        "site": record.site_id,
    }
    with pdfium.PdfDocument(record.requisition) as document:
        page = document[0]
        image = page.render(scale=3).to_pil()
        assert [code.text for code in zxingcpp.read_barcodes(image)] == [record.number]
        text = page.get_textpage().get_text_bounded()
        for value in ("Morgan Example", "Hazel", "ABC-22", "CHEM", "Main clinic", record.number):
            assert value in text


def test_conversion_mixed_subjects_map_by_identity_and_record_reason(
    submit, receive, actual, clinic, sender, dog, cs
):
    known = Animal.objects.create(client=clinic, number="AN-000703", species=dog, name="Cedar")
    record = submit()
    options = Choices(cs, record)
    first = actual.animals[0]
    token = next(iter(options.matches(first.species, "Cedar")))
    extra = replace(
        first,
        key="a2",
        name="Cedar",
        scheme="",
        identifier="",
        match=token,
        specimens=(replace(first.specimens[0], key="s2", containers=2),),
    )
    last = replace(
        first,
        key="a3",
        name="Aster",
        identifier="ABC-23",
        specimens=(replace(first.specimens[0], key="s3", containers=3),),
    )
    data = replace(actual, animals=(first, extra, last))
    with pytest.raises(ValidationError, match="reason"):
        receive(record, data)
    assert not Accession.objects.exists()
    receipt = receive(record, data, reason="Two more animals arrived.")
    assert receipt.received_by == cs
    assert receipt.accession.submitter_id == sender.client_id
    assert receipt.accession.submitter_site_id == record.site_id
    assert list(
        receipt.accession.subjects.order_by("sequence").values_list("animal__name", flat=True)
    ) == ["Cedar", "Hazel", "Aster"]
    assert list(
        Specimen.objects.order_by("sequence").values_list(
            "subject__animal__name", "containers", "decision"
        )
    ) == [("Hazel", 1, "pending"), ("Cedar", 2, "pending"), ("Aster", 3, "pending")]
    assert receipt.actual["animals"][1]["number"] == known.number
    assert receipt.differences
    assert not OrderedTest.objects.exists()
    with pytest.raises(ValidationError, match="already been received"):
        receive(record)
    assert AuditEvent.objects.get(action="submission.received").reason == receipt.reason


def test_receipt_atomic_even_if_last_event_fails(submit, receive, monkeypatch):
    record = submit()
    before = AuditEvent.objects.count()

    def fail(**kwargs):
        raise RuntimeError("rollback")

    monkeypatch.setattr(services, "record_event", fail)
    with pytest.raises(RuntimeError, match="rollback"):
        receive(record)
    _empty()
    assert AuditEvent.objects.count() == before


def test_panel_species_and_revision_under_lock(
    sender, draft, submit, receive, actual, sup, chem, dog
):
    line = draft.animals[0]
    item = line.specimens[0]
    cat = Species.objects.create(code="CAT", common_name="Cat", group="feline")
    create_panel(actor=sup, code="PK", name="Package", tests=[chem], species=[dog])
    options = Choices(sender)
    other_species = next(k for k, v in options.species.items() if v["id"] == cat.pk)
    assert not options.offer(other_species, item.specimen_type)
    with pytest.raises(ValidationError):
        submit(replace(draft, animals=(replace(line, species=other_species),)))
    panel = next(
        k for k in options.offer(line.species, item.specimen_type) if k.startswith("panel-")
    )

    def asked(selections):
        return replace(
            draft, animals=(replace(line, specimens=(replace(item, requested=selections),)),)
        )

    with pytest.raises(ValidationError, match="only once"):
        submit(asked((*item.requested, panel)))
    copy = submit(asked((panel,)))
    assert (
        copy.declaration["animals"][0]["specimens"][0]["requested"][0]["members"][0]["code"]
        == "CHEM"
    )
    update_test(
        actor=sup, test_id=chem.pk, expected_revision=chem.revision, name="Changed", reason="Rename"
    )
    with pytest.raises(ValidationError, match="choice changed"):
        submit(asked((panel,)))
    with pytest.raises(ValidationError, match="choice changed"):
        receive(copy, actual, reason="Different")
    assert Submission.objects.get().requisition == copy.requisition
    _empty()


@pytest.mark.parametrize("role", ["pathologist", "technologist", "billing"])
def test_only_receivers_can_convert(submit, receive, make_user, role, cs, sender):
    record = submit()
    with pytest.raises(PermissionDenied):
        receive(record, actor=make_user(role, role))
    with pytest.raises(PermissionDenied):
        receive(record, actor=sender)
    with pytest.raises(PermissionDenied):
        submit(actor=cs)
    cs.groups.clear()
    with pytest.raises(PermissionDenied):
        receive(record)
    _empty()


def test_sql_records_are_permanent(submit, receive):
    record = submit()
    receive(record)
    for table in ("submissions_submission", "submissions_receipt"):
        for query in (f"UPDATE {table} SET id=id", f"DELETE FROM {table}"):
            with (
                pytest.raises(IntegrityError, match="permanent"),
                transaction.atomic(),
                connection.cursor() as cursor,
            ):
                cursor.execute(query)
    with pytest.raises(IntegrityError), transaction.atomic():
        RequestCounter.objects.update(last=0)


@pytest.mark.django_db(transaction=True)
def test_sql_guard_before_uninstall(submit):
    record = submit()
    with pytest.raises(IntegrityError, match="Reversal refused"):
        MigrationExecutor(connection).migrate([("submissions", None)])
    assert Submission.objects.get() == record


def _race(function):
    gate = Barrier(2)

    def run():
        try:
            gate.wait(timeout=20)
            return function()
        except ValidationError as error:
            return error.messages
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run) for _ in range(2)]
        return [future.result(timeout=30) for future in futures]


@pytest.mark.django_db(transaction=True)
def test_concurrent_submission_and_receipt(submit, receive):
    token = uuid4()
    left, right = _race(lambda: submit(token=token))
    assert left == right == Submission.objects.get()
    results = _race(lambda: receive(left))
    assert Receipt.objects.get() in results
    assert [services.ALREADY_RECEIVED] in results
    assert Accession.objects.count() == Animal.objects.count() == Specimen.objects.count() == 1
    assert AuditEvent.objects.filter(action__startswith="submission.").count() == 2


def test_same_named_blank_code_sites_still_require_a_reason(
    submit,
    draft,
    actual,
    clinic,
    sender,
    receive,
):
    first, second = [ClientSite.objects.create(client=clinic, name="Location") for _ in range(2)]
    PortalAccess.objects.get(user=sender).sites.add(first, second)
    options = Choices(sender)
    keys = {value["id"]: key for key, value in options.sites.items()}
    assert label(options.sites[keys[first.pk]]) != label(options.sites[keys[second.pk]])
    record = submit(replace(draft, site=keys[first.pk]))
    changed = replace(actual, site=keys[second.pk])
    with pytest.raises(ValidationError, match="reason"):
        receive(record, changed)
    _empty()
    receipt = receive(record, changed, reason="Confirmed second location.")
    assert receipt.differences == [
        ["Site", f"Location (site #{first.pk})", f"Location (site #{second.pk})"]
    ]
    assert receipt.accession.submitter_site == second
    assert receipt.submission.site == first


def test_requisition_continuation_pages_show_both_keys(submit, draft):
    animal = draft.animals[0]
    specimens = tuple(replace(animal.specimens[0], key=f"s{i}") for i in range(1, 23))
    record = submit(replace(draft, animals=(replace(animal, specimens=specimens),)))
    with pdfium.PdfDocument(record.requisition) as document:
        assert len(document) >= 2
        for page in document:
            text = page.get_textpage().get_text_bounded()
            assert record.number in text
            assert "Animal 1" in text and "Specimen" in text
            assert [
                code.text for code in zxingcpp.read_barcodes(page.render(scale=2).to_pil())
            ] == [record.number]


@pytest.mark.django_db(transaction=True)
def test_removed_site_access_and_role_win_against_a_queued_writer(
    submit, draft, receive, sender, site, cs, clinic
):
    grant = PortalAccess.objects.get(user=sender)
    branch = ClientSite.objects.create(client=clinic, name="Branch clinic")
    grant.sites.add(branch)
    choice = next(k for k, v in Choices(sender).sites.items() if v["id"] == branch.pk)

    def submit_after_removal():
        with pytest.raises(ValidationError, match="choice changed"):
            submit()

    blocked, _ = overlap(lambda: grant.sites.remove(site), submit_after_removal)
    assert blocked and not Submission.objects.exists()

    # Removing the last listed site leaves no access in force: the queued request is refused.
    def submit_after_access_ends():
        with pytest.raises(PermissionDenied, match="not given this account access"):
            submit(replace(draft, site=choice))

    blocked, _ = overlap(lambda: grant.sites.remove(branch), submit_after_access_ends)
    assert blocked and not Submission.objects.exists()
    grant.whole_organization = True
    grant.save()
    record = submit(replace(draft, site=""))

    def receive_after_removal():
        with pytest.raises(PermissionDenied):
            receive(record)

    blocked, _ = overlap(cs.groups.clear, receive_after_removal)
    assert blocked
    _empty()


def test_identity_matches_are_current_distinct_and_in_the_submitting_organization(
    submit, receive, sender, actual, clinic, other, dog, cs
):
    record = submit()
    line = actual.animals[0]
    known = Animal.objects.create(client=clinic, number="AN-001224", species=dog, name="Hazel")
    Animal.objects.create(client=other, number="AN-001225", species=dog, name="Hazel")

    with pytest.raises(PermissionDenied):
        Choices(sender).matches(line.species, "Hazel")
    options = Choices(cs, record)
    matches = options.matches(line.species, "Hazel")
    assert [animal["id"] for animal in matches.values()] == [known.pk]
    matched = replace(line, match=next(iter(matches)))
    duplicate = replace(matched, key="a2", specimens=(replace(line.specimens[0], key="s2"),))
    with pytest.raises(ValidationError, match="already chosen"):
        receive(record, replace(actual, animals=(matched, duplicate)))
    with pytest.raises(ValidationError, match="reason"):
        receive(record, replace(actual, animals=(matched,)))
    known.name = "Later"
    known.save()
    with pytest.raises(ValidationError, match="choice changed"):
        receive(record, replace(actual, animals=(matched,)), reason="Different identifier.")
    assert not Receipt.objects.exists()
    assert not Accession.objects.exists()
