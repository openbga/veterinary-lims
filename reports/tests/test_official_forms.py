"""The signed ordering pages and every reading of the frozen report agree on form identity."""

import json

import pytest
from django.urls import reverse

from accessions.models import OfficialOrder
from accessions.official import record_official_form
from accessions.order_models import OrderedTest
from accessions.tests.test_order_views import drawn, order_data, order_url
from accounts.grant_ends import database_today
from authorizations.tests.helpers import authorize
from catalog.lab_tests import add_component, create_test, update_test
from catalog.tests.method_helpers import approve_for_orders
from reports.models import ReportVersion

from .conftest import finish, pdf_text


def certify_staff(manager, test, entrant, reviewer):
    day = database_today()
    authorize(manager, entrant, test=test, action="certification", ends_on=day)
    authorize(manager, reviewer, test=test, action="certification", ends_on=day)


@pytest.mark.django_db
def test_outside_order_carries_only_its_issued_identifiers_into_a_later_release(
    client, cs, tech, sup, edta, clinpath, specimen, accession, releaser, second
):
    policy = {
        "number": "DEMO-7",
        "edition": "Example A",
        "max_days": 2,
        "required_fields": ["description", "home_premises"],
    }
    test = create_test(
        actor=sup,
        code="PAPER",
        name="Example office record",
        section=clinpath,
        specimen_types=[edta],
        official_form=policy,
    )
    add_component(actor=sup, test_id=test.pk, code="RESULT", name="Example entry", kind="text")
    approve_for_orders(sup, test)
    details = dict(
        actor=cs,
        accession_id=accession.pk,
        subject_id=specimen.subject_id,
        test_id=test.pk,
        revision=test.current_revision.number,
        drawn_on=specimen.collection_date,
        description="Private coat",
        home_premises="Private home",
        reason="Private reason",
    )
    client.force_login(tech)
    url = order_url(specimen)
    reason = "Synthetic office request"
    values = order_data(drawn(client, specimen), other=[test], reason=reason)
    assert client.post(url, values).status_code == 200
    assert not OfficialOrder.objects.exists()
    accession.refresh_from_db()
    original = record_official_form(
        **details,
        expected_revision=accession.revision,
        serial="DEMO-0009",
    )
    # The earlier signed page did not show the serial and still cannot authorize it.
    assert client.post(url, values).status_code == 200
    fresh = order_data(drawn(client, specimen), other=[test], reason=reason)
    assert client.post(url, fresh).status_code == 302
    order = OrderedTest.objects.get(test=test)
    assert order.official_order.declaration == original
    accession.refresh_from_db()
    record_official_form(
        **details,
        expected_revision=accession.revision,
        previous_id=original.pk,
        serial="DEMO-0010",
    )
    updated = update_test(
        actor=sup,
        test_id=test.pk,
        expected_revision=test.revision,
        reason="Different edition",
        official_form={**policy, "number": "DEMO-8", "edition": "Example B"},
    )
    certify_staff(sup, test, tech, releaser)
    finish(order, tech, releaser, {"RESULT": "Example record"})
    client.force_login(releaser)
    url = reverse("reports:release", args=[accession.pk])
    preview = client.get(url)
    response = client.post(url, {"shown": preview.context["form"]["shown"].value()})
    assert response.status_code == 302
    version = ReportVersion.objects.get()
    saved = bytes(version.pdf)
    tests = {
        item["order"]: item
        for submission in json.loads(version.content)["specimens"]
        for item in submission["tests"]
    }
    expected = {"number": "DEMO-7", "edition": "Example A", "serial": "DEMO-0009"}
    assert tests[order.pk]["official_form"] == expected
    assert "official_form" not in tests[second.pk]
    update_test(
        actor=sup,
        test_id=test.pk,
        expected_revision=updated.revision,
        reason="End the requirement",
        official_form=None,
    )
    released = client.get(response["Location"])
    for page in (
        preview.content.decode(),
        released.content.decode(),
        version.content,
        " ".join(pdf_text(saved)),
    ):
        for identifier in expected.values():
            assert identifier in page
        for private in (
            "Private coat",
            "Private home",
            "Private reason",
            "DEMO-0010",
            "DEMO-8",
            "Example B",
        ):
            assert private not in page
    assert client.get(reverse("reports:version-pdf", args=[version.pk])).content == saved


@pytest.mark.parametrize("change", ["missing", "wrong", "private", "moved"])
def test_old_or_inconsistent_report_copy_refuses_the_whole_release(
    cs, sup, accession, specimen, titre, tech, releaser, monkeypatch, change
):
    from django.db import IntegrityError

    from accessions.tests.order_fixtures import place
    from accessions.tests.test_official_forms import POLICY, later
    from core.models import AuditEvent
    from reports import services
    from reports.content import content_sha256, read_accession
    from reports.models import ReportedOrder

    test = update_test(
        actor=sup,
        test_id=titre.pk,
        expected_revision=titre.revision,
        reason="Example office record",
        official_form=POLICY,
    )
    form = later(cs, accession, test)
    (order,) = place(cs, specimen, test, official_shown={test.pk: form.pk})
    certify_staff(sup, test, tech, releaser)
    finish(order, tech, releaser, {"RESULT": "Example entry"})
    accession.refresh_from_db()
    before = accession.status, accession.revision, AuditEvent.objects.count()
    reading = read_accession(accession.pk)
    item = reading.content["specimens"][0]
    row = item["tests"][0]
    if change == "missing":
        # The previous builder never recognized the optional field on the test.
        del row["official_form"]
    elif change == "wrong":
        row["official_form"]["serial"] = "DEMO-0010"
    elif change == "private":
        row["official_form"]["description"] = "Private"
    else:
        item["animal"] += 1
    monkeypatch.setattr(services, "read_accession", lambda _pk: reading)
    with pytest.raises(IntegrityError, match="issued form and animal"):
        services.release_report(
            actor=releaser,
            accession_id=accession.pk,
            shown=services.ReleaseClaim(content_sha256(reading.content), 0),
        )
    accession.refresh_from_db()
    assert (accession.status, accession.revision, AuditEvent.objects.count()) == before
    assert not ReportVersion.objects.exists() and not ReportedOrder.objects.exists()


@pytest.mark.django_db
def test_cancellation_keeps_the_serial_with_the_right_animal_on_a_later_report(
    receive, cs, sup, titre, rex, rex2, serum, today, releaser
):
    from django.core.exceptions import ValidationError
    from django.db import IntegrityError, transaction

    from accessions.models import OfficialDeclaration
    from accessions.specimens import add_specimen, correct_specimen
    from accessions.tests.order_fixtures import cancel, place
    from accessions.tests.test_official_forms import POLICY, intent
    from reports.tests.conftest import release

    test = update_test(
        actor=sup,
        test_id=titre.pk,
        expected_revision=titre.revision,
        reason="Example office record",
        official_form=POLICY,
    )
    accession = receive(animals=[rex, rex2], official_forms=[intent(test, today, animal_id=rex.pk)])
    first, second = accession.subjects.all()
    specimen = add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=first.pk,
        specimen_type=serum.pk,
        type_shown=serum.name,
        decision="accepted",
        coolant_state="cold",
    )
    form = OfficialDeclaration.objects.get(subject=first)
    (order,) = place(cs, specimen, test, official_shown={test.pk: form.pk})
    cancel(cs, order)
    args = dict(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason="Correct allocation",
    )
    with pytest.raises(ValidationError, match="cancelled official order"):
        correct_specimen(**args, subject=second.pk)
    with pytest.raises(IntegrityError, match="keeps its animal"), transaction.atomic():
        type(specimen).objects.filter(pk=specimen.pk).update(subject=second)
    assert correct_specimen(**args, containers=2).containers == 2
    version = release(releaser, accession).version
    (item,) = json.loads(version.content)["specimens"]
    assert item["animal"] == first.sequence
    assert item["tests"][0]["official_form"]["serial"] == form.serial
    assert form.serial in " ".join(pdf_text(version.pdf))


@pytest.mark.django_db
def test_issued_pdf_keeps_distinct_official_identifiers(
    cs, sup, accession, specimen, titre, tech, releaser
):
    import io
    import re

    import pypdfium2

    from accessions.tests.order_fixtures import place
    from accessions.tests.test_official_forms import POLICY, change, later

    from .conftest import release

    test = change(titre, sup, {**POLICY, "number": "EX 7", "edition": "EX  7"})
    form = later(cs, accession, test, serial="EX   7")
    (order,) = place(cs, specimen, test, official_shown={test.pk: form.pk})
    certify_staff(sup, test, tech, releaser)
    finish(order, tech, releaser, {"RESULT": "Example entry"})
    version = release(releaser, accession).version
    [item] = json.loads(version.content)["specimens"]
    assert item["tests"][0]["official_form"] == {
        "number": "EX 7",
        "edition": "EX  7",
        "serial": "EX   7",
    }
    # PDFium can collapse adjacent spaces when extracting text. Measure the printed
    # gaps between the same glyphs instead, in the final PDF that was signed.
    with pypdfium2.PdfDocument(io.BytesIO(bytes(version.pdf))) as document:
        page = document[0]
        text = page.get_textpage()
        raw = text.get_text_range()
        line = raw.index("Official form EX")
        gaps = [
            text.get_charbox(line + match.end() - 1)[0] - text.get_charbox(line + match.start())[2]
            for match in re.finditer("X +7", raw[line:].splitlines()[0])
        ]
        one, two, three = gaps
        assert one < two < three
        assert three - two == pytest.approx(two - one, abs=0.01)
