"""The clinical history the submitter gave, where results are written and read: the Enter results
dialog and the order's Results page show it read-only, with whom it came from, for every order of
the accession; the empty state when none was given; a correction on the accession is what they
show next; and a reader the results pages refuse never sees it."""

import pytest
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession
from results.clinical_history import clinical_history
from results.tests.conftest import ENTRANTS, enter

pytestmark = pytest.mark.django_db

HISTORY = "Synthetic history: vomiting for two days, eating less.\nNo vaccinations <this> month."


@pytest.fixture
def accession(receive, rex, site):  # the order fixtures' accession, with a history and its source
    return receive(
        animals=[rex], submitter_site=site.pk, client_reference="EX-0042", history=HISTORY
    )


def received_day(accession):
    return timezone.localtime(Accession.objects.get(pk=accession.pk).received_at).date()


def correct(actor, order, **changes):
    """Correct the order's accession through the accession's own service, with a reason."""
    from accessions.services import correct_accession

    accession = Accession.objects.get(pk=order.accession_id)
    correct_accession(
        actor=actor,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic reason: the practice sent the details again by phone.",
        **changes,
    )


def main(response):
    """The page's main content, without the help drawer's text about it."""
    page = response.content.decode()
    return page[page.index("<main") : page.index("</main>")]


def pages(order):
    return {
        "enter": reverse("results:enter", args=[order.pk]),
        "order": reverse("results:order", args=[order.pk]),
    }


def test_the_history_reads_its_text_and_whom_it_came_from(accession):
    found = clinical_history(accession)
    assert found.text == HISTORY
    assert (found.submitter, found.site, found.client_reference) == (
        "Example Clinic",
        "Main clinic",
        "EX-0042",
    )
    assert timezone.localtime(found.received_at).date() == received_day(accession)
    assert clinical_history(accession.pk) == found
    assert clinical_history(999999) is None


@pytest.mark.parametrize("name", ["enter", "order"])
def test_both_pages_show_the_history_read_only_with_its_source(client, tech, order, name):
    client.force_login(tech)
    page = main(client.get(pages(order)[name]))
    # Escaped, with its line break kept.
    assert (
        "Synthetic history: vomiting for two days, eating less.<br>"
        "No vaccinations &lt;this&gt; month." in page
    )
    assert "<this>" not in page
    day = received_day(order.accession).isoformat()
    assert (
        "From Example Clinic, Main clinic · client's reference "
        f'<span class="vr-id">EX-0042</span> · received <time datetime="{day}">{day}</time>'
    ) in page
    # Nothing on these pages edits it: no field carries its name.
    assert 'name="history"' not in page


def test_the_dialog_shows_it_after_the_subject_and_before_the_comment(client, tech, order):
    client.force_login(tech)
    page = main(client.get(pages(order)["enter"]))
    heading = page.index('<h2 class="h6" id="entry-history-heading">Clinical history</h2>')
    assert page.index("A saved value is changed only with a reason") < heading
    assert heading < page.index('id="entry-comment-heading"')
    assert heading < page.index("<form")
    assert 'aria-labelledby="entry-history-heading"' in page


def test_the_results_page_shows_it_as_a_fact_of_the_animal_and_specimen(client, tech, order):
    enter(tech, order, {"ALB": "31.5"})
    client.force_login(tech)
    page = main(client.get(pages(order)["order"]))
    panel = page[page.index('id="subject-heading"') : page.index('id="results-heading"')]
    assert '<div class="vr-fact-wide"><dt>Clinical history</dt>' in panel
    assert "Synthetic history: vomiting for two days" in panel


@pytest.mark.parametrize("name", ["enter", "order"])
def test_no_history_says_so_and_still_names_its_source(client, cs, tech, order, name):
    correct(cs, order, history="", client_reference="")
    client.force_login(tech)
    page = main(client.get(pages(order)[name]))
    assert '<div class="vr-muted">The submitter gave no clinical history.</div>' in page
    assert "From Example Clinic, Main clinic · received" in page
    assert "client's reference" not in page


def test_a_correction_on_the_accession_is_what_the_pages_show_next(client, cs, tech, order):
    correct(cs, order, history="Synthetic corrected history: vomiting for three days.")
    client.force_login(tech)
    for name, url in pages(order).items():
        page = main(client.get(url))
        assert "Synthetic corrected history: vomiting for three days." in page, name
        assert "Synthetic history: vomiting for two days" not in page, name


@pytest.mark.parametrize("role", ["pathologist", "supervisor", "technologist"])
def test_every_entrant_role_sees_it_in_the_dialog(client, make_result_user, order, role):
    assert role in ENTRANTS
    client.force_login(make_result_user(f"u-{role}", role))
    page = main(client.get(pages(order)["enter"]))
    assert "Synthetic history: vomiting for two days" in page


def test_a_reader_the_results_pages_refuse_never_sees_it(client, make_user, order, clinic, other):
    for user in (
        make_user("norole"),
        make_user("portal-own", client=clinic),
        make_user("portal-other", client=other),
    ):
        client.force_login(user)
        for name, url in pages(order).items():
            response = client.get(url)
            assert response.status_code in (403, 404), (user.username, name)
            assert "Synthetic history" not in response.content.decode(), (user.username, name)
