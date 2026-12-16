"""The same recorded group through labels, orders, release and scoped client reads."""

import json

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from accessions.derived import add_derived_specimen
from accessions.group_subjects import counts_of, group_token
from accessions.services import ACCESSION_CHANGED, GROUP_COUNTS_RELEASED, correct_accession
from accessions.specimen_selectors import accession_specimens
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import place
from accessions.tests.test_add_ons import request_for
from accessions.tests.test_views import correct_data
from animals.groups import create_group
from animals.models import AnimalGroup
from clients.models import ClientSite, PortalAccess
from core.models import AccessRecord, AuditEvent
from labels.content import content
from labels.services import label_settings, print_claim, print_labels
from reports.content import content_sha256, read_accession
from reports.display import shown
from reports.models import Kind, ReportVersion
from reports.services import CHANGED
from reports.tests.conftest import claim_now, finish, pdf_text, release
from reports.tests.test_portal import portal_account
from results.tests.conftest import FULL_PANEL, complete, enter, review
from results.tests.test_intervals import interval, judged  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def group_receipt(cs, site, farm, dog, receive):
    """The owner and collection site differ from the submitter and its portal site."""
    yard = ClientSite.objects.create(client=farm, name="Elm site", kind="premises", code="ELM")
    group = create_group(
        actor=cs,
        client_id=farm.pk,
        premises_id=yard.pk,
        species_id=dog.pk,
        name="Meadow pen",
        kind="pen",
        production_class="Working",
    )

    def make(*animals):
        return receive(
            owner=farm,
            submitter_site=site,
            collection_premises=yard,
            premises_shown=(yard.name, "", ""),
            group=group,
            group_shown=group_token(group),
            group_counts={
                "group_total": 9999999999999999999,
                "group_affected": None,
                "group_dead": 0,
            },
            animals=animals,
        )

    return make


@pytest.fixture
def record(group_receipt):
    return group_receipt()


@pytest.fixture
def parent(record, add):
    return add(accession_id=record.pk, subject=record.subjects.get().pk, decision="accepted")


@pytest.fixture
def ready(parent, tech, panel, value, releaser):
    order = place(tech, parent, panel)[0]
    return finish(order, tech, releaser, dict(FULL_PANEL, HW=value("NEG").pk))


def test_derived_specimen_identity_print_claim_and_audit(record, parent, tech, serum, cs, client):
    subject = record.subjects.get()
    child = add_derived_specimen(
        actor=tech,
        parent_id=parent.pk,
        expected_revision=parent.revision,
        kind="aliquot",
        specimen_type=serum.pk,
        type_shown=serum.name,
        made_on=record.collected_on,
    )
    assert child.subject_id == subject.pk == parent.subject_id
    for specimen, action in [(parent, "specimen.added"), (child, "specimen.derived")]:
        event = AuditEvent.objects.get(action=action, object_id=str(specimen.pk))
        assert event.after["group"] == subject.number and "animal" not in event.after
        assert content(specimen).animal == f"Meadow pen · {subject.number}"
    preview = print_claim(record, list(accession_specimens(record)), label_settings())
    AnimalGroup.objects.filter(pk=subject.group_id).update(name="Different name")
    receipt, pdf = print_labels(
        actor=cs, accession_id=record.pk, specimens=[parent.pk, child.pk], copies=1, shown=preview
    )
    assert receipt.specimen_count == 2
    text = " ".join(pdf_text(pdf))
    assert subject.number in text and subject.name in text and "Different name" not in text
    client.force_login(cs)
    for name, pk in (
        ("accessions:specimen-add", record.pk),
        ("accessions:specimen-detail", parent.pk),
        ("accessions:specimen-detail", child.pk),
        ("accessions:derived-add", parent.pk),
        ("accessions:order-add", parent.pk),
        ("labels:accession", record.pk),
    ):
        response = client.get(reverse(name, args=[pk]))
        assert response.status_code == 200 and subject.number in response.content.decode(), name
    for term in (subject.number, subject.name):
        rows = client.get(reverse("accessions:specimen-list"), {"q": term, "sort": "animal"})
        assert [row.pk for row in rows.context["page_obj"]] == [parent.pk]


def test_group_has_no_individual_age_sex_or_breed_in_judgement_or_review(
    parent,
    record,
    panel,
    tech,
    interval,  # noqa: F811
    value,
    releaser,
    client,
    clinpath,
):
    subject = record.subjects.get()
    any_dog = interval("ALB", low="25.0", high="40.0")
    interval("ALB", low="30.0", high="35.0", sex="male")
    interval("GLU", low="3.00", high="9.00", sex="female")
    order = place(tech, parent, panel)[0]
    client.force_login(tech)
    for name, pk in [
        ("accessions:order-detail", order.pk),
        ("results:order", order.pk),
        ("results:enter", order.pk),
        ("results:worklist", clinpath.pk),
        ("accessions:worklist", clinpath.pk),
    ]:
        response = client.get(reverse(name, args=[pk]), {"q": subject.name})
        assert response.status_code == 200 and subject.number in response.content.decode(), name
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk))
    assert judged(order, "ALB").interval_id == any_dog.pk
    assert judged(order, "GLU").interval_id is None
    note = "No reference interval matches this group."
    for name in ("results:order", "results:enter", "accessions:order-detail", "results:complete"):
        page = client.get(reverse(name, args=[order.pk]))
        assert note in page.content.decode(), name
        assert b"Each number shows the age" not in page.content, name
    complete(tech, order)
    client.force_login(releaser)
    queue = client.get(reverse("results:review-queue"), {"q": subject.number})
    assert subject.name in queue.content.decode()
    page = client.get(reverse("results:review", args=[order.pk]))
    text = page.content.decode()
    assert "Group and specimen" in text and subject.number in text
    assert "Number affected" in text and "Unknown" in text
    assert note in text
    review(releaser, order)
    version = release(releaser, record).version
    assert note in version.content
    assert note in " ".join(" ".join(pdf_text(version.pdf)).split())


def test_receipt_copy_is_stable_and_only_public_group_identifiers_reach_the_report(
    record, ready, releaser, client
):
    subject = record.subjects.get()
    initial = read_accession(record.pk).content
    AnimalGroup.objects.filter(pk=subject.group_id).update(
        name="Newly named pen", kind="other", is_active=False
    )
    ClientSite.objects.filter(pk=record.collection_premises_id).update(name="New place")
    assert read_accession(record.pk).content == initial
    assert initial["format"] == 2 and initial["animals"] == []
    assert initial["premises"]["site_name"] == "Elm site"
    assert initial["groups"] == [
        {
            "place": 1,
            "number": subject.number,
            "name": "Meadow pen",
            "kind": "Pen",
            "species": "Dog",
            "production_class": "Working",
            "total": "9999999999999999999",
            "affected": None,
            "dead": "0",
        }
    ]
    (specimen,) = initial["specimens"]
    assert specimen["group"] == 1 and "animal" not in specimen
    assert specimen["tests"][0]["lines"]
    client.force_login(releaser)
    preview = client.get(reverse("reports:release", args=[record.pk]))
    assert preview.status_code == 200 and b"Group at collection" in preview.content
    version = release(releaser, record).version
    assert version.kind == Kind.FINAL and json.loads(version.content) == initial
    assert version.content_sha256 == content_sha256(initial)
    page = client.get(reverse("reports:version", args=[version.pk]))
    text = " ".join(pdf_text(version.pdf))
    for source in (text, page.content.decode()):
        for value in (
            "Group at collection",
            "Pen",
            "Meadow pen",
            subject.number,
            "Elm site",
            "9999999999999999999",
            "Unknown",
        ):
            assert value in source, value
        assert "Newly named pen" not in source and "New place" not in source
    assert "Number dead 0" in " ".join(text.split())


def test_changing_between_animal_and_group_shows_both_numbers_in_history(
    group_receipt, rex, add, cs, client
):
    mixed = group_receipt(rex)
    animal, group = mixed.subjects.order_by("sequence")
    specimen = add(accession_id=mixed.pk, subject=animal.pk, decision="accepted")
    for subject in (group, animal):
        correct_specimen(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            subject=subject.pk,
            reason="Rechecked the recorded subject",
        )
        specimen.refresh_from_db()
        assert specimen.subject_id == subject.pk
    client.force_login(cs)
    page = client.get(reverse("accessions:specimen-detail", args=[specimen.pk]))
    assert [row["changes"] for row in page.context["history"] if row["changes"]] == [
        [("Animal or group", animal.number, group.number)],
        [("Animal or group", group.number, animal.number)],
    ]


def test_mixed_receipt_binds_each_result_to_its_own_place(
    group_receipt, rex, add, tech, titre, releaser
):
    mixed = group_receipt(rex)
    animal, group = mixed.subjects.order_by("sequence")
    for subject in (animal, group):
        specimen = add(accession_id=mixed.pk, subject=subject.pk, decision="accepted")
        finish(place(tech, specimen, titre)[0], tech, releaser)
    version = release(releaser, mixed).version
    display = shown(json.loads(version.content))
    animal_row, group_row = display["specimens"]
    assert animal_row["animal"] == 1 and rex.name in animal_row["animal_name"]
    assert group_row["group"] == 2 and group.name in group_row["animal_name"]
    assert len(display["animals"]) == 1 and len(display["groups"]) == 1


def test_old_animal_reports_keep_their_exact_shape(accession, reviewed_order, releaser):
    version = release(releaser, accession).version
    body = json.loads(version.content)
    assert set(body) == {
        "format",
        "laboratory",
        "accession",
        "submitter",
        "owner",
        "premises",
        "animals",
        "specimens",
    }
    assert body["format"] == 1
    assert set(body["animals"][0]) == {"place", "number", "name", "species", "breed", "sex", "age"}
    assert body["specimens"][0]["animal"] == 1
    assert "group" not in body["specimens"][0]
    animal = accession.subjects.get().animal
    assert shown(body)["specimens"][0]["animal_name"] == f"{animal.number} {animal.name}"
    assert "Group at collection" not in " ".join(pdf_text(version.pdf))


def test_counts_in_a_release_claim_are_rechecked_after_correction(cs, record, ready, releaser):
    stale = claim_now(record)
    record.refresh_from_db()
    correct_accession(
        actor=cs,
        accession_id=record.pk,
        expected_revision=record.revision,
        group_counts={"group_total": 31, "group_affected": 0, "group_dead": None},
        reason="Updated client counts",
    )
    with pytest.raises(ValidationError) as error:
        release(releaser, record, shown=stale)
    assert (
        CHANGED in error.value.messages
        and not ReportVersion.objects.filter(accession=record).exists()
    )
    first = release(releaser, record).version
    saved = json.loads(first.content)["groups"][0]
    assert saved["affected"] == "0" and saved["dead"] is None and saved["total"] == "31"


def test_a_preliminary_release_allows_a_count_correction_with_its_reason(
    cs, record, ready, releaser, parent, tech, titre
):
    place(tech, parent, titre)
    version = release(releaser, record).version
    assert version.kind == Kind.PRELIMINARY
    record.refresh_from_db()
    counts = counts_of(record.subjects.get())
    stored_copy, stored_pdf = version.content, bytes(version.pdf)
    correct_accession(
        actor=cs,
        accession_id=record.pk,
        expected_revision=record.revision,
        group_counts={**counts, "group_total": 31},
        reason="Farm recounted the pen",
    )
    assert counts_of(record.subjects.get()) == {**counts, "group_total": 31}
    event = AuditEvent.objects.get(action="accession.corrected")
    assert (event.actor, event.reason) == (cs, "Farm recounted the pen")
    assert event.before["group"]["group_total"] == counts["group_total"]
    assert event.after["group"]["group_total"] == 31
    version.refresh_from_db()
    assert version.content == stored_copy and bytes(version.pdf) == stored_pdf


@pytest.mark.parametrize("pending", [False, True])
def test_a_final_release_refuses_group_count_changes_and_keeps_its_copy(
    pending, cs, record, ready, releaser, parent, tech, titre
):
    version = release(releaser, record).version
    assert version.kind == Kind.FINAL
    if pending:
        # An add-on after the final report makes the accession preliminary again.
        place(cs, parent, titre, requested_by="add_on", add_on=request_for(parent))
    record.refresh_from_db()
    assert record.status == ("preliminary" if pending else "final")
    revision, reference = record.revision, record.client_reference
    counts = counts_of(record.subjects.get())
    stored_copy = version.content
    stored_pdf = bytes(version.pdf)
    with pytest.raises(ValidationError, match=GROUP_COUNTS_RELEASED):
        correct_accession(
            actor=cs,
            accession_id=record.pk,
            expected_revision=revision,
            group_counts={**counts, "group_total": 31},
            client_reference="Changed reference",
            reason="Updated submission record",
        )
    record.refresh_from_db()
    assert (record.revision, record.client_reference) == (revision, reference)
    assert counts_of(record.subjects.get()) == counts
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()
    assert ReportVersion.objects.filter(accession=record).count() == 1
    version.refresh_from_db()
    assert version.content == stored_copy and bytes(version.pdf) == stored_pdf


def test_released_count_controls_show_saved_values_and_allow_other_corrections(
    client, cs, record, ready, releaser
):
    client.force_login(cs)
    url = reverse("accessions:correct", args=[record.pk])
    record.refresh_from_db()
    old_revision = record.revision
    saved_counts = {"group_total": "9999999999999999999", "group_affected": "", "group_dead": "0"}
    options = client.get(url)
    assert options.status_code == 200
    for name in saved_counts:
        assert " disabled" not in str(options.context["form"][name])

    release(releaser, record)
    record.refresh_from_db()
    page = client.get(url)
    assert page.status_code == 200
    assert GROUP_COUNTS_RELEASED in page.content.decode()
    assert "Leave unknown counts blank" not in page.content.decode()
    for name, value in saved_counts.items():
        field = page.context["form"][name]
        assert " disabled" in str(field)
        assert ("" if field.value() is None else str(field.value())) == value

    for revision in (old_revision, record.revision):
        refused = client.post(
            url,
            correct_data(
                record,
                **{**saved_counts, "group_affected": "0"},
                expected_revision=revision,
                client_reference="Keep this typing",
            ),
        )
        form = refused.context["form"]
        assert GROUP_COUNTS_RELEASED in form.non_field_errors()
        assert (ACCESSION_CHANGED in form.non_field_errors()) == (revision == old_revision)
        assert form["client_reference"].value() == "Keep this typing"
        assert form["group_affected"].value() is None
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()

    for reference, submitted_counts in (
        ("First correction", {}),
        ("Second correction", saved_counts),
    ):
        accepted = client.post(
            url, correct_data(record, client_reference=reference, **submitted_counts)
        )
        assert accepted.status_code == 302
        record.refresh_from_db()
        assert record.client_reference == reference
    assert record.subjects.get().group_affected is None
    assert AuditEvent.objects.filter(action="accession.corrected", actor=cs).count() == 2


def test_group_search_detail_and_download_follow_the_submitter_grant(
    make_user, client, record, ready, releaser, clinic, site, farm
):
    version = release(releaser, record).version
    submitter = portal_account(make_user, "group-submit", clinic, sites=[site])
    owner = portal_account(make_user, "group-owner", farm, whole=True)
    wrong_site = ClientSite.objects.create(
        client=clinic, kind="clinic", code="WEST", name="West clinic"
    )
    outside = portal_account(make_user, "group-outside", clinic, sites=[wrong_site])
    subject = record.subjects.get()
    detail = reverse("portal_reports:accession", args=[record.pk])
    pdf = reverse("portal_reports:pdf", args=[version.pk])
    for actor, permitted in [(owner, False), (outside, False), (submitter, True)]:
        client.force_login(actor)
        for term in (subject.name, subject.number):
            listed = client.get(reverse("portal_reports:accessions"), {"q": term})
            assert [a.pk for a in listed.context["page_obj"]] == ([record.pk] if permitted else [])
        page = client.get(detail)
        result = client.get(pdf)
        assert result.status_code == page.status_code == (200 if permitted else 404)
        assert (subject.number in page.content.decode()) is permitted
        assert reverse("animal:group-detail", args=[subject.group_id]) not in page.content.decode()
    assert AccessRecord.objects.filter(kind="file").count() == 1
    PortalAccess.objects.get(user=submitter).sites.set([wrong_site])
    assert client.get(detail).status_code == client.get(pdf).status_code == 404
    assert AccessRecord.objects.filter(kind="file").count() == 1
