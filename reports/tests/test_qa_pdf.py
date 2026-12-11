"""Independent review (2026-12-11): the PDF's content read back from the file, values printed
exactly as stored, long and non-ASCII text, nothing fetched, nothing personal beyond what the
report is for; and personal details kept out of the audit trail and the logs (rule 21).

Synthetic data only."""

import json
import logging
import socket

import pytest
from django.urls import reverse

from accessions.order_models import OrderedTest
from clients.models import Client, ClientContact
from core.models import AuditEvent
from reports.models import ReportVersion
from reports.tests.conftest import FULL_PANEL, finish, pdf_text, release
from results.tests.conftest import complete, enter, review


def text_of(version):
    return "\n".join(pdf_text(bytes(ReportVersion.objects.get(pk=version.pk).pdf)))


def flat(text):
    """PDF text with line breaks and soft hyphens taken out, to find text a cell wrapped."""
    return "".join(text.split()).replace("­", "").replace("￾", "")


def reviewed_panel(order, tech, reviewer, values):
    enter(tech, order, values)
    complete(tech, order)
    review(reviewer, order)
    return OrderedTest.objects.get(pk=order.pk)


def test_values_are_printed_exactly_as_stored(accession, order, tech, value, releaser):
    note = "Markup <b>kept</b> & \"quoted\" 'single' <script>x</script> 5 < 6 > 4"
    reviewed_panel(
        order,
        tech,
        releaser,
        dict(FULL_PANEL, ALB="<10.0", GLU="5.20", RATIO=">3", HW=value("POS").pk, NOTE=note),
    )
    version = release(releaser, accession).version
    content = json.loads(ReportVersion.objects.get(pk=version.pk).content)
    lines = {line["code"]: line for line in content["specimens"][0]["tests"][0]["lines"]}
    assert lines["ALB"]["value"] == "<10.0"
    assert lines["GLU"]["value"] == "5.20"
    assert lines["RATIO"]["value"] == ">3"
    assert lines["NOTE"]["value"] == note
    text = flat(text_of(version))
    for expected in ("<10.0", "5.20", ">3", flat(note), "Positive"):
        assert expected in text, expected


def test_non_ascii_names_print_or_name_their_code_point(
    accession, reviewed_order, releaser, rex, clinic
):
    from animals.models import Animal

    Animal.objects.filter(pk=rex.pk).update(name="Zoë Ñandú Øst")
    Client.objects.filter(pk=clinic.pk).update(name="Clínica Ejemplo Ærø 中")
    version = release(releaser, accession).version
    text = text_of(version)
    assert "Zoë Ñandú Øst" in text
    assert "Clínica Ejemplo Ærø" in text
    assert "中" in text or "[U+4E2D]" in text


@pytest.mark.parametrize("where", ["text_result", "deviation_statement"])
def test_long_text_with_line_breaks_within_the_limits_releases(
    accession, order, tech, value, releaser, add, where
):
    """A text result line and a deviation statement both take 2000 characters with line breaks
    (results TEXT_MAX, accessions NARRATIVE_MAX). Each is printed inside one table cell, which
    ReportLab does not split across pages: a cell taller than a page fails the release."""
    long_text = "\n".join(f"Finding {index:03d}: normal." for index in range(90))
    assert len(long_text) <= 2000
    note = "Short note."
    if where == "text_result":
        note = long_text
    else:
        add(
            decision="deviation",
            deviation="Received warm.",
            report_statement=long_text,
            client_consulted=False,
        )
    reviewed_panel(order, tech, releaser, dict(FULL_PANEL, HW=value("NEG").pk, NOTE=note))
    version = release(releaser, accession).version
    pages = pdf_text(bytes(ReportVersion.objects.get(pk=version.pk).pdf))
    assert "Finding 089: normal." in "\n".join(pages)
    for number, page in enumerate(pages, start=1):
        assert f"Page {number} of {len(pages)}" in page


def test_a_long_comment_runs_onto_further_pages_with_every_page_numbered(
    accession, order, tech, value, releaser
):
    comment = "\n".join(f"Comment line {index:03d}, synthetic." for index in range(60))
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk), comment=comment)
    complete(tech, order)
    review(releaser, order)
    version = release(releaser, accession).version
    pages = pdf_text(bytes(ReportVersion.objects.get(pk=version.pk).pdf))
    assert len(pages) >= 2
    assert "Comment line 059, synthetic." in "\n".join(pages)
    for number, page in enumerate(pages, start=1):
        assert f"Report {version.code}" in page
        assert f"Page {number} of {len(pages)}" in page
    assert f"End of report {version.code}" in pages[-1]


def test_nothing_is_fetched_while_the_pdf_is_made(accession, reviewed_order, releaser, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the PDF fetched something over the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    from reports import pdf
    from reports.content import read_accession

    reading = read_accession(accession.pk)
    data = pdf.render(
        reading.content,
        {
            "code": "QA-R1",
            "number": 1,
            "kind": "final",
            "released_at": "2026-12-10T09:00:00-06:00",
            "released_by": "Synthetic Releaser",
            "replaces": [],
            "replaced_kinds": [],
        },
    )
    assert data.startswith(b"%PDF")
    assert b"http://" not in data.replace(b"http://www.reportlab.com", b"")
    assert b"/URI" not in data


@pytest.fixture
def contact_details(clinic, vet):
    """Contact details of the submitter and its veterinarian that no report prints."""
    Client.objects.filter(pk=clinic.pk).update(
        phone="555-0199", email="office@clinic.example.invalid"
    )
    ClientContact.objects.filter(pk=vet.pk).update(phone="555-0177")
    return ("555-0199", "office@clinic.example.invalid", "555-0177", "vet@clinic.example.invalid")


def test_the_copy_and_pdf_hold_no_contact_details_of_submitter_or_veterinarian(
    receive, rex, vet, add, tech, panel, value, releaser, contact_details
):
    from accessions.tests.order_fixtures import place

    accession = receive(animals=[rex], veterinarian=vet.pk, owner_name="Synthetic Owner Person")
    specimen = add(
        accession_id=accession.pk, subject=accession.subjects.get().pk, decision="accepted"
    )
    order = place(tech, specimen, panel)[0]
    reviewed_panel(order, tech, releaser, dict(FULL_PANEL, HW=value("NEG").pk))
    version = release(releaser, accession).version
    stored = ReportVersion.objects.get(pk=version.pk)
    text = text_of(version)
    assert "Synthetic Veterinarian" in text and "Synthetic Owner Person" in text
    for detail in contact_details:
        assert detail not in stored.content, detail
        assert detail not in text, detail


def test_no_name_or_contact_detail_reaches_the_audit_trail_or_the_logs(
    client, receive, rex, vet, add, tech, panel, value, releaser, contact_details, caplog
):
    from accessions.tests.order_fixtures import place

    accession = receive(animals=[rex], veterinarian=vet.pk, owner_name="Synthetic Owner Person")
    specimen = add(
        accession_id=accession.pk, subject=accession.subjects.get().pk, decision="accepted"
    )
    order = place(tech, specimen, panel)[0]
    reviewed_panel(order, tech, releaser, dict(FULL_PANEL, HW=value("NEG").pk))
    type(releaser).objects.filter(pk=releaser.pk).update(
        first_name="Synthetic", last_name="Releaser"
    )
    already = set(AuditEvent.objects.values_list("pk", flat=True))
    caplog.set_level(logging.DEBUG)
    client.force_login(releaser)
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    shown = client.get(url).context["form"]["shown"].value()
    response = client.post(url, {"shown": shown})
    assert response.status_code == 302
    version = ReportVersion.objects.get()
    client.get(reverse("reports:version-pdf", kwargs={"pk": version.pk}))
    events = AuditEvent.objects.exclude(pk__in=already)
    # Ruled (statuses, 00:13 UTC): the release moves the accession's status with its own audit
    # event, as the other status moves have.
    assert sorted(event.action for event in events) == [
        "accession.status_followed",
        "reportversion.released",
    ]
    written = json.dumps([[e.before, e.after, e.reason] for e in events]) + caplog.text
    for personal in (
        "Rex",
        "Synthetic Owner Person",
        "Synthetic Veterinarian",
        "Example Clinic",
        "Synthetic Releaser",
        "31.5",
        *contact_details,
    ):
        assert personal not in written, personal


def test_a_final_after_a_test_added_prints_the_added_test_and_the_kinds_replaced(
    accession, reviewed_order, releaser, tech, specimen, titre
):
    from accessions.tests.order_fixtures import place

    r1 = release(releaser, accession).version
    added = place(tech, specimen, titre)[0]
    finish(added, tech, releaser)
    r2 = release(releaser, accession).version
    text = text_of(r2)
    assert r2.kind == "final"
    assert f"This final report replaces the final version {r1.code}." in text
    assert "1:64" in text


def test_the_release_page_never_answers_a_server_error_for_text_within_the_limits(
    client, accession, order, tech, value, releaser
):
    """Rule 9 (no input is a 500): a reviewed text line of 90 short lines, within TEXT_MAX, is
    locked once reviewed (amendments are a later item), so whatever the release does with it, the
    page must answer, not fail."""
    long_text = "\n".join(f"Finding {index:03d}: normal." for index in range(90))
    reviewed_panel(order, tech, releaser, dict(FULL_PANEL, HW=value("NEG").pk, NOTE=long_text))
    client.force_login(releaser)
    client.raise_request_exception = False
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    page = client.get(url)
    assert page.status_code == 200
    response = client.post(url, {"shown": page.context["form"]["shown"].value()})
    assert response.status_code in (200, 302), response.status_code
