"""Ruled (F1): every text a report prints lays out at its longest stored value and at its largest
number of lines, across pages where it must, and a PDF that cannot be made refuses the release
with a message, inside the transaction, taking no number."""

import pytest
from django.urls import reverse

from accessions.models import Accession
from accessions.specimen_models import RejectionReason
from accessions.tests.order_fixtures import place
from animals.models import Animal, Species
from catalog.lab_tests import add_component, create_test
from catalog.models import ChoiceValue, ResultKind, Unit
from catalog.tests.method_helpers import approve_for_orders
from clients.models import Client, ClientContact
from core.models import Lab
from reports import pdf, services
from reports.models import ReportVersion
from reports.tests.conftest import FULL_PANEL, pdf_text, release
from results.models import TEXT_MAX
from results.tests.conftest import complete, enter, review, write_comment

NARRATIVE_MAX = 2000  # accessions.specimen_models.NARRATIVE_MAX


def shaped(limit, shape):
    """A text of exactly `limit` characters: one unbroken word, or as many lines as it can hold
    (one character each)."""
    if shape == "word":
        return "W" * limit
    return "\n".join(["x"] * ((limit + 1) // 2))[:limit]


def read(version):
    """The PDF's pages as text, each page checked for its head and foot."""
    stored = ReportVersion.objects.get(pk=version.pk)
    pages = pdf_text(bytes(stored.pdf))
    for number, page in enumerate(pages, start=1):
        assert f"Report {stored.code}" in page
        assert f"Page {number} of {len(pages)}" in page
    assert f"End of report {stored.code}" in pages[-1]
    return pages


@pytest.mark.parametrize("shape", ["word", "lines"])
def test_every_name_and_detail_at_its_limit_releases(
    shape, receive, rex, vet, add, tech, panel, value, releaser, leaked, sup, clinpath, dog, serum
):
    # The animal at its limits before receipt: the accession copies its breed then.
    Animal.objects.filter(pk=rex.pk).update(
        name=shaped(80, shape), breed_id=None, breed_text=shaped(80, shape)
    )
    accession = receive(animals=[rex], veterinarian=vet.pk, owner_name="Synthetic Owner")
    Lab.objects.filter(pk=1).update(
        name=shaped(160, shape),
        address_line1=shaped(160, shape),
        address_line2=shaped(160, shape),
        city=shaped(80, shape),
        phone=shaped(40, shape),
    )
    Client.objects.filter(pk=accession.submitter_id).update(name=shaped(160, shape))
    ClientContact.objects.filter(pk=vet.pk).update(name=shaped(160, shape))
    Accession.objects.filter(pk=accession.pk).update(
        owner_name=shaped(160, shape),
        client_reference=shaped(60, shape),
        veterinarian_licence=shaped(40, shape),
    )
    Species.objects.filter(pk=dog.pk).update(common_name=shaped(80, shape))
    RejectionReason.objects.filter(pk=leaked.pk).update(label=shaped(160, shape))
    type(releaser).objects.filter(pk=releaser.pk).update(
        first_name=shaped(150, shape), last_name=shaped(150, shape)
    )
    subject = accession.subjects.get().pk
    add(
        accession_id=accession.pk,
        subject=subject,
        decision="rejected",
        rejection_reason=leaked.pk,
        rejection_note="Leaked.",
    )
    specimen = add(accession_id=accession.pk, subject=subject, decision="accepted")
    # A test, its line and its unit, and a choice, at their limits.
    Unit.objects.filter(symbol="g/L").update(symbol=shaped(40, shape))
    ChoiceValue.objects.filter(choice_list__code="POSNEG", code="NEG").update(
        label=shaped(80, shape)
    )
    long_test = create_test(
        actor=sup,
        code="L" * 20,
        name=shaped(120, shape),
        section=clinpath,
        species=[dog],
        specimen_types=[serum],
    )
    add_component(
        actor=sup,
        test_id=long_test.pk,
        code="C" * 20,
        name=shaped(80, shape),
        kind=ResultKind.TEXT,
        order=1,
    )
    approve_for_orders(sup, long_test)
    for test in (panel, long_test):
        order = place(tech, specimen, test)[0]
        values = dict(FULL_PANEL, HW=value("NEG").pk) if test == panel else {"C" * 20: "Clear."}
        enter(tech, order, values)
        complete(tech, order)
        review(releaser, order)
    version = release(releaser, accession).version
    read(version)


@pytest.mark.parametrize("shape", ["word", "lines"])
@pytest.mark.parametrize("where", ["text_result", "not_done", "comment", "deviation_statement"])
def test_every_long_text_at_its_limit_releases(
    shape, where, accession, order, tech, value, releaser, add, edta
):
    values = dict(FULL_PANEL, HW=value("NEG").pk)
    long_text = shaped(TEXT_MAX if where != "deviation_statement" else NARRATIVE_MAX, shape)
    if where == "text_result":
        values["NOTE"] = long_text
    elif where == "not_done":
        values["RATIO"] = ("not done", long_text)
    elif where == "deviation_statement":
        add(
            specimen_type=edta.pk,
            decision="deviation",
            deviation="Under-filled tube.",
            report_statement=long_text,
        )
    enter(tech, order, values)
    if where == "comment":
        write_comment(tech, order, long_text)
    complete(tech, order)
    review(releaser, order)
    version = release(releaser, accession).version
    pages = read(version)
    assert len(pages) >= 2 or shape == "word"


def test_a_pdf_that_cannot_be_made_is_a_refusal_taking_no_number(
    client, accession, reviewed_order, releaser, monkeypatch
):
    from reportlab.platypus.doctemplate import LayoutError

    def fails(content, release_details):
        raise LayoutError("synthetic: the layout does not fit")

    monkeypatch.setattr(pdf, "render", fails)
    client.force_login(releaser)
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    page = client.get(url)
    response = client.post(url, {"shown": page.context["form"]["shown"].value()})
    assert response.status_code == 200
    assert services.PDF_FAILED in response.context["form"].non_field_errors()
    assert not ReportVersion.objects.exists()
    monkeypatch.undo()
    assert release(releaser, accession).version.number == 1  # no number was taken
