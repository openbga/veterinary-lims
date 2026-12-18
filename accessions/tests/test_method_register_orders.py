"""Method approvals on individual orders, panels and orders made before the register."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from queue import Queue

import pytest
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

from accessions.order_models import OrderedTest
from accessions.orders import TEST_CHANGED
from catalog.models import TestRevision
from catalog.panels import create_panel
from catalog.tests import method_helpers as methods
from catalog.tests.test_unapply_race import waiting_on_a_lock

from . import test_order_views as individual
from . import test_review_panels_page as panels
from .order_fixtures import cancel, place, shown
from .test_order_panels import order_from, panel_events, refusal, rename_test, world

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db

REASON = "Outside the ordinary selection for this synthetic order."


def panel_of(sup, *tests):
    return create_panel(actor=sup, code="CHECK", name="Synthetic panel", tests=list(tests))


def draft(sup, test):
    method = methods.record(sup, test, name="Synthetic method", procedure_ref="DOCUMENT-1")
    methods.add_evidence(sup, method, title="Synthetic evidence", statement="Synthetic record.")
    return method


@pytest.mark.parametrize("outside", [False, True])
@pytest.mark.parametrize(
    "state, message",
    [
        ("none", "none has been recorded"),
        ("draft", "in development"),
        ("retired", "was retired"),
    ],
)
def test_every_selected_test_needs_approval_even_with_an_override_or_an_old_setting(
    settings, sup, cs, make_test, specimen, chem, clinpath, serum, edta, outside, state, message
):
    test = make_test(
        "SECOND", "Synthetic test", clinpath, [], [edta if outside else serum], approved=False
    )
    if state == "draft":
        draft(sup, test)
    if state == "retired":
        methods.approve_for_orders(sup, test)
        methods.retire(sup, test.current_revision.method)
    panel = panel_of(sup, chem, test)
    reason = REASON if outside else ""
    for legacy in (False, True):
        settings.ORDER_TESTS_WITHOUT_METHOD = legacy
        for call in (
            lambda: place(cs, specimen, test, outside_reason=reason),
            lambda: place(cs, specimen, chem, test, outside_reason=reason),
            lambda: order_from(cs, specimen, panel, outside_reason=reason),
        ):
            errors = refusal(call).value.message_dict["tests"]
            assert len(errors) == 1 and test.name in errors[0] and message in errors[0]


def test_the_forms_explain_the_refusal_and_keep_the_reason(
    client, sup, cs, make_test, specimen, chem, clinpath, edta
):
    test = make_test("SECOND", "Synthetic test", clinpath, [], [edta], approved=False)
    panel = panel_of(sup, chem, test)
    client.force_login(cs)
    url = individual.order_url(specimen)
    assert "Needs an approved method" in client.get(url).content.decode()
    assert "none has been recorded" in client.get(panels.url_of(specimen)).content.decode()
    before = world()
    data = individual.order_data(
        individual.drawn(client, specimen), tests=[chem], other=[test], reason=REASON
    )
    for response in (
        client.post(url, data),
        panels.post(client, specimen, panels.drawn(client, specimen), panel, outside_reason=REASON),
    ):
        assert response.status_code == 200
        page = response.content.decode()
        assert "none has been recorded" in page and REASON in page
        assert response.context["form"].errors
    assert world() == before


@pytest.mark.parametrize("replace", [False, True])
def test_a_displayed_approval_cannot_be_silently_substituted_or_retired(
    cs, sup, make_user, specimen, chem, titre, replace
):
    panel = panel_of(sup, chem, titre)
    claim = shown(chem, titre)
    first = chem.current_revision.method
    if replace:
        methods.approve(make_user("new-reader", "pathologist"), draft(sup, chem), replaces=first.pk)
    else:
        methods.retire(sup, first)
    for call in (
        lambda: place(cs, specimen, chem, titre, revisions_shown=claim),
        lambda: order_from(cs, specimen, panel, revisions_shown=claim),
    ):
        message = TEST_CHANGED.format(name=chem.name) if replace else "was retired"
        assert message in refusal(call).value.message_dict["tests"][0]


@pytest.mark.parametrize("earlier_day", [True, False], ids=["future", "wrong-revision"])
def test_approval_must_be_in_force_today_and_match_the_current_revision(
    cs, sup, make_user, specimen, chem, titre, earlier_day, monkeypatch
):
    panel = panel_of(sup, chem, titre)
    original = chem.current_revision.method
    if earlier_day:
        day = original.approved_on - timedelta(days=1)
        monkeypatch.setattr("catalog.methods.today", lambda: day)
        message = "is approved from"
    else:
        methods.approve(
            make_user("new-reader", "pathologist"), draft(sup, chem), replaces=original.pk
        )
        chem.refresh_from_db()
        # A historical import can reference an older method of the right test.
        current = chem.current_revision
        chem.current_revision = TestRevision.objects.create(
            test=chem,
            number=current.number + 1,
            method=original,
            content=current.content,
            created_by=sup,
            reason="Synthetic import",
        )
        chem.save(update_fields=["current_revision"])
        message = "does not name its approved method"
    for call in (
        lambda: place(cs, specimen, chem),
        lambda: order_from(cs, specimen, panel),
    ):
        assert message in str(refusal(call).value)


@pytest.mark.parametrize("panel", [False, True])
def test_an_order_keeps_the_exact_method_after_replacement_and_a_test_edit(
    client, cs, sup, make_user, clinic, specimen, chem, titre, panel
):
    if panel:
        orders = order_from(cs, specimen, panel_of(sup, chem, titre))
        assert len(orders) == 2
    else:
        orders = place(cs, specimen, chem)
    for order in orders:
        assert order.test_revision.method.is_approved
        event = panel_events(order).get(action="orderedtest.ordered")
        assert event.actor == cs and event.after["test_revision"] == order.test_revision.number
    order = next(one for one in orders if one.test_id == chem.pk)
    initial = order.test_revision.method
    replacement = methods.approve(
        make_user("new-reader", "pathologist"), draft(sup, chem), replaces=initial.pk
    )
    rename_test(sup, chem, "New synthetic name")
    initial.refresh_from_db()
    assert initial.is_retired
    order.refresh_from_db()
    assert order.test_revision.method == initial
    assert order.test.current_revision.method == replacement
    url = reverse("accessions:order-detail", args=[order.pk])
    first_link = reverse("catalog:method-detail", args=[initial.pk])
    client.force_login(cs)
    page = client.get(url).content.decode()
    assert first_link in page and initial.label in page
    assert reverse("catalog:method-detail", args=[replacement.pk]) not in page
    assert client.get(first_link).status_code == 200
    for other in (make_user("no-role"), make_user("portal", client=clinic)):
        client.force_login(other)
        for path in (url, first_link):
            assert client.get(path).status_code in (403, 404)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("panel", [False, True])
@pytest.mark.parametrize("ordering_first", [False, True])
def test_retirement_and_ordering_are_serialized(
    cs, sup, specimen, chem, titre, panel, ordering_first
):
    method = chem.current_revision.method
    group = panel_of(sup, chem, titre)
    claim = shown(chem, titre)

    def order():
        if panel:
            return order_from(cs, specimen, group, revisions_shown=claim)
        return place(cs, specimen, chem, revisions_shown=claim)

    def retire():
        return methods.retire(sup, method)

    first, second = (order, retire) if ordering_first else (retire, order)
    pid = Queue()

    def concurrent():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pid.put(cursor.fetchone()[0])
        return second()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            first()
            after_first = world()
            future = methods.other_thread(pool, concurrent)
            assert waiting_on_a_lock(pid.get(timeout=30), seconds=30)
        if ordering_first:
            assert future.result(30).is_retired
            assert OrderedTest.objects.count() == (2 if panel else 1)
            assert OrderedTest.objects.get(test=chem).test_revision.method == method
        else:
            with pytest.raises(ValidationError, match="was retired"):
                future.result(30)
            assert world() == after_first and not OrderedTest.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_an_order_from_before_the_register_keeps_its_revision_without_an_inferred_method(
    client, sup, cs, make_test, clinpath, serum, specimen, settings
):
    test = make_test("OLD", "Synthetic test", clinpath, [], [serum], approved=False)
    revision_id = test.current_revision_id
    try:
        MigrationExecutor(connection).migrate([("catalog", "0020_susceptibility")])
        # The earlier schema has no column for a method. Write an order as that release did.
        prior = OrderedTest.objects.create(
            accession_id=specimen.accession_id,
            specimen=specimen,
            test=test,
            test_revision_id=revision_id,
            ordered_by=cs,
        )
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
    settings.ORDER_TESTS_WITHOUT_METHOD = True
    cancel(sup, prior)
    assert "none has been recorded" in str(refusal(lambda: place(cs, specimen, test)).value)
    methods.approve_for_orders(sup, test)
    (new,) = place(cs, specimen, test)
    assert new.test_revision.method.is_approved and new.test_revision_id != revision_id
    prior.refresh_from_db()
    assert prior.test_revision.method_id is None and prior.test_revision_id == revision_id
    client.force_login(cs)
    page = client.get(reverse("accessions:order-detail", args=[prior.pk])).content.decode()
    assert "No method recorded" in page
    assert reverse("catalog:method-detail", args=[new.test_revision.method_id]) not in page


def test_a_panel_explains_when_an_active_test_loses_approval(
    client, cs, sup, chem, titre, make_user
):
    panel = panel_of(sup, chem, titre)
    url = reverse("catalog:panel-detail", args=[panel.pk])
    client.force_login(cs)

    def visible():
        response = client.get(url)
        assert response.status_code == 200
        return response.content.decode().split("<template data-vr-documentation-source>")[0]

    assert "Takes no new order" not in visible()
    methods.retire(sup, chem.current_revision.method)
    page = visible()
    assert page.count("Takes no new order") == 1
    assert "was retired" in page and "The whole panel is refused" in page
    assert "removed or reactivated" not in page
    next_method = draft(sup, chem)
    assert "in development and not approved yet" in visible()
    methods.approve(make_user("new-reader", "pathologist"), next_method)
    assert "Takes no new order" not in visible()
