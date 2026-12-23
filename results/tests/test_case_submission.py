"""The necropsy case page opens with the animal and the submission: its header names the subject
with its signalment tags and says whose "in progress" is whose, and its first panel holds the
Results page's subject facts, whom the accession came from, any owner, the client's reference,
collection and receipt, and the clinical history, read-only. A group's case shows the group's
facts instead. A reader the case page refuses never sees any of it. Synthetic records only."""

import re
from functools import partial

import pytest
from django.urls import reverse

from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import place
from catalog.models import Coolant, SpecimenType
from results import case_selectors, cases

pytestmark = pytest.mark.django_db

HISTORY = "Synthetic history: found collapsed this morning.\nPale gums <noted> by the owner."
OWNER = "Example Owner"


@pytest.fixture
def accession(receive, rex, site):  # the order fixtures' accession, with its submission details
    return receive(
        animals=[rex],
        submitter_site=site.pk,
        client_reference="EX-0077",
        owner_name=OWNER,
        history=HISTORY,
    )


@pytest.fixture
def body_type(db):
    return SpecimenType.objects.create(
        code="BODY", name="Example record", coolant=Coolant.AMBIENT, divisible=True
    )


@pytest.fixture
def case_test(make_test, clinpath, body_type):
    return make_test("CASE", "Case record", clinpath, [], [body_type])


def open_case(actor, specimen, test):
    (order,) = place(actor, specimen, test)
    cases.open_case(
        actor=actor,
        order_id=order.pk,
        shown=case_selectors.opening_claim(actor, order),
        gross="Synthetic gross findings",
    )
    return order


@pytest.fixture
def case_order(tech, add, body_type, case_test):
    return open_case(tech, add(specimen_type=body_type, decision="accepted"), case_test)


def main(response):
    """The page's main content, without the help drawer's text about it."""
    assert response.status_code == 200
    page = response.content.decode()
    return page[page.index("<main") : page.index("</main>")]


def header(response):
    """The key facts under the title."""
    page = response.content.decode()
    return page[page.index('<ul class="vr-page-meta">') : page.index('class="vr-page-actions"')]


def panel(page):
    """The first panel, from its heading to the Gross findings heading."""
    return page[page.index('id="submission-heading"') : page.index('id="findings-heading"')]


def fact(html, label):
    found = html[html.index(f"<dt>{label}</dt>") :]
    return found[: found.index("</dd>")]


def tags(html):
    """The texts of the signalment tags in `html`."""
    found = html.split('<ul class="vr-signalment"', 1)[1].split("</ul>", 1)[0]
    return [part.split("</li>", 1)[0].rsplit(">", 1)[-1] for part in found.split("<li")[1:]]


def url(order):
    return reverse("results:case", args=[order.pk])


def test_the_case_opens_with_the_animal_and_the_submission(client, tech, case_order, rex):
    client.force_login(tech)
    page = main(client.get(url(case_order)))
    heading = page.index('id="submission-heading">Animal and submission</h2>')
    assert heading < page.index('id="findings-heading"')
    first = panel(page)
    accession = Accession.objects.get(pk=case_order.accession_id)
    subject = case_order.specimen.subject
    assert f'href="{reverse("animal:detail", args=[rex.pk])}">Rex' in fact(first, "Animal")
    assert "Dog" in fact(first, "Species")
    assert subject.get_sex_display() in fact(first, "Sex")
    assert "Beagle" in fact(first, "Breed")
    assert subject.age_text in fact(first, "Age at collection")
    assert "Example Clinic, Main clinic" in fact(first, "Submitting organization")
    assert OWNER in fact(first, "Owner or producer")
    assert '<span class="vr-id vr-id-wrap">EX-0077</span>' in fact(first, "Client's reference")
    collected = case_order.specimen.collection_date.isoformat()
    assert f'<time datetime="{collected}">{collected}</time>' in fact(first, "Collected")
    assert accession.received_at.isoformat()[:4] in fact(first, "Received")
    # The history, escaped, with its line break; the facts above say whom it came from.
    history = fact(first, "Clinical history")
    assert (
        "Synthetic history: found collapsed this morning.<br>"
        "Pale gums &lt;noted&gt; by the owner." in history
    )
    assert "From Example Clinic" not in page
    assert "<noted>" not in page
    # Read-only: nothing on the page edits these details.
    assert 'name="history"' not in page and 'name="client_reference"' not in page
    # The page's own links start with it.
    toc = page[page.index("vr-page-toc") :]
    assert toc.index("#submission-heading") < toc.index("#findings-heading")


def test_the_header_names_the_subject_with_its_tags_and_the_accessions_status(
    client, tech, case_order
):
    client.force_login(tech)
    response = client.get(url(case_order))
    meta = header(response)
    subject = case_order.specimen.subject
    assert '<strong>Rex</strong> <span class="vr-id">AN-000901</span>' in meta
    assert tags(meta) == ["Dog", "Beagle", subject.get_sex_display(), subject.age_text]
    # The case's own status and the accession's no longer read as the same words twice.
    assert len(re.findall(r"\bIn progress\b", meta)) == 1
    assert "<li>Accession in progress</li>" in meta
    assert case_order.test_code not in meta  # the test code stays in the breadcrumbs
    assert "STAT" not in meta
    # STAT follows the order's own priority, as on its Results page and the Pathology cases list.
    Accession.objects.filter(pk=case_order.accession_id).update(priority="stat")
    assert "STAT" not in header(client.get(url(case_order)))
    OrderedTest.objects.filter(pk=case_order.pk).update(priority="stat")
    assert "STAT" in header(client.get(url(case_order)))


def test_without_an_owner_a_history_or_a_reference_the_panel_says_so(
    client, tech, receive, rex, add, body_type, case_test
):
    record = receive(animals=[rex])
    specimen = add(
        accession_id=record.pk,
        subject=record.subjects.get().pk,
        specimen_type=body_type,
        decision="accepted",
    )
    order = open_case(tech, specimen, case_test)
    client.force_login(tech)
    first = panel(main(client.get(url(order))))
    assert "Owner or producer" not in first
    assert "Not given" in fact(first, "Client's reference")
    assert "Example Clinic" in fact(first, "Submitting organization")
    assert "The submitter gave no clinical history." in fact(first, "Clinical history")


def test_a_group_case_shows_the_groups_facts(
    client, tech, cs, receive, add, farm, site, dog, body_type, case_test
):
    from reports.tests.subject_examples import GROUP_NAME, group_specimen

    specimen = group_specimen(cs, receive, partial(add, specimen_type=body_type), farm, site, dog)
    order = open_case(tech, specimen, case_test)
    client.force_login(tech)
    response = client.get(url(order))
    page = main(response)
    assert 'id="submission-heading">Group and submission</h2>' in page
    first = panel(page)
    assert GROUP_NAME in first
    assert "Animal</dt>" not in first
    assert farm.name in fact(first, "Owner or producer")
    meta = header(response)
    assert f"<strong>{specimen.subject.number} {GROUP_NAME}</strong>" in meta
    assert tags(meta) == ["Dog", "Pen"]


def test_a_reader_the_case_page_refuses_never_sees_the_submission(
    client, make_user, case_order, clinic, other
):
    for user in (
        make_user("norole"),
        make_user("portal-own", client=clinic),
        make_user("portal-other", client=other),
    ):
        client.force_login(user)
        response = client.get(url(case_order))
        assert response.status_code in (403, 404), user.username
        page = response.content.decode()
        assert "Synthetic history" not in page and OWNER not in page, user.username


def test_client_services_reads_the_submission(client, cs, case_order):
    client.force_login(cs)
    assert "Synthetic history: found collapsed" in panel(main(client.get(url(case_order))))
