"""The order pages: who reaches each address, the order form's offer and its signed claim, what a
refused order keeps, cancelling an order, an order's page, the sections' worklists (order, filters,
query budget), and the accession history entry for a status that followed its orders.

Dates are the laboratory's days, taken from the same helpers the pages use, so no test depends on
the hour it runs (run with ACCESSIONS_TEST_CLOCK=01:30 and 23:30)."""

import datetime
import re

import pytest
from django.core import signing
from django.db import connection, transaction
from django.http import QueryDict
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from accessions.add_ons import add_on_state
from accessions.days import laboratory_date, laboratory_zone
from accessions.models import Accession, Status
from accessions.order_forms import (
    NONE_OFFERED,
    SHOWN_SALT,
    SHOWN_STALE,
    OrderTestsForm,
    WorklistFilter,
    claim_digest,
)
from accessions.order_models import OrderedTest, OrderStatus
from accessions.order_permissions import CANCEL_ROLES, ORDER_ROLES
from accessions.order_views import NOT_TESTABLE
from accessions.orders import (
    ALREADY_CANCELLED,
    CANCELLED_ACCESSION,
    HAS_RESULTS,
    ORDER_CHANGED,
    SPECIMEN_CHANGED,
    TEST_CHANGED,
    TEST_NOT_OFFERED,
    cancel_order,
    follow_orders,
    order_tests,
)
from accessions.services import cancel_accession
from accessions.specimen_models import RejectionReason
from accessions.specimens import add_specimen
from accessions.tests.conftest import READERS
from catalog.lab_tests import add_component, create_test, update_test
from catalog.models import Coolant, ResultKind, Section, SpecimenType, Test, Unit
from catalog.tests.method_helpers import approve_for_orders
from core.models import AuditEvent

ORDERERS = ("admin", *ORDER_ROLES)
NOT_ORDERERS = tuple(role for role in READERS if role not in ORDERERS)
CANCELLERS = ("admin", *CANCEL_ROLES)
NOT_CANCELLERS = tuple(role for role in READERS if role not in CANCELLERS)


# --- Fixtures -----------------------------------------------------------------------------------


class Catalog:
    """The tests of the laboratory in these pages: two inside the rule for a dog's serum, and two
    outside it (another species; another specimen type)."""


@pytest.fixture
def serum(db):
    return SpecimenType.objects.create(
        code="SERUM", name="Serum", container="Red-top tube", coolant=Coolant.COLD_PACKS
    )


@pytest.fixture
def edta(db):
    return SpecimenType.objects.create(
        code="WB-EDTA", name="Whole blood, EDTA", coolant=Coolant.COLD_PACKS
    )


@pytest.fixture
def urine(db):
    return SpecimenType.objects.create(code="URINE", name="Urine", coolant=Coolant.COLD_PACKS)


@pytest.fixture
def leaked(db):
    return RejectionReason.objects.create(code="LEAKED", label="Container leaked in transit")


@pytest.fixture
def keeper(make_user):
    return make_user("keeper", "supervisor")


@pytest.fixture
def sup(make_user):
    return make_user("sup", "supervisor")


@pytest.fixture
def tech(make_user):
    return make_user("tech", "technologist")


@pytest.fixture
def lab(keeper, dog, cattle, serum, edta):
    """The catalog: CHEM and HW-AG are offered for a dog's serum; BVDV-PCR is for cattle and CBC
    for whole blood, so each is outside the rule for a dog's serum. CHEM's lines are added out of
    print order."""
    unit = Unit.objects.create(code="MMOL-L", symbol="mmol/L", description="Millimoles per litre")
    chemistry = Section.objects.create(code="CHEMISTRY", name="Chemistry")
    serology = Section.objects.create(code="SEROLOGY", name="Serology")
    made = Catalog()
    made.chemistry, made.serology = chemistry, serology
    made.chem = create_test(
        actor=keeper,
        code="CHEM",
        name="Chemistry panel",
        section=chemistry,
        species=[dog],
        specimen_types=[serum],
    )
    add_component(
        actor=keeper,
        test_id=made.chem.pk,
        code="GLU",
        name="Glucose",
        kind=ResultKind.NUMERIC,
        unit=unit,
        decimals=1,
        order=2,
    )
    add_component(
        actor=keeper,
        test_id=made.chem.pk,
        code="ALB",
        name="Albumin",
        kind=ResultKind.TEXT,
        order=1,
    )
    for attribute, code, name, section, species, types in (
        ("hw", "HW-AG", "Heartworm antigen", serology, [dog], [serum]),
        ("bvdv", "BVDV-PCR", "BVDV PCR", serology, [cattle], [serum]),
        ("cbc", "CBC", "Complete blood count", chemistry, [dog], [edta]),
    ):
        test = create_test(
            actor=keeper,
            code=code,
            name=name,
            section=section,
            species=species,
            specimen_types=types,
        )
        add_component(actor=keeper, test_id=test.pk, code="RESULT", name="Result", kind="text")
        setattr(made, attribute, test)
    for attribute in ("chem", "hw", "bvdv", "cbc"):
        approve_for_orders(keeper, getattr(made, attribute))
    return made


def accepted_specimen(actor, accession, specimen_type, **decision):
    decision.setdefault("decision", "accepted")
    return add_specimen(
        actor=actor,
        accession_id=accession.pk,
        subject=accession.subjects.first().pk,
        specimen_type=specimen_type.pk,
        coolant_state="cold",
        type_shown=specimen_type.name,
        **decision,
    )


@pytest.fixture
def accession(receive, rex):
    return receive(animals=[rex])


@pytest.fixture
def specimen(cs, accession, serum, lab):
    return accepted_specimen(cs, accession, serum)


def place(actor, specimen, *tests, **values):
    """Order `tests` on `specimen` through the service, as the form would (at the revisions the
    catalog holds now)."""
    specimen.refresh_from_db()
    return order_tests(
        actor=actor,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        tests=[test.pk for test in tests],
        revisions_shown={
            test.pk: Test.objects.get(pk=test.pk).current_revision.number for test in tests
        },
        **values,
    )


def receive_days_ago(receive, rex, days):
    received = timezone.now() - datetime.timedelta(days=days)
    return receive(animals=[rex], received_at=received, collected_on=laboratory_date(received))


def order_url(specimen):
    return reverse("accessions:order-add", args=[specimen.pk])


def hidden(page, name):
    tag = re.search(rf'<input[^>]*name="{name}"[^>]*>', page).group(0)
    return re.search(r'value="([^"]*)"', tag).group(1)


def inputs(page, name):
    """The input tags of a form control, by its name."""
    return re.findall(rf'<input[^>]*name="{name}"[^>]*>', page)


def is_checked(page, name, value):
    (tag,) = [t for t in inputs(page, name) if f'value="{value}"' in t]
    return " checked" in tag


def offered_boxes(page):
    return {int(pk) for pk in re.findall(r'<input[^>]*name="tests" value="(\d+)"', page)}


def other_options(page):
    block = re.search(r'<select[^>]*name="other_tests".*?</select>', page, re.S).group(0)
    return {int(pk) for pk in re.findall(r'<option value="(\d+)"', block)}


def selected_options(page):
    block = re.search(r'<select[^>]*name="other_tests".*?</select>', page, re.S).group(0)
    return {int(pk) for pk in re.findall(r'<option value="(\d+)"[^>]*selected', block)}


def drawn(client, specimen):
    """What the order form carries when drawn: the signed claim and the specimen's revision."""
    page = client.get(order_url(specimen)).content.decode()
    return {"shown": hidden(page, "shown"), "expected_revision": hidden(page, "expected_revision")}


def order_data(claim, *, tests=(), other=(), priority="routine", by="submitter", reason="", **more):
    return {
        "tests": [str(test.pk) for test in tests],
        "other_tests": [str(test.pk) for test in other],
        "priority": priority,
        "requested_by": by,
        "outside_reason": reason,
        **claim,
        **more,
    }


def worklist_url(section, **query):
    url = reverse("accessions:worklist", args=[section.pk])
    return f"{url}?" + "&".join(f"{key}={value}" for key, value in query.items()) if query else url


def worklist_orders(client, section, **query):
    response = client.get(worklist_url(section, **query))
    assert response.status_code == 200
    return list(response.context["page_obj"])


# --- Who reaches each page ----------------------------------------------------------------------


@pytest.fixture
def pages(cs, specimen, lab, accession):
    (order,) = place(cs, specimen, lab.hw)
    return {
        "accession": reverse("accessions:detail", args=[accession.pk]),
        "specimen": reverse("accessions:specimen-detail", args=[specimen.pk]),
        "detail": reverse("accessions:order-detail", args=[order.pk]),
        "worklists": reverse("accessions:worklists"),
        "worklist": reverse("accessions:worklist", args=[lab.serology.pk]),
        "add": order_url(specimen),
        "cancel": reverse("accessions:order-cancel", args=[order.pk]),
    }


READ = ("accession", "specimen", "detail", "worklists", "worklist")


@pytest.mark.parametrize("role", READERS)
def test_each_staff_role_reaches_what_its_role_allows(client, make_user, pages, role):
    client.force_login(make_user(f"u-{role}", role))
    for name in READ:
        assert client.get(pages[name]).status_code == 200, name
    for name, allowed in (("add", ORDERERS), ("cancel", CANCELLERS)):
        if role in allowed:
            assert client.get(pages[name]).status_code == 200, name
        else:
            assert client.get(pages[name]).status_code == 403, name
            assert client.post(pages[name], {}).status_code == 403, name
    assert OrderedTest.objects.count() == 1


def test_staff_without_a_role_and_portal_accounts_are_refused_and_anonymous_signs_in(
    client, make_user, pages, clinic, other
):
    for user in (
        make_user("norole"),
        make_user("portal-own", client=clinic),
        make_user("portal-other", client=other),
    ):
        client.force_login(user)
        for name, url in pages.items():
            assert client.get(url).status_code in (403, 404), (user.username, name)
            assert client.post(url, {}).status_code in (403, 404), (user.username, name)
    client.logout()
    for name, url in pages.items():
        response = client.get(url)
        assert response.status_code == 302 and "login" in response["Location"], name
        assert client.post(url, {}).status_code == 302, name
    assert OrderedTest.objects.filter(status=OrderStatus.ORDERED).count() == 1


@pytest.mark.parametrize("path", ["/accessions/orders/0/", "/accessions/orders/999999/"])
def test_a_missing_order_is_not_found(client, sup, path):
    client.force_login(sup)
    assert client.get(path).status_code == 404
    assert client.get(path + "cancel/").status_code == 404


@pytest.mark.parametrize("path", ["/accessions/specimens/0/orders/new/", "/accessions/orders/x/"])
def test_unknown_addresses_are_not_found(client, sup, path):
    client.force_login(sup)
    assert client.get(path).status_code == 404
    assert client.get("/accessions/worklists/0/").status_code == 404


# --- The order form's offer ---------------------------------------------------------------------


def test_the_form_offers_inside_tests_as_boxes_and_the_others_in_the_other_list(
    client, cs, specimen, lab
):
    client.force_login(cs)
    response = client.get(order_url(specimen))
    page = response.content.decode()
    assert response.status_code == 200
    assert offered_boxes(page) == {lab.chem.pk, lab.hw.pk}
    assert other_options(page) == {lab.bvdv.pk, lab.cbc.pk}
    assert 'name="outside_reason"' in page and 'name="priority"' in page
    claim = signing.loads(hidden(page, "shown"), salt=SHOWN_SALT)
    assert claim == {
        "a": add_on_state(specimen).digest,
        "s": specimen.revision,
        "t": {
            str(test.pk): test.current_revision.number
            for test in (lab.chem, lab.hw, lab.bvdv, lab.cbc)
        },
    }
    # The revision posted is the digest of that claim: what a kept copy keeps (accounts.kept).
    assert hidden(page, "expected_revision") == str(claim_digest(claim))
    # Nothing is ordered yet, so the intro names no test already ordered.
    assert "so not offered again: <span" not in page


def test_a_test_already_ordered_is_not_offered_again_and_is_named_in_the_intro(
    client, cs, specimen, lab
):
    place(cs, specimen, lab.hw)
    place(cs, specimen, lab.cbc, outside_reason="Synthetic reason for the whole blood count")
    client.force_login(cs)
    page = client.get(order_url(specimen)).content.decode()
    assert offered_boxes(page) == {lab.chem.pk}
    assert other_options(page) == {lab.bvdv.pk}
    assert "so not offered again: <span" in page
    assert re.search(r"CBC, HW-AG", page)


def test_a_cancelled_order_offers_its_test_again(client, cs, specimen, lab):
    (order,) = place(cs, specimen, lab.hw)
    cancel_order(
        actor=cs, order_id=order.pk, expected_revision=1, reason="Ordered twice by mistake"
    )
    client.force_login(cs)
    page = client.get(order_url(specimen)).content.decode()
    assert lab.hw.pk in offered_boxes(page)
    assert "so not offered again: <span" not in page


def test_the_form_starts_at_the_accession_priority(client, cs, receive, rex, serum, lab):
    stat = receive(animals=[rex], priority="stat")
    on_stat = accepted_specimen(cs, stat, serum)
    client.force_login(cs)
    page = client.get(order_url(on_stat)).content.decode()
    assert is_checked(page, "priority", "stat") and not is_checked(page, "priority", "routine")
    assert is_checked(page, "requested_by", "submitter")


def test_the_form_says_when_the_catalog_offers_nothing_for_the_specimen_type(
    client, cs, accession, urine, lab
):
    on_urine = accepted_specimen(cs, accession, urine)
    client.force_login(cs)
    page = client.get(order_url(on_urine)).content.decode()
    assert offered_boxes(page) == set()
    assert escape(NONE_OFFERED) in page
    assert other_options(page) == {lab.chem.pk, lab.hw.pk, lab.bvdv.pk, lab.cbc.pk}


# --- Ordering -----------------------------------------------------------------------------------


def test_ordering_tests_creates_the_orders_and_returns_to_the_accession(
    client, cs, accession, specimen, lab
):
    client.force_login(cs)
    claim = drawn(client, specimen)
    response = client.post(
        order_url(specimen),
        order_data(claim, tests=[lab.chem, lab.hw], priority="stat", by="laboratory"),
    )
    assert response.status_code == 302
    assert response["Location"].startswith(reverse("accessions:detail", args=[accession.pk]))
    orders = OrderedTest.objects.filter(specimen=specimen)
    assert {order.test.code for order in orders} == {"CHEM", "HW-AG"}
    assert {(o.priority, o.requested_by, o.outside_rule, o.ordered_by_id) for o in orders} == {
        ("stat", "laboratory", False, cs.pk)
    }
    assert {o.test_revision_id for o in orders} == {
        lab.chem.current_revision_id,
        lab.hw.current_revision_id,
    }
    page = client.get(response["Location"]).content.decode()
    assert f"Ordered on {specimen.code}: CHEM, HW-AG." in page
    panel = page[page.index('id="orders-heading"') :]
    assert "Chemistry panel" in panel and "Heartworm antigen" in panel
    assert panel.count("STAT") >= 2
    # An order changes no status by itself: the accession stays received.
    accession.refresh_from_db()
    assert accession.status == Status.RECEIVED
    assert AuditEvent.objects.filter(action="orderedtest.ordered").count() == 2


def test_every_role_that_orders_can_order_through_the_page(client, make_user, specimen, lab):
    chosen = {
        "client_services": lab.chem,
        "technologist": lab.hw,
        "supervisor": lab.cbc,  # outside the rule: needs a reason
        "admin": lab.bvdv,
    }
    for role, test in chosen.items():
        client.force_login(make_user(f"orders-{role}", role))
        outside = test in (lab.cbc, lab.bvdv)
        claim = drawn(client, specimen)
        data = order_data(
            claim,
            tests=[] if outside else [test],
            other=[test] if outside else [],
            reason="Synthetic reason" if outside else "",
        )
        assert client.post(order_url(specimen), data).status_code == 302, role
    assert set(OrderedTest.objects.values_list("ordered_by__username", flat=True)) == {
        f"orders-{role}" for role in chosen
    }


def test_ordering_outside_the_rule_with_a_reason_is_marked_and_kept(client, tech, specimen, lab):
    client.force_login(tech)
    claim = drawn(client, specimen)
    response = client.post(
        order_url(specimen),
        order_data(claim, other=[lab.bvdv], reason="Synthetic reason: herd screening alongside"),
    )
    assert response.status_code == 302
    order = OrderedTest.objects.get()
    assert order.outside_rule and order.outside_reason.startswith("Synthetic reason")
    event = AuditEvent.objects.get(action="orderedtest.ordered")
    assert event.after["outside_rule"] is True


def test_ordering_outside_the_rule_without_a_reason_says_so_and_keeps_what_was_typed(
    client, cs, specimen, lab
):
    client.force_login(cs)
    claim = drawn(client, specimen)
    response = client.post(
        order_url(specimen),
        order_data(claim, tests=[lab.hw], other=[lab.bvdv], priority="stat", by="laboratory"),
    )
    page = response.content.decode()
    assert response.status_code == 200
    assert "Say why it is ordered all the same" in page
    assert OrderedTest.objects.count() == 0
    # Everything typed is still there.
    assert is_checked(page, "priority", "stat") and is_checked(page, "requested_by", "laboratory")
    assert re.search(rf'name="tests" value="{lab.hw.pk}"[^>]*checked', page)
    assert selected_options(page) == {lab.bvdv.pk}
    # The page drawn again carries what it shows now, so saving with a reason goes ahead.
    again = {"shown": hidden(page, "shown"), "expected_revision": hidden(page, "expected_revision")}
    saved = client.post(
        order_url(specimen),
        order_data(
            again, tests=[lab.hw], other=[lab.bvdv], priority="stat", reason="Typed reason kept"
        ),
    )
    assert saved.status_code == 302
    assert OrderedTest.objects.count() == 2


def test_a_reason_with_only_inside_tests_is_refused_with_the_typing_kept(client, cs, specimen, lab):
    client.force_login(cs)
    claim = drawn(client, specimen)
    response = client.post(
        order_url(specimen), order_data(claim, tests=[lab.hw], reason="Typed but not needed")
    )
    page = response.content.decode()
    assert response.status_code == 200 and "Typed but not needed" in page
    assert "Every test chosen is offered" in page
    assert OrderedTest.objects.count() == 0


def test_choosing_no_test_is_a_form_error(client, cs, specimen):
    client.force_login(cs)
    response = client.post(order_url(specimen), order_data(drawn(client, specimen)))
    assert response.status_code == 200
    assert "Choose at least one test." in response.content.decode()


def test_a_test_ordered_meanwhile_is_refused_by_name(client, cs, tech, specimen, lab):
    client.force_login(cs)
    claim = drawn(client, specimen)
    place(tech, specimen, lab.hw)
    response = client.post(order_url(specimen), order_data(claim, tests=[lab.hw, lab.chem]))
    assert response.status_code == 200
    assert "Already ordered on this specimen: Heartworm antigen." in response.content.decode()
    assert OrderedTest.objects.count() == 1


def test_a_page_redrawn_after_an_error_shows_what_is_offered_and_what_was_chosen_only(
    client, cs, keeper, specimen, lab
):
    # Two retired tests: neither is offered. One is chosen on a page drawn before it was retired.
    client.force_login(cs)
    claim = drawn(client, specimen)
    for test in (lab.bvdv, lab.cbc):
        update_test(
            actor=keeper,
            test_id=test.pk,
            expected_revision=Test.objects.get(pk=test.pk).revision,
            reason="Retired for this test",
            is_active=False,
        )
    response = client.post(
        order_url(specimen),
        order_data(claim, tests=[lab.hw], other=[lab.bvdv], reason="Typed reason"),
    )
    page = response.content.decode()
    assert response.status_code == 200
    assert TEST_NOT_OFFERED.format(name="BVDV PCR") in page
    assert OrderedTest.objects.count() == 0
    assert offered_boxes(page) == {lab.chem.pk, lab.hw.pk}
    assert other_options(page) == {lab.bvdv.pk}  # the chosen one, not the other retired test
    assert selected_options(page) == {lab.bvdv.pk}
    # Drawn fresh it offers neither.
    fresh = client.get(order_url(specimen)).content.decode()
    assert other_options(fresh) == set()


def test_a_test_changed_in_the_catalog_since_the_page_was_drawn_is_refused_with_typing_kept(
    client, cs, keeper, specimen, lab
):
    client.force_login(cs)
    claim = drawn(client, specimen)
    add_component(actor=keeper, test_id=lab.hw.pk, code="TITRE", name="Titre", kind=ResultKind.TEXT)
    response = client.post(
        order_url(specimen), order_data(claim, tests=[lab.hw], priority="stat", by="laboratory")
    )
    page = response.content.decode()
    assert response.status_code == 200
    assert TEST_CHANGED.format(name="Heartworm antigen") in page
    assert is_checked(page, "priority", "stat")
    assert OrderedTest.objects.count() == 0
    # The page drawn again carries the new revision, so it can be saved.
    again = {"shown": hidden(page, "shown"), "expected_revision": hidden(page, "expected_revision")}
    assert client.post(order_url(specimen), order_data(again, tests=[lab.hw])).status_code == 302


@pytest.mark.parametrize("token", ["", "forged", "e30:1abc:def"])
def test_a_missing_or_forged_claim_saves_nothing(client, cs, specimen, lab, token):
    client.force_login(cs)
    claim = {**drawn(client, specimen), "shown": token}
    response = client.post(order_url(specimen), order_data(claim, tests=[lab.hw]))
    assert response.status_code == 200
    assert SHOWN_STALE in response.content.decode()
    assert OrderedTest.objects.count() == 0


def signed_claim(specimen, tests):
    """A claim signed as the form signs it, with the digest the form posts beside it."""
    claim = {"s": specimen.revision, "t": {str(pk): number for pk, number in tests.items()}}
    return {
        "shown": signing.dumps(claim, salt=SHOWN_SALT),
        "expected_revision": str(claim_digest(claim)),
    }


def test_a_claim_with_no_entry_for_the_chosen_test_saves_nothing(client, cs, specimen, lab):
    client.force_login(cs)
    claim = signed_claim(specimen, {lab.chem.pk: lab.chem.current_revision.number})
    response = client.post(order_url(specimen), order_data(claim, tests=[lab.hw]))
    page = response.content.decode()
    assert response.status_code == 200
    assert "Heartworm antigen was not offered on this page" in page and SHOWN_STALE in page
    assert OrderedTest.objects.count() == 0


def test_a_claim_signed_for_something_else_saves_nothing(client, cs, specimen, lab):
    client.force_login(cs)
    token = signing.dumps({str(lab.hw.pk): 1}, salt="some.other.salt")
    claim = {**drawn(client, specimen), "shown": token}
    response = client.post(order_url(specimen), order_data(claim, tests=[lab.hw]))
    assert SHOWN_STALE in response.content.decode()
    assert OrderedTest.objects.count() == 0


def test_a_claim_of_a_revision_other_than_the_current_one_is_refused(client, cs, specimen, lab):
    client.force_login(cs)
    old = lab.hw.current_revision.number - 1
    claim = signed_claim(specimen, {lab.hw.pk: old})
    response = client.post(order_url(specimen), order_data(claim, tests=[lab.hw]))
    assert TEST_CHANGED.format(name="Heartworm antigen") in response.content.decode()
    assert OrderedTest.objects.count() == 0


def test_a_stale_specimen_revision_is_refused_with_the_typing_kept(client, cs, specimen, lab):
    from accessions.specimens import correct_specimen

    client.force_login(cs)
    claim = drawn(client, specimen)
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason="Three tubes in the bag",
        containers=3,
    )
    response = client.post(order_url(specimen), order_data(claim, tests=[lab.hw], priority="stat"))
    page = response.content.decode()
    assert response.status_code == 200
    assert SPECIMEN_CHANGED in page
    assert is_checked(page, "priority", "stat")
    assert OrderedTest.objects.count() == 0
    # Drawn again it carries the new revision.
    again = {"shown": hidden(page, "shown"), "expected_revision": hidden(page, "expected_revision")}
    assert client.post(order_url(specimen), order_data(again, tests=[lab.hw])).status_code == 302


@pytest.mark.parametrize(
    "change",
    [
        {"tests": ["abc"]},
        {"tests": ["99999999999999999999"]},
        {"tests": ["0"]},
        {"other_tests": ["1.5"]},
        {"expected_revision": "abc"},
        {"expected_revision": ""},
        {"priority": "urgent"},
        {"requested_by": "nobody"},
        {"outside_reason": "x" * 2001},
    ],
)
def test_malformed_input_is_a_form_error_and_never_a_server_error(
    client, cs, specimen, lab, change
):
    client.force_login(cs)
    data = order_data(drawn(client, specimen), tests=[lab.hw])
    data.update(change)
    response = client.post(order_url(specimen), data)
    assert response.status_code == 200
    assert OrderedTest.objects.count() == 0


def test_a_specimen_that_is_not_accepted_takes_no_order(client, cs, accession, serum, leaked, lab):
    pending = add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=accession.subjects.first().pk,
        specimen_type=serum.pk,
        coolant_state="cold",
        type_shown="Serum",
    )
    rejected = accepted_specimen(
        cs,
        accession,
        serum,
        decision="rejected",
        rejection_reason=leaked.pk,
        reason_shown=leaked.label,
        rejection_note="Synthetic note: the tube leaked.",
    )
    client.force_login(cs)
    for blocked in (pending, rejected):
        response = client.get(order_url(blocked), follow=True)
        assert NOT_TESTABLE in response.content.decode(), blocked.code
        assert response.redirect_chain[-1][0] == reverse(
            "accessions:specimen-detail", args=[blocked.pk]
        )
        # A post, as from a page drawn while it was accepted, is refused by the service.
        data = {
            "tests": [str(lab.hw.pk)],
            "priority": "routine",
            "requested_by": "submitter",
            "expected_revision": str(blocked.revision),
            "shown": signing.dumps({str(lab.hw.pk): lab.hw.current_revision.number}, SHOWN_SALT),
        }
        response = client.post(order_url(blocked), data)
        assert response.status_code == 200
        assert "Tests are ordered only on an accepted specimen" in response.content.decode()
    assert OrderedTest.objects.count() == 0


def test_the_pages_offer_the_order_link_only_where_tests_can_be_ordered(
    client, make_user, cs, accession, specimen, serum, lab
):
    pending = add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=accession.subjects.first().pk,
        specimen_type=serum.pk,
        coolant_state="cold",
        type_shown="Serum",
    )
    for role in ORDERERS:
        client.force_login(make_user(f"o-{role}", role))
        page = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
        assert f'href="{order_url(specimen)}"' in page, role
        assert f'href="{order_url(pending)}"' not in page, role
        page = client.get(
            reverse("accessions:specimen-detail", args=[specimen.pk])
        ).content.decode()
        assert f'href="{order_url(specimen)}"' in page, role
        page = client.get(reverse("accessions:specimen-detail", args=[pending.pk])).content.decode()
        assert f'href="{order_url(pending)}"' not in page, role
    for role in NOT_ORDERERS:
        client.force_login(make_user(f"n-{role}", role))
        page = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
        assert f'href="{order_url(specimen)}"' not in page, role
        page = client.get(
            reverse("accessions:specimen-detail", args=[specimen.pk])
        ).content.decode()
        assert f'href="{order_url(specimen)}"' not in page, role
        assert "No tests ordered yet" in page, role


# --- A cancelled accession ----------------------------------------------------------------------


def test_a_cancelled_accession_offers_no_order_and_refuses_add_and_cancel(
    client, cs, accession, specimen, lab
):
    (order,) = place(cs, specimen, lab.hw)
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    client.force_login(cs)
    specimen_page = reverse("accessions:specimen-detail", args=[specimen.pk])
    record = reverse("accessions:order-detail", args=[order.pk])
    cancel_url = reverse("accessions:order-cancel", args=[order.pk])
    for method in (client.get, client.post):
        response = method(order_url(specimen), follow=True)
        assert CANCELLED_ACCESSION in response.content.decode()
        assert response.redirect_chain[-1][0] == specimen_page
        response = method(cancel_url, follow=True)
        assert CANCELLED_ACCESSION in response.content.decode()
        assert response.redirect_chain[-1][0] == record
    assert OrderedTest.objects.get().status == OrderStatus.ORDERED
    page = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
    assert f'href="{order_url(specimen)}"' not in page
    assert "Heartworm antigen" in page  # the orders are kept as they were
    page = client.get(specimen_page).content.decode()
    assert f'href="{order_url(specimen)}"' not in page
    page = client.get(record).content.decode()
    assert f'href="{cancel_url}"' not in page and CANCELLED_ACCESSION in page


def test_a_cancelled_accessions_orders_leave_the_worklists(client, cs, accession, specimen, lab):
    place(cs, specimen, lab.hw)
    client.force_login(cs)
    assert len(worklist_orders(client, lab.serology)) == 1
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    assert worklist_orders(client, lab.serology) == []


# --- Cancelling an order ------------------------------------------------------------------------


@pytest.fixture
def order(cs, specimen, lab):
    (order,) = place(cs, specimen, lab.hw)
    return order


def cancel_url_of(order):
    return reverse("accessions:order-cancel", args=[order.pk])


def test_cancelling_an_order_with_a_reason(client, sup, order, lab):
    client.force_login(sup)
    page = client.get(cancel_url_of(order)).content.decode()
    assert "Reason for cancelling" in page and "Heartworm antigen" in page
    response = client.post(
        cancel_url_of(order),
        {
            "reason": "Ordered twice by mistake",
            "expected_revision": hidden(page, "expected_revision"),
        },
        follow=True,
    )
    assert response.redirect_chain[-1][0] == reverse("accessions:order-detail", args=[order.pk])
    page = response.content.decode()
    assert "HW-AG on" in page and "cancelled." in page
    assert "Ordered twice by mistake" in page
    order.refresh_from_db()
    assert order.status == OrderStatus.CANCELLED and order.cancelled_by_id == sup.pk
    assert order.cancel_reason == "Ordered twice by mistake" and order.revision == 2
    assert "Order cancelled" in page  # the history keeps the entry with the reason
    assert f'href="{cancel_url_of(order)}"' not in page
    assert worklist_orders(client, lab.serology) == []


def test_cancelling_without_a_reason_is_refused_and_keeps_the_page(client, sup, order):
    client.force_login(sup)
    page = client.get(cancel_url_of(order)).content.decode()
    response = client.post(
        cancel_url_of(order),
        {"reason": "  ", "expected_revision": hidden(page, "expected_revision")},
    )
    assert response.status_code == 200
    assert "required" in response.content.decode().lower()
    order.refresh_from_db()
    assert order.status == OrderStatus.ORDERED


@pytest.mark.parametrize("revision", ["", "abc", "0"])
def test_a_bad_revision_on_the_cancel_form_is_refused(client, sup, order, revision):
    client.force_login(sup)
    response = client.post(cancel_url_of(order), {"reason": "Typed", "expected_revision": revision})
    assert response.status_code == 200
    order.refresh_from_db()
    assert order.status == OrderStatus.ORDERED


def test_cancelling_an_order_changed_meanwhile_says_so_and_keeps_the_typing(client, cs, sup, order):
    client.force_login(sup)
    page = client.get(cancel_url_of(order)).content.decode()
    cancel_order(actor=cs, order_id=order.pk, expected_revision=1, reason="Cancelled by the desk")
    response = client.post(
        cancel_url_of(order),
        {"reason": "Typed reason kept", "expected_revision": hidden(page, "expected_revision")},
    )
    page = response.content.decode()
    assert response.status_code == 200 and "Typed reason kept" in page
    assert ORDER_CHANGED in page
    assert OrderedTest.objects.get().cancel_reason == "Cancelled by the desk"


def test_an_order_already_cancelled_sends_the_person_to_its_page(client, cs, sup, order):
    cancel_order(actor=cs, order_id=order.pk, expected_revision=1, reason="Cancelled by the desk")
    client.force_login(sup)
    response = client.get(cancel_url_of(order), follow=True)
    assert response.redirect_chain[-1][0] == reverse("accessions:order-detail", args=[order.pk])
    assert ALREADY_CANCELLED in response.content.decode()
    # A post from a form drawn before is refused by the service with the typing kept.
    refused = client.post(cancel_url_of(order), {"reason": "Typed", "expected_revision": "2"})
    assert refused.status_code == 200
    assert ALREADY_CANCELLED in refused.content.decode()


def test_an_order_with_results_cannot_be_cancelled(client, sup, order):
    OrderedTest.objects.filter(pk=order.pk).update(status=OrderStatus.IN_PROGRESS)
    client.force_login(sup)
    response = client.get(cancel_url_of(order), follow=True)
    assert HAS_RESULTS in response.content.decode()
    page = client.get(reverse("accessions:order-detail", args=[order.pk])).content.decode()
    assert f'href="{cancel_url_of(order)}"' not in page
    refused = client.post(cancel_url_of(order), {"reason": "Typed", "expected_revision": "1"})
    assert HAS_RESULTS in refused.content.decode()
    assert OrderedTest.objects.get().status == OrderStatus.IN_PROGRESS


def test_the_cancel_link_is_offered_to_the_roles_that_cancel(client, make_user, order):
    detail = reverse("accessions:order-detail", args=[order.pk])
    for role in READERS:
        client.force_login(make_user(f"c-{role}", role))
        page = client.get(detail).content.decode()
        assert (f'href="{cancel_url_of(order)}"' in page) == (role in CANCELLERS), role


# --- An order's page ----------------------------------------------------------------------------


def test_the_order_page_shows_the_frozen_revision_and_the_lines_in_print_order(
    client, cs, keeper, specimen, lab
):
    (order,) = place(cs, specimen, lab.chem, priority="stat", requested_by="laboratory")
    ordered = order.test_revision.number
    add_component(
        actor=keeper, test_id=lab.chem.pk, code="TP", name="Total protein", kind=ResultKind.TEXT
    )
    assert Test.objects.get(pk=lab.chem.pk).current_revision.number > ordered
    client.force_login(cs)
    page = client.get(reverse("accessions:order-detail", args=[order.pk])).content.decode()
    assert f"Revision {ordered}" in page
    assert "Total protein" not in page  # added after the order: not on its revision
    assert page.index("Albumin") < page.index("Glucose")  # print order, not the order added
    assert "mmol/L" in page and "1 decimal place" in page
    assert "Chemistry" in page and "The laboratory" in page and "STAT" in page
    assert specimen.code in page and "Rex" in page
    assert "The catalog did not offer this test for" not in page
    assert "Test ordered" in page and f"revision {ordered}, on {specimen.code}: STAT." in page


def test_the_order_page_shows_the_outside_the_rule_notice_and_the_reason(
    client, tech, specimen, lab
):
    (order,) = place(tech, specimen, lab.bvdv, outside_reason="Synthetic herd screening reason")
    client.force_login(tech)
    page = client.get(reverse("accessions:order-detail", args=[order.pk])).content.decode()
    assert "The catalog did not offer this test for the recorded species" in page
    assert "Reason given: Synthetic herd screening reason" in page
    assert "Outside the catalog" in page
    assert "Outside the catalog&#x27;s rule: Synthetic herd screening reason" in page  # history


def test_the_order_page_of_a_cancelled_order_says_who_and_why(client, cs, sup, specimen, lab):
    (order,) = place(cs, specimen, lab.hw)
    cancel_order(actor=sup, order_id=order.pk, expected_revision=1, reason="Duplicate request")
    client.force_login(cs)
    page = client.get(reverse("accessions:order-detail", args=[order.pk])).content.decode()
    assert "Cancelled by sup" in page and "Duplicate request" in page
    assert page.count("Order cancelled") >= 1 and "Test ordered" in page
    assert page.index("Order cancelled") < page.index("Test ordered")  # newest first


def test_the_order_page_counts_the_days_since_the_laboratory_day_of_receipt(
    client, cs, receive, rex, serum, lab
):
    accession = receive_days_ago(receive, rex, 4)
    specimen = accepted_specimen(cs, accession, serum)
    (order,) = place(cs, specimen, lab.hw)
    expected = (
        timezone.now().astimezone(laboratory_zone()).date()
        - accession.received_at.astimezone(laboratory_zone()).date()
    ).days
    client.force_login(cs)
    response = client.get(reverse("accessions:order-detail", args=[order.pk]))
    assert response.context["days_waiting"] == expected
    assert f"({expected} days ago)" in response.content.decode()


# --- The accession's history --------------------------------------------------------------------


def test_the_accession_history_shows_a_status_that_followed_its_orders(
    client, cs, accession, specimen, order
):
    OrderedTest.objects.filter(pk=order.pk).update(status=OrderStatus.IN_PROGRESS)
    with transaction.atomic():
        locked = Accession.objects.select_for_update().get(pk=accession.pk)
        status = follow_orders(locked, actor=cs, cause="Entered results for HW-AG")
    assert status == Status.IN_PROGRESS
    client.force_login(cs)
    page = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
    assert "Status followed its orders" in page
    assert "Entered results for HW-AG" in page
    history = page[page.index("Status followed its orders") :]
    assert "Received" in history and "In progress" in history
    # The entry is the accession's own: its order, and the accession's status, agree.
    assert (
        AuditEvent.objects.filter(
            action="accession.status_followed", object_id=str(accession.pk)
        ).count()
        == 1
    )


# --- The accession's and the specimen's Orders panels -------------------------------------------


def test_the_orders_panels_list_every_order_cancelled_ones_too(
    client, cs, accession, specimen, serum, lab
):
    other_specimen = accepted_specimen(cs, accession, serum)
    (kept,) = place(cs, specimen, lab.hw)
    (gone,) = place(cs, specimen, lab.chem)
    cancel_order(actor=cs, order_id=gone.pk, expected_revision=1, reason="Not needed")
    place(cs, other_specimen, lab.bvdv, outside_reason="Synthetic reason")
    client.force_login(cs)
    page = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
    panel = page[page.index('id="orders-heading"') :]
    for text in (
        "Heartworm antigen",
        "Chemistry panel",
        "BVDV PCR",
        "Cancelled",
        other_specimen.code,
    ):
        assert text in panel, text
    assert "Outside the catalog" in panel
    assert f'href="{reverse("accessions:order-detail", args=[kept.pk])}"' in panel
    own = client.get(reverse("accessions:specimen-detail", args=[specimen.pk])).content.decode()
    own = own[own.index('id="orders-heading"') :]
    assert "Heartworm antigen" in own and "Chemistry panel" in own
    assert "BVDV PCR" not in own


# --- The worklists ------------------------------------------------------------------------------


def row_of(page, text):
    return next(row for row in re.findall(r"<tr>.*?</tr>", page, re.S) if text in row)


def cells(row):
    return [
        re.sub(r"<[^>]+>|\s+", " ", cell).strip()
        for cell in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)
    ]


def test_the_index_counts_each_sections_open_and_stat_orders(
    client, cs, receive, rex, serum, accession, specimen, lab
):
    place(cs, specimen, lab.hw, priority="stat")  # serology, STAT
    place(cs, specimen, lab.chem)  # chemistry
    second = accepted_specimen(cs, receive(animals=[rex]), serum)
    place(cs, second, lab.hw)  # serology
    (cancelled,) = place(cs, second, lab.chem, priority="stat")
    cancel_order(actor=cs, order_id=cancelled.pk, expected_revision=1, reason="Not needed")
    third = receive(animals=[rex])
    on_third = accepted_specimen(cs, third, serum)
    place(cs, on_third, lab.hw, priority="stat")
    cancel_accession(actor=cs, accession_id=third.pk, expected_revision=1, reason="Twice")
    resulted = accepted_specimen(cs, accession, serum)
    (progress,) = place(cs, resulted, lab.hw)
    OrderedTest.objects.filter(pk=progress.pk).update(status=OrderStatus.IN_PROGRESS)
    client.force_login(cs)
    page = client.get(reverse("accessions:worklists")).content.decode()
    # Serology: the STAT and routine HW-AG, and the one in progress; the cancelled accession's
    # order is not counted. Chemistry: one open (the cancelled STAT is not counted).
    assert cells(row_of(page, "Serology"))[1:] == ["3", "1"]
    assert cells(row_of(page, "Chemistry"))[1:] == ["1", "0"]
    assert f'href="{reverse("accessions:worklist", args=[lab.serology.pk])}"' in page


def test_a_retired_section_with_open_orders_is_listed_as_retired(client, cs, keeper, specimen, lab):
    from catalog.services import update_section

    place(cs, specimen, lab.hw)
    update_section(
        actor=keeper,
        section_id=lab.serology.pk,
        expected_revision=lab.serology.revision,
        reason="Retired",
        is_active=False,
    )
    client.force_login(cs)
    page = client.get(reverse("accessions:worklists")).content.decode()
    assert "(retired)" in row_of(page, "Serology")
    assert cells(row_of(page, "Serology"))[1] == "1"


def test_the_index_with_no_orders_lists_the_sections_at_zero(client, cs, lab):
    client.force_login(cs)
    page = client.get(reverse("accessions:worklists")).content.decode()
    assert cells(row_of(page, "Serology"))[1:] == ["0", "0"]
    assert cells(row_of(page, "Chemistry"))[1:] == ["0", "0"]


@pytest.fixture
def queue(cs, receive, rex, serum, lab):
    """Three open serology orders: an old routine one, a newer routine one, and the newest, STAT."""
    placed = {}
    for name, days, priority in (("old", 5, "routine"), ("mid", 2, "routine"), ("new", 0, "stat")):
        accession = receive_days_ago(receive, rex, days) if days else receive(animals=[rex])
        specimen = accepted_specimen(cs, accession, serum)
        (placed[name],) = place(cs, specimen, lab.hw, priority=priority)
    return placed


def test_a_worklist_puts_stat_first_and_then_the_oldest_received(client, cs, lab, queue):
    client.force_login(cs)
    assert worklist_orders(client, lab.serology) == [queue["new"], queue["old"], queue["mid"]]
    # Another section's tests are not here.
    assert worklist_orders(client, lab.chemistry) == []


def test_a_worklist_sorts_by_a_column_and_ignores_an_unknown_sort(client, cs, lab, queue):
    client.force_login(cs)
    assert worklist_orders(client, lab.serology, sort="received") == [
        queue["old"],
        queue["mid"],
        queue["new"],
    ]
    by_number = worklist_orders(client, lab.serology, sort="accession")
    numbers = [order.accession.number for order in by_number]
    assert numbers == sorted(numbers)
    # An unknown sort is not a server error: every order is still listed (in the order the person
    # last chose, which the list remembers).
    assert set(worklist_orders(client, lab.serology, sort="nonsense")) == set(queue.values())


def test_a_worklist_shows_each_rows_days_since_receipt_in_the_laboratory_day(
    client, cs, lab, queue
):
    client.force_login(cs)
    page = client.get(worklist_url(lab.serology)).content.decode()
    zone = laboratory_zone()
    today = timezone.now().astimezone(zone).date()
    for order in queue.values():
        days = (today - order.accession.received_at.astimezone(zone).date()).days
        assert cells(row_of(page, order.accession.number))[5] == str(days)
    assert [o.days_waiting for o in worklist_orders(client, lab.serology)][1:] == [
        (today - queue[name].accession.received_at.astimezone(zone).date()).days
        for name in ("old", "mid")
    ]


def test_a_worklist_row_names_the_accession_animal_specimen_test_and_status(client, cs, lab, queue):
    client.force_login(cs)
    page = client.get(worklist_url(lab.serology)).content.decode()
    order = queue["new"]
    row = cells(row_of(page, order.accession.number))
    assert row[0] == order.accession.number
    assert "Rex" in row[1] and "Dog" in row[1]
    assert order.specimen.code in row[2] and "Serum" in row[2]
    assert "Heartworm antigen" in row[3] and "HW-AG" in row[3]
    assert row[4] == "STAT" and row[6] == "Ordered"
    assert f'href="{reverse("accessions:order-detail", args=[order.pk])}"' in page


def test_the_priority_filter_keeps_only_stat_orders(client, cs, lab, queue):
    client.force_login(cs)
    assert worklist_orders(client, lab.serology, priority="stat") == [queue["new"]]
    assert worklist_orders(client, lab.serology, priority="routine") == [queue["old"], queue["mid"]]


def test_the_outside_filter_keeps_only_orders_outside_the_rule(client, cs, specimen, lab, queue):
    (outside,) = place(cs, specimen, lab.bvdv, outside_reason="Synthetic reason")
    client.force_login(cs)
    assert worklist_orders(client, lab.serology, outside="yes") == [outside]
    assert outside in worklist_orders(client, lab.serology)
    assert len(worklist_orders(client, lab.serology)) == 4
    page = client.get(worklist_url(lab.serology)).content.decode()
    assert "Outside the catalog" in row_of(page, outside.specimen.code)


def test_the_search_finds_by_accession_specimen_animal_and_test(client, cs, lab, queue):
    client.force_login(cs)
    new = queue["new"]
    assert worklist_orders(client, lab.serology, q=new.accession.number) == [new]
    assert worklist_orders(client, lab.serology, q=new.specimen.code) == [new]
    assert worklist_orders(client, lab.serology, q="hw-ag") == [new, queue["old"], queue["mid"]]
    assert worklist_orders(client, lab.serology, q="heartworm") == [
        new,
        queue["old"],
        queue["mid"],
    ]
    assert len(worklist_orders(client, lab.serology, q="rex")) == 3
    assert worklist_orders(client, lab.serology, q="AN-000901") == [
        new,
        queue["old"],
        queue["mid"],
    ]
    assert worklist_orders(client, lab.serology, q="nothing-like-this") == []
    page = client.get(worklist_url(lab.serology, q="nothing-like-this")).content.decode()
    assert "No open orders match these filters" in page


def test_an_invalid_filter_shows_no_orders_rather_than_all(client, cs, lab, queue):
    client.force_login(cs)
    for query in ({"priority": "bogus"}, {"outside": "maybe"}):
        response = client.get(worklist_url(lab.serology, **query))
        assert response.status_code == 200
        assert list(response.context["page_obj"]) == []


def test_an_empty_worklist_says_nothing_to_work(client, cs, lab):
    client.force_login(cs)
    page = client.get(worklist_url(lab.chemistry)).content.decode()
    assert "Nothing to work" in page


def test_orders_leave_the_worklist_when_cancelled_and_stay_when_in_progress(client, cs, lab, queue):
    client.force_login(cs)
    cancel_order(actor=cs, order_id=queue["old"].pk, expected_revision=1, reason="Not needed")
    OrderedTest.objects.filter(pk=queue["mid"].pk).update(status=OrderStatus.IN_PROGRESS)
    assert worklist_orders(client, lab.serology) == [queue["new"], queue["mid"]]
    OrderedTest.objects.filter(pk=queue["mid"].pk).update(status=OrderStatus.COMPLETE)
    assert worklist_orders(client, lab.serology) == [queue["new"]]


def queries(client, url):
    with CaptureQueriesContext(connection) as captured:
        assert client.get(url).status_code == 200
    return len(captured)


def test_the_worklist_reads_a_fixed_number_of_queries(
    client, cs, receive, rex, serum, lab, django_assert_max_num_queries
):
    first = accepted_specimen(cs, receive(animals=[rex]), serum)
    place(cs, first, lab.hw, lab.chem)
    client.force_login(cs)
    url = worklist_url(lab.serology)
    client.get(url)
    with django_assert_max_num_queries(25):
        one = queries(client, url)
    for _ in range(6):
        more = accepted_specimen(cs, receive(animals=[rex]), serum)
        place(cs, more, lab.hw, lab.chem)
    assert len(worklist_orders(client, lab.serology)) == 7
    assert queries(client, url) == one
    assert queries(client, reverse("accessions:worklists")) == queries(
        client, reverse("accessions:worklists")
    )


def test_the_accession_page_reads_a_fixed_number_of_queries_as_orders_grow(
    client, cs, accession, specimen, serum, lab
):
    place(cs, specimen, lab.hw)
    client.force_login(cs)
    url = reverse("accessions:detail", args=[accession.pk])
    client.get(url)
    one = queries(client, url)
    place(cs, specimen, lab.chem)
    for _ in range(3):
        more = accepted_specimen(cs, accession, serum)
        place(cs, more, lab.hw, lab.chem)
    assert queries(client, url) == one


# --- Forms ----------------------------------------------------------------------------------------


def test_the_order_form_offers_the_specimens_tests_and_keeps_the_chosen_one_after_retirement(
    keeper, specimen, lab
):
    form = OrderTestsForm(specimen=specimen)
    form.offer(specimen)
    assert set(form.fields["tests"].queryset) == {lab.chem, lab.hw}
    assert set(form.fields["other_tests"].queryset) == {lab.bvdv, lab.cbc}
    claim = signing.loads(form.claim_token, salt=SHOWN_SALT)
    assert form.initial["expected_revision"] == claim_digest(claim)
    update_test(
        actor=keeper,
        test_id=lab.cbc.pk,
        expected_revision=Test.objects.get(pk=lab.cbc.pk).revision,
        reason="Retired",
        is_active=False,
    )
    posted = QueryDict(mutable=True)
    posted.setlist("other_tests", [str(lab.cbc.pk)])
    bound = OrderTestsForm(posted, specimen=specimen)
    bound.offer(specimen)
    assert lab.cbc.pk in {pk for pk, _label in bound.fields["other_tests"].widget.choices if pk}


def test_the_order_form_lists_codes_already_ordered(cs, specimen, lab):
    place(cs, specimen, lab.hw, lab.chem)
    form = OrderTestsForm(specimen=specimen)
    form.offer(specimen)
    assert form.ordered_codes() == ["CHEM", "HW-AG"]


def test_the_worklist_filter_accepts_known_choices_only():
    assert WorklistFilter({"priority": "stat", "outside": "yes"}).is_valid()
    assert WorklistFilter({}).is_valid()
    assert not WorklistFilter({"priority": "rush"}).is_valid()
    assert not WorklistFilter({"outside": "no"}).is_valid()
