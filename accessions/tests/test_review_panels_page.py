"""Independent review of panels (2026-12-11): ordering a panel through its page against the
service, a form opened and the catalog changed before it is saved, malformed posts, and where an
order shows the panel it came from (the order, the accession's Orders panel, the worklists and
result entry) before and after the panel is changed, renamed or retired."""

import pytest
from django.urls import reverse

from accessions.order_models import OrderedTest
from accessions.orders import PANEL_ALREADY_ORDERED, PANEL_CHANGED, PANEL_NOT_OFFERED
from accessions.specimen_models import Specimen
from authorizations.tests.helpers import authorize
from catalog.lab_tests import update_test
from catalog.models import Panel, Test
from catalog.panels import create_panel, update_panel
from core.models import AuditEvent

from .conftest import PASSWORD
from .order_fixtures import place

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db


@pytest.fixture
def screen(sup, chem, titre):
    return create_panel(actor=sup, code="ZQPANEL", name="Screening panel", tests=[chem, titre])


@pytest.fixture
def signed_in(client, cs):
    assert client.login(username=cs.username, password=PASSWORD)
    return client


def url_of(specimen):
    return reverse("accessions:order-panel", kwargs={"pk": specimen.pk})


def drawn(client, specimen):
    response = client.get(url_of(specimen))
    assert response.status_code == 200
    form = response.context["form"]
    return {"expected_revision": form.initial["expected_revision"], "shown": form.claim_token}


def post(client, specimen, claim, panel, **more):
    data = {
        "panel": getattr(panel, "pk", panel),
        "priority": "stat",
        "requested_by": "laboratory",
        "outside_reason": "",
        **claim,
        **more,
    }
    return client.post(url_of(specimen), data)


def change(sup, panel, **data):
    return update_panel(
        actor=sup,
        panel_id=panel.pk,
        expected_revision=Panel.objects.get(pk=panel.pk).revision,
        reason="Reviewed",
        **data,
    )


def world():
    return OrderedTest.objects.count(), AuditEvent.objects.filter(
        action="orderedtest.ordered"
    ).count()


def errors_of(response):
    form = response.context["form"]
    return [text for texts in form.errors.values() for text in texts]


def kept(response, **expected):
    data = response.context["form"].data
    for name, value in expected.items():
        assert data.get(name) == value, (name, data.get(name))


# --- The page and the service give the same answer ----------------------------------------------


def test_a_test_already_open_refuses_the_panel_on_the_page_as_in_the_service(
    signed_in, cs, specimen, screen, chem
):
    place(cs, specimen, chem)
    claim = drawn(signed_in, specimen)
    before = world()
    response = post(signed_in, specimen, claim, screen)
    assert response.status_code == 200
    assert PANEL_ALREADY_ORDERED.format(names=chem.name) in errors_of(response)
    assert world() == before


def test_a_test_outside_the_rule_needs_a_reason_on_the_page_and_keeps_it_on_that_order_only(
    signed_in, sup, specimen, cbc, titre
):
    panel = create_panel(actor=sup, code="MIX", name="Mixed panel", tests=[cbc, titre])
    claim = drawn(signed_in, specimen)
    refused = post(signed_in, specimen, claim, panel)
    assert refused.status_code == 200 and errors_of(refused)
    assert not OrderedTest.objects.exists()
    claim = drawn(signed_in, specimen)
    done = post(signed_in, specimen, claim, panel, outside_reason="Asked by the clinic.")
    assert done.status_code == 302
    orders = {order.test_id: order for order in OrderedTest.objects.all()}
    assert orders[cbc.pk].outside_rule and orders[cbc.pk].outside_reason == "Asked by the clinic."
    assert not orders[titre.pk].outside_rule and orders[titre.pk].outside_reason == ""
    assert {order.priority for order in orders.values()} == {"stat"}


# --- A form opened, the catalog changed, then saved ---------------------------------------------


def test_the_panel_changed_after_the_page_was_drawn_is_refused_with_the_typing_kept(
    signed_in, sup, specimen, screen, chem, titre, cbc
):
    claim = drawn(signed_in, specimen)
    change(sup, screen, tests=[chem, titre, cbc])
    response = post(signed_in, specimen, claim, screen, outside_reason="Typed reason kept")
    assert response.status_code == 200
    assert not OrderedTest.objects.exists()
    assert errors_of(response)
    kept(response, priority="stat", requested_by="laboratory", outside_reason="Typed reason kept")


def test_the_panel_retired_after_the_page_was_drawn_is_refused_with_the_typing_kept(
    signed_in, sup, specimen, screen
):
    claim = drawn(signed_in, specimen)
    change(sup, screen, is_active=False)
    response = post(signed_in, specimen, claim, screen)
    assert response.status_code == 200
    assert not OrderedTest.objects.exists()
    assert PANEL_NOT_OFFERED.format(name=screen.name) in errors_of(response)
    kept(response, priority="stat", requested_by="laboratory")
    # Drawn again, the retired panel is shown as chosen but not offered: saving again is refused.
    again = {
        "expected_revision": response.context["form"].data["expected_revision"],
        "shown": response.context["form"].claim_token,
    }
    second = post(signed_in, specimen, again, screen)
    assert second.status_code == 200 and not OrderedTest.objects.exists()


def test_a_test_of_the_panel_renamed_after_the_page_was_drawn_is_refused(
    signed_in, sup, specimen, screen, titre
):
    claim = drawn(signed_in, specimen)
    update_test(
        actor=sup,
        test_id=titre.pk,
        expected_revision=Test.objects.get(pk=titre.pk).revision,
        reason="Renamed",
        name="Antibody titre (IFA)",
    )
    response = post(signed_in, specimen, claim, screen)
    assert response.status_code == 200 and errors_of(response)
    assert not OrderedTest.objects.exists()


def test_the_panel_renamed_after_the_page_was_drawn_is_refused(signed_in, sup, specimen, screen):
    claim = drawn(signed_in, specimen)
    change(sup, screen, name="Screening panel, canine")
    response = post(signed_in, specimen, claim, screen)
    assert response.status_code == 200
    assert PANEL_CHANGED.format(name="Screening panel, canine") in errors_of(response)
    assert not OrderedTest.objects.exists()


def test_a_specimen_rejected_after_the_page_was_drawn_takes_no_panel(
    signed_in, sup, specimen, screen, leaked
):
    from accessions.specimens import correct_specimen

    claim = drawn(signed_in, specimen)
    correct_specimen(
        actor=sup,
        specimen_id=specimen.pk,
        expected_revision=Specimen.objects.get(pk=specimen.pk).revision,
        reason="Leaked, found on unpacking.",
        decision="rejected",
        rejection_reason=leaked.pk,
        reason_shown=leaked.label,
        rejection_note="Container cracked.",
    )
    response = post(signed_in, specimen, claim, screen)
    assert response.status_code in (200, 302)
    assert not OrderedTest.objects.exists()


def test_an_accession_cancelled_after_the_page_was_drawn_takes_no_panel(
    signed_in, cs, accession, specimen, screen
):
    from accessions.services import cancel_accession

    claim = drawn(signed_in, specimen)
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=type(accession).objects.get(pk=accession.pk).revision,
        reason="Sent in error.",
    )
    response = post(signed_in, specimen, claim, screen)
    assert response.status_code in (200, 302)
    assert not OrderedTest.objects.exists()


# --- Malformed posts ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "panel_value",
    ["", "abc", "-1", "0", "1.5", "99999999999999999999999", "1e3", "١", "None"],
)
def test_a_malformed_panel_is_a_form_error_never_a_server_error(
    signed_in, specimen, screen, panel_value
):
    claim = drawn(signed_in, specimen)
    response = post(signed_in, specimen, claim, panel_value)
    assert response.status_code == 200
    assert not OrderedTest.objects.exists()


@pytest.mark.parametrize(
    "more",
    [
        {"shown": ""},
        {"shown": "forged"},
        {"expected_revision": "abc"},
        {"expected_revision": "99999999999999999999999"},
        {"priority": "urgent"},
        {"requested_by": "nobody"},
        {"outside_reason": "x" * 20000},
    ],
)
def test_a_malformed_post_saves_nothing_and_is_never_a_server_error(
    signed_in, specimen, screen, more
):
    claim = drawn(signed_in, specimen)
    response = post(signed_in, specimen, {**claim, **more}, screen)
    assert response.status_code == 200
    assert not OrderedTest.objects.exists()


def test_a_missing_specimen_is_not_found(signed_in, screen):
    response = signed_in.get(reverse("accessions:order-panel", kwargs={"pk": 99999999}))
    assert response.status_code == 404


# --- What an order shows of its panel -----------------------------------------------------------


@pytest.fixture
def ordered(signed_in, specimen, screen):
    claim = drawn(signed_in, specimen)
    response = post(signed_in, specimen, claim, screen)
    assert response.status_code == 302
    signed_in.get(response["Location"])  # the success message (naming the panel) is shown here
    assert "ZQPANEL" not in signed_in.get(reverse("accessions:worklists")).content.decode()
    return list(OrderedTest.objects.order_by("pk"))


def test_the_order_and_the_accession_keep_the_panel_as_ordered_after_it_is_renamed_and_retired(
    signed_in, sup, accession, specimen, screen, ordered, chem, titre
):
    change(sup, screen, name="Wellness screen", tests=[titre])
    change(sup, screen, is_active=False)
    for order in ordered:
        assert order.panel_revision.number == 1
        page = signed_in.get(reverse("accessions:order-detail", kwargs={"pk": order.pk}))
        assert page.status_code == 200
        text = page.content.decode()
        assert "Screening panel" in text and "ZQPANEL" in text
        assert "Wellness screen" not in text
        link = reverse("catalog:panel-revision", kwargs={"pk": screen.pk, "number": 1})
        assert link in text
        assert signed_in.get(link).status_code == 200
    text = signed_in.get(reverse("accessions:detail", kwargs={"pk": accession.pk})).content.decode()
    assert text.count("ZQPANEL") >= 2


def test_the_section_worklist_shows_the_panel_an_order_came_from(
    signed_in, specimen, ordered, chem
):
    response = signed_in.get(reverse("accessions:worklist", kwargs={"pk": chem.section_id}))
    assert response.status_code == 200
    assert "ZQPANEL" in response.content.decode()


def test_the_results_worklist_shows_the_panel_an_order_came_from(
    client, make_user, specimen, ordered, chem
):
    technologist = make_user("t-worklist", "technologist")
    assert client.login(username=technologist.username, password=PASSWORD)
    response = client.get(reverse("results:worklist", kwargs={"pk": chem.section_id}))
    assert response.status_code == 200
    assert "ZQPANEL" in response.content.decode()


def test_result_entry_shows_the_panel_an_order_came_from(client, make_user, sup, specimen, ordered):
    technologist = make_user("t-entry", "technologist")
    assert client.login(username=technologist.username, password=PASSWORD)
    order = ordered[0]
    authorize(sup, technologist, test=order.test)  # the entry page opens only with a grant
    for name in ("results:order", "results:enter"):
        response = client.get(reverse(name, kwargs={"pk": order.pk}))
        assert response.status_code == 200, name
        assert "ZQPANEL" in response.content.decode(), name
