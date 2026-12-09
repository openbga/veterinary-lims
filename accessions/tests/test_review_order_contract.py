"""Independent contracts for the order workflow at da8e5f1."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse

from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.order_selectors import open_orders, section_worklist
from accessions.orders import cancel_order, follow_orders, order_tests
from accessions.services import cancel_accession, correct_accession
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_views import drawn, hidden, order_data, order_url
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("operation", ["order", "cancel"])
def test_form_keeps_typing_when_accession_is_cancelled(
    client, cs, sup, accession, specimen, chem, cow_pcr, operation
):
    client.force_login(cs)
    note = "The submitting clinic called about the original tube."
    if operation == "order":
        url = order_url(specimen)
        data = order_data(drawn(client, specimen), other=[cow_pcr], reason=note)
    else:
        (order,) = place(cs, specimen, chem)
        url = reverse("accessions:order-cancel", args=[order.pk])
        page = client.get(url).content.decode()
        data = {"expected_revision": hidden(page, "expected_revision"), "reason": note}

    cancel_accession(
        actor=sup,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Duplicate accession",
    )
    response = client.post(url, data, follow=True)
    assert not OrderedTest.objects.filter(test=cow_pcr).exists()
    assert not OrderedTest.objects.filter(status="cancelled").exists()
    # Ruled (O-04): nothing can be saved on a cancelled accession, so the request is answered with
    # the cancellation notice, as on the accession's and the specimens' pages.
    assert "This accession is cancelled" in response.content.decode(), response.redirect_chain


@pytest.mark.parametrize("selection", [None, 7, True])
def test_invalid_test_collection_is_a_service_validation_error(cs, specimen, selection):
    with pytest.raises(ValidationError):
        order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=selection,
            revisions_shown={},
        )


@pytest.mark.parametrize("statement", ["merge", "upsert"])
def test_alternative_write_paths_preserve_order_identity(cs, specimen, chem, titre, statement):
    (order,) = place(cs, specimen, chem)
    if statement == "merge":
        sql = """
            MERGE INTO accessions_orderedtest AS target
            USING (SELECT %s::bigint AS id) AS source ON target.id = source.id
            WHEN MATCHED THEN UPDATE SET test_id = %s
        """
    else:
        sql = """
            INSERT INTO accessions_orderedtest SELECT o.* FROM accessions_orderedtest AS o
            WHERE o.id = %s ON CONFLICT (id) DO UPDATE SET test_id = %s
        """
    with pytest.raises(IntegrityError, match="keeps what was ordered"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql, [order.pk, titre.pk])
    order.refresh_from_db()
    assert order.test_revision.test_id == order.test_id == chem.pk


def test_accession_correction_uses_revision_after_first_result(cs, accession, specimen, chem):
    (order,) = place(cs, specimen, chem)
    with transaction.atomic():
        current = Accession.objects.select_for_update().get(pk=accession.pk)
        OrderedTest.objects.filter(pk=order.pk).update(status="complete")
        follow_orders(current, actor=cs, cause="Synthetic result completed")
        follow_orders(current, actor=cs, cause="Rechecked")
    assert AuditEvent.objects.filter(action="accession.status_followed").count() == 1
    with pytest.raises(ValidationError):
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Corrected urgency",
            priority="stat",
        )
    assert current.revision == accession.revision + 1
    corrected = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=current.revision,
        reason="Corrected urgency",
        priority="stat",
    )
    assert corrected.status == "in_progress"
    with pytest.raises(ValidationError):
        cancel_order(
            actor=cs, order_id=order.pk, expected_revision=order.revision, reason="Withdrawn"
        )
    assert not open_orders().exists()


def test_new_order_after_section_retires(cs, specimen, chem, clinpath):
    """Characterize the unresolved policy for an active test in a retired section."""
    # Ruled (Q-01): a retired section takes no new work. An open order placed before stays on its
    # worklist; a new order of a test of the retired section is refused with a message.
    (order,) = place(cs, specimen, chem)
    clinpath.is_active = False
    clinpath.save(update_fields=["is_active"])
    assert list(section_worklist(clinpath)) == [order]
    cancel_order(actor=cs, order_id=order.pk, expected_revision=order.revision, reason="Reorder")
    with pytest.raises(ValidationError, match="retired section"):
        place(cs, specimen, chem)


def test_posted_accession_and_specimen_fields_do_not_move_the_order(
    client, cs, receive, rex, add, specimen, chem
):
    other = receive(animals=[rex])
    other_specimen = add(accession_id=other.pk, subject=other.subjects.get(), decision="accepted")
    client.force_login(cs)
    data = order_data(
        drawn(client, specimen),
        tests=[chem, chem],
        accession=other.pk,
        specimen=other_specimen.pk,
        status="reviewed",
    )
    response = client.post(order_url(specimen), data)
    assert response.status_code == 302
    stored = OrderedTest.objects.get()
    assert (stored.specimen_id, stored.accession_id, stored.status) == (
        specimen.pk,
        specimen.accession_id,
        "ordered",
    )


def restore_order_form(client, cs, specimen, selected, while_signed_out):
    from hashlib import sha256

    from django.utils import timezone

    from accounts import kept
    from accounts.models import AccountSession

    client.force_login(cs)
    url = order_url(specimen)
    response = client.get(url)
    token = hidden(response.content.decode(), kept.FIELD)
    browser = sha256(client.cookies[kept.BROWSER_COOKIE].value.encode()).hexdigest()
    session = response.wsgi_request.account_session
    AccountSession.objects.filter(pk=session.id).update(
        ending=AccountSession.Ending.INACTIVITY, ended_at=timezone.now()
    )
    assert kept.keep(token, selected, browser)
    while_signed_out()
    client.force_login(cs)
    return client.get(url).content.decode()


def test_draft_restores_outside_tests_that_are_still_available(client, cs, specimen, cow_pcr):
    from accessions.tests.test_order_views import selected_options

    selected = {"other_tests": [str(cow_pcr.pk)], "outside_reason": "Additional assay requested."}
    restored = restore_order_form(client, cs, specimen, selected, lambda: None)
    assert selected["outside_reason"] in restored
    assert selected_options(restored) == {cow_pcr.pk}


@pytest.mark.parametrize("change", ["specimen", "catalog"])
def test_recovered_order_selection_checks_the_original_revision(
    client, cs, sup, specimen, chem, cow_pcr, change
):
    from accessions.specimens import correct_specimen
    from accessions.tests.test_order_views import is_checked
    from catalog.lab_tests import update_test

    def revise():
        if change == "specimen":
            correct_specimen(
                actor=sup,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                reason="Tube count checked",
                containers=3,
            )
        else:
            update_test(
                actor=sup,
                test_id=chem.pk,
                expected_revision=chem.revision,
                reason="Revised assay",
                name="Revised chemistry panel",
            )

    note = "Referral section requested the additional assay."
    selected = {
        "tests": [str(chem.pk)],
        "other_tests": [str(cow_pcr.pk)],
        "outside_reason": note,
        "priority": "routine",
        "requested_by": "submitter",
    }
    restored = restore_order_form(client, cs, specimen, selected, revise)
    assert note in restored and is_checked(restored, "tests", chem.pk)
    # Leave the restored Chemistry selection intact. Re-select the additional test, which
    # the original request also called for, if the outside list lost its selection.
    claim = {name: hidden(restored, name) for name in ("expected_revision", "shown")}
    client.post(order_url(specimen), order_data(claim, tests=[chem], other=[cow_pcr], reason=note))
    assert not OrderedTest.objects.exists(), (
        "Restored choices saved after the source revision changed"
    )


@pytest.mark.parametrize("operation", ["order", "cancel"])
def test_audit_failure_rolls_back_the_whole_order_change(
    cs, specimen, chem, titre, monkeypatch, operation
):
    from accessions import orders

    if operation == "cancel":
        (original,) = place(cs, specimen, chem)
    record = orders.record_event
    calls = []

    def unavailable(**kwargs):
        calls.append(kwargs["action"])
        if operation == "cancel" or len(calls) == 2:
            raise RuntimeError("Synthetic unavailable audit store")
        return record(**kwargs)

    monkeypatch.setattr(orders, "record_event", unavailable)
    with pytest.raises(RuntimeError, match="unavailable audit"):
        if operation == "order":
            place(cs, specimen, chem, titre)
        else:
            cancel_order(
                actor=cs,
                order_id=original.pk,
                expected_revision=original.revision,
                reason="Withdrawal",
            )
    if operation == "order":
        assert not OrderedTest.objects.exists()
        assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()
    else:
        original.refresh_from_db()
        assert original.status == "ordered" and original.revision == 1
        assert not AuditEvent.objects.filter(action="orderedtest.cancelled").exists()


def test_order_reasons_stay_out_of_request_logs(client, cs, specimen, cow_pcr, caplog):
    import logging

    caplog.set_level(logging.INFO)
    client.force_login(cs)
    order_note = "Independent review specimen request."
    cancel_note = "Independent review withdrawal."
    assert (
        client.post(
            order_url(specimen),
            order_data(drawn(client, specimen), other=[cow_pcr], reason=order_note),
        ).status_code
        == 302
    )
    order = OrderedTest.objects.get()
    url = reverse("accessions:order-cancel", args=[order.pk])
    assert (
        client.post(url, {"expected_revision": order.revision, "reason": cancel_note}).status_code
        == 302
    )
    assert client.get(reverse("accessions:order-detail", args=[order.pk])).status_code == 200
    assert "method=POST" in caplog.text
    assert order_note not in caplog.text and cancel_note not in caplog.text


def test_result_entry_keeps_the_whole_revision_after_catalog_edits(
    cs, sup, specimen, chem, cattle, edta
):
    from accessions.order_selectors import order_for_entry
    from catalog.lab_tests import add_component, update_component, update_test
    from catalog.models import Unit
    from catalog.services import update_unit

    unit = Unit.objects.create(code="RV", symbol="mg/L", description="Review units")
    numeric = add_component(
        actor=sup,
        test_id=chem.pk,
        code="GLU",
        name="Glucose",
        kind="numeric",
        decimals=1,
        unit=unit,
        order=3,
    )
    (order,) = place(cs, specimen, chem)
    original = order_for_entry(order)
    assert [line.code for line in original.components] == ["K", "NA", "GLU"]
    assert original.components[-1].unit_symbol == "mg/L"
    update_unit(
        actor=sup,
        unit_id=unit.pk,
        expected_revision=unit.revision,
        reason="Correct the printed units",
        symbol="g/L",
    )
    update_component(
        actor=sup,
        component_id=numeric.pk,
        expected_revision=numeric.revision,
        reason="Retire the line",
        is_active=False,
    )
    chem.refresh_from_db()
    renamed = update_test(
        actor=sup,
        test_id=chem.pk,
        expected_revision=chem.revision,
        reason="Revised scope",
        species=[cattle],
        specimen_types=[edta],
        name="Revised chemistry",
    )
    update_test(
        actor=sup,
        test_id=chem.pk,
        expected_revision=renamed.revision,
        reason="Withdraw from use",
        is_active=False,
    )
    result = order_for_entry(order.pk)
    assert result.order.test_revision_id == original.order.test_revision_id
    assert result.order.test_revision.content == original.order.test_revision.content
    assert result.order.test_name == "Chemistry panel"
    assert result.components == original.components
