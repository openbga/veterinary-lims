"""Independent verification of specimen review rulings S-01 and Q03."""

import datetime
import re

import pytest
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.services import correct_accession
from accessions.specimen_models import Specimen
from accessions.specimens import correct_specimen, decide_specimen
from catalog.services import update_specimen_type
from core.models import AuditEvent


def shown(response):
    return re.search(r'name="shown" value="([^"]+)"', response.content.decode()).group(1)


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["add", "correct"])
def test_stale_collection_date_form_preserves_typing_and_requires_review(
    operation, client, cs, sup, receive, rex, serum, add
):
    old_date = laboratory_today() - datetime.timedelta(days=2)
    accession = receive(animals=[rex], collected_on=old_date)
    subject = accession.subjects.get()
    specimen = None
    if operation == "correct":
        specimen = add(accession_id=accession.pk, subject=subject.pk, decision="accepted")
    url = reverse(
        f"accessions:specimen-{operation}", args=[specimen.pk if specimen else accession.pk]
    )
    client.force_login(cs)
    page = client.get(url)
    assert page.status_code == 200
    date_as_drawn = page.context["form"]["collected_on"].value()
    assert date_as_drawn == old_date
    posted_date = date_as_drawn.isoformat()
    assert f'name="collected_on" value="{posted_date}"' in page.content.decode()

    new_date = old_date - datetime.timedelta(days=1)
    correct_accession(
        actor=sup,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Collection day on the submission was misread",
        collected_on=new_date,
    )
    data = {
        "subject": str(subject.pk),
        "specimen_type": str(serum.pk),
        "containers": "4",
        "collected_on": posted_date,
        "coolant_state": "cold",
        "container_problems": ["leaked"],
        "decision": "deviation",
        "deviation": "One tube leaked in transit.",
        "report_statement": "Interpret findings for this specimen with this deviation in mind.",
        "client_consulted": "on",
        "shown": shown(page),
    }
    if specimen:
        data.update(expected_revision=str(specimen.revision), reason="Correct the intake notes")
    original_audits = AuditEvent.objects.filter(object_type="accessions.specimen").count()

    refused = client.post(url, data)
    assert refused.status_code == 200
    form = refused.context["form"]
    assert new_date.isoformat() in str(form.errors["collected_on"])
    for key, value in data.items():
        if key == "container_problems":
            assert form.data.getlist(key) == value
        elif key != "shown":
            assert form.data[key] == value
    assert AuditEvent.objects.filter(object_type="accessions.specimen").count() == original_audits
    if specimen:
        specimen.refresh_from_db()
        assert (specimen.collected_on, specimen.containers, specimen.revision) == (None, 1, 1)
    else:
        assert not Specimen.objects.filter(accession=accession).exists()

    # The operator reviews the new accession date and chooses to follow it on the next save.
    data.update(collected_on=new_date.isoformat(), shown=shown(refused))
    saved = client.post(url, data)
    assert saved.status_code == 302
    stored = Specimen.objects.get(accession=accession)
    assert (stored.collected_on, stored.collection_date, stored.containers) == (None, new_date, 4)
    assert stored.deviation == data["deviation"]
    event = AuditEvent.objects.get(
        action="specimen.corrected" if specimen else "specimen.added",
        object_type="accessions.specimen",
        object_id=str(stored.pk),
        actor=cs,
    )
    assert event.after["collected_on"] is None
    if specimen:
        assert event.reason == data["reason"]


@pytest.mark.django_db
@pytest.mark.parametrize("has_own_date", [False, True])
def test_container_only_service_correction_leaves_collection_date_alone(
    has_own_date, cs, accession, add
):
    own_date = accession.collected_on - datetime.timedelta(days=1) if has_own_date else None
    specimen = add(collected_on=own_date)
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        containers=2,
        reason="Two containers were received",
    )
    specimen.refresh_from_db()
    assert (specimen.collected_on, specimen.containers, specimen.revision) == (own_date, 2, 2)
    event = AuditEvent.objects.get(action="specimen.corrected", object_id=str(specimen.pk))
    assert event.before["collected_on"] == event.after["collected_on"]


@pytest.mark.django_db
def test_history_uses_the_catalog_names_from_each_specimen_event(client, cs, sup, add, serum, edta):
    specimen = add()
    first_name = serum.name
    serum = update_specimen_type(
        actor=sup,
        specimen_type_id=serum.pk,
        expected_revision=serum.revision,
        name="Serum from plain tube",
        reason="Clarify the catalog label",
    )
    specimen = decide_specimen(
        actor=cs, specimen_id=specimen.pk, expected_revision=specimen.revision, decision="accepted"
    )
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        specimen_type=edta.pk,
        type_shown=edta.name,
        reason="Correct the recorded tube type",
    )
    for kind, name in ((serum, "Serum from red-cap tube"), (edta, "EDTA tube whole blood")):
        update_specimen_type(
            actor=sup,
            specimen_type_id=kind.pk,
            expected_revision=kind.revision,
            name=name,
            reason="Update the catalog wording",
        )

    events = {
        event.action: event
        for event in AuditEvent.objects.filter(
            object_type="accessions.specimen", object_id=str(specimen.pk)
        )
    }
    for state, kind, name in (
        (events["specimen.added"].after, serum, first_name),
        (events["specimen.decided"].before, serum, serum.name),
        (events["specimen.decided"].after, serum, serum.name),
        (events["specimen.corrected"].before, serum, serum.name),
        (events["specimen.corrected"].after, edta, edta.name),
    ):
        assert (
            state["specimen_type"],
            state["specimen_type_code"],
            state["specimen_type_name"],
        ) == (
            kind.pk,
            kind.code,
            name,
        )

    client.force_login(cs)
    page = client.get(reverse("accessions:specimen-detail", args=[specimen.pk]))
    assert page.status_code == 200
    type_changes = [
        row
        for item in page.context["history"]
        for row in item["changes"]
        if row[0] == "Specimen type"
    ]
    assert type_changes == [("Specimen type", serum.name, edta.name)]
    assert serum.name in page.content.decode()


@pytest.mark.django_db
def test_history_can_still_render_an_event_written_before_type_names_were_stored(
    client, cs, add, serum, edta
):
    specimen = add(specimen_type=edta.pk)
    AuditEvent.objects.create(
        actor=cs,
        action="specimen.corrected",
        object_type="accessions.specimen",
        object_id=str(specimen.pk),
        before={"specimen_type": serum.pk, "specimen_type_code": serum.code},
        after={"specimen_type": edta.pk, "specimen_type_code": edta.code},
        reason="Correct the recorded tube type",
    )
    client.force_login(cs)
    page = client.get(reverse("accessions:specimen-detail", args=[specimen.pk]))
    assert page.status_code == 200
    assert ("Specimen type", serum.name, edta.name) in [
        change for entry in page.context["history"] for change in entry["changes"]
    ]
