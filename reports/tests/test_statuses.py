"""The accession's statuses Preliminary and Final: set in the release transaction by the one status
rule (accessions.orders.follow_orders with reports.selectors.reported_status), reopened by work
added after a final version, shown and filtered on the Accessions list; cancelling refused once a
version is released; and the reverse of accessions 0050 guarded like the app's other migrations."""

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

from accessions.models import Accession, Status
from accessions.services import REPORT_RELEASED, cancel_accession
from accessions.tests.order_fixtures import place
from core.models import AuditEvent
from reports.selectors import reported_status
from reports.tests.conftest import finish, release


def status_of(accession):
    return Accession.objects.get(pk=accession.pk).status


def test_a_preliminary_then_a_final_release_set_the_status(
    accession, reviewed_order, second, releaser, tech
):
    assert status_of(accession) == Status.IN_PROGRESS
    assert reported_status(accession) is None
    before = Accession.objects.get(pk=accession.pk).revision
    first = release(releaser, accession).version
    assert status_of(accession) == Status.PRELIMINARY
    assert Accession.objects.get(pk=accession.pk).revision == before + 1
    event = AuditEvent.objects.get(
        object_type="accessions.accession",
        action="accession.status_followed",
        after__cause=f"Report {first.code} released",
    )
    assert event.before["status"] == Status.IN_PROGRESS
    assert event.after == {
        "status": Status.PRELIMINARY,
        "number": accession.number,
        "cause": f"Report {first.code} released",
    }
    finish(second, tech, releaser)  # reviewed since: still preliminary until the final release
    assert status_of(accession) == Status.PRELIMINARY
    final = release(releaser, accession).version
    assert status_of(accession) == Status.FINAL
    assert AuditEvent.objects.filter(
        action="accession.status_followed", after__cause=f"Report {final.code} released"
    ).exists()


def test_an_order_added_after_the_final_version_reopens_the_accession(
    accession, reviewed_order, releaser, tech, specimen, titre
):
    release(releaser, accession)
    assert status_of(accession) == Status.FINAL
    added = place(tech, specimen, titre)[0]
    assert status_of(accession) == Status.PRELIMINARY
    finish(added, tech, releaser)
    assert status_of(accession) == Status.PRELIMINARY  # not reported yet
    release(releaser, accession)
    assert status_of(accession) == Status.FINAL


def test_an_order_added_after_the_final_version_and_cancelled_leaves_it_final(
    accession, reviewed_order, releaser, tech, specimen, titre, cs
):
    """Nothing could ever be released for a cancelled addition (an order newly reviewed is what a
    version after a final one needs): the accession is final again."""
    from accessions.order_models import OrderedTest
    from accessions.orders import cancel_order

    release(releaser, accession)
    added = place(tech, specimen, titre)[0]
    assert status_of(accession) == Status.PRELIMINARY
    held = OrderedTest.objects.get(pk=added.pk)
    cancel_order(
        actor=cs, order_id=held.pk, expected_revision=held.revision, reason="Synthetic withdrawal"
    )
    assert status_of(accession) == Status.FINAL


def test_a_specimen_added_after_the_final_version_leaves_it_final(
    accession, reviewed_order, releaser, add, edta
):
    """The ruled rule counts orders: a specimen added after a final version takes no report until
    a test on it is reviewed."""
    release(releaser, accession)
    assert status_of(accession) == Status.FINAL
    add(specimen_type=edta.pk)
    assert status_of(accession) == Status.FINAL


def test_a_specimen_added_before_any_release_leaves_the_status_to_the_orders(
    accession, order, add, edta
):
    assert status_of(accession) == Status.RECEIVED
    add(specimen_type=edta.pk)
    assert status_of(accession) == Status.RECEIVED
    assert not AuditEvent.objects.filter(action="accession.status_followed").exists()


def test_an_accession_with_a_released_version_is_not_cancelled(
    accession, reviewed_order, second, releaser, cs, client
):
    release(releaser, accession)
    held = Accession.objects.get(pk=accession.pk)
    with pytest.raises(ValidationError) as refused:
        cancel_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=held.revision,
            reason="Synthetic cancellation",
        )
    assert REPORT_RELEASED in refused.value.messages
    assert status_of(accession) == Status.PRELIMINARY
    client.force_login(cs)
    page = client.get(reverse("accessions:detail", kwargs={"pk": accession.pk}))
    cancel_url = reverse("accessions:cancel", kwargs={"pk": accession.pk})
    assert f'href="{cancel_url}"'.encode() not in page.content
    response = client.get(reverse("accessions:cancel", kwargs={"pk": accession.pk}))
    assert response.status_code == 302
    response = client.post(
        reverse("accessions:cancel", kwargs={"pk": accession.pk}),
        {"expected_revision": held.revision, "reason": "Synthetic cancellation"},
    )
    assert response.status_code == 200
    assert REPORT_RELEASED in response.context["form"].non_field_errors()
    assert status_of(accession) == Status.PRELIMINARY


@pytest.mark.parametrize(("status", "label"), [("preliminary", "Preliminary"), ("final", "Final")])
def test_the_list_shows_and_filters_the_new_statuses(
    accession, reviewed_order, second, releaser, tech, client, status, label
):
    release(releaser, accession)
    if status == "final":
        finish(second, tech, releaser)
        release(releaser, accession)
    client.force_login(tech)
    response = client.get(reverse("accessions:list"), {"status": status})
    assert response.status_code == 200
    assert [row.pk for row in response.context["page_obj"].object_list] == [accession.pk]
    assert label.encode() in response.content
    other = "final" if status == "preliminary" else "preliminary"
    response = client.get(reverse("accessions:list"), {"status": other})
    assert response.context["page_obj"].paginator.count == 0


@pytest.mark.django_db(transaction=True)
def test_the_reverse_of_0050_is_refused_while_accessions_exist_and_clean_when_empty(receive, rex):
    applied = ("accessions", "0050_report_statuses")
    before = ("accessions", "0021_collection_premises_rules")
    try:
        MigrationExecutor(connection).migrate([before])
        assert applied not in MigrationExecutor(connection).loader.applied_migrations
    finally:
        MigrationExecutor(connection).migrate(
            MigrationExecutor(connection).loader.graph.leaf_nodes()
        )
    receive(animals=[rex])
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        MigrationExecutor(connection).migrate([before])
    assert applied in MigrationExecutor(connection).loader.applied_migrations


def test_switching_off_reports_skips_its_status_rule(
    accession, reviewed_order, releaser, tech, cs, specimen, titre
):
    """As the review lane's judgement readers (Q4-V2): the rule reports registers with
    accessions.orders is asked only while reports is installed, decided when it would be asked.
    Switched off in a running process, an order change makes the status follow the orders, as in
    a process started without reports, and the rule is not called."""
    from unittest.mock import patch

    from django.apps import apps
    from django.test import modify_settings

    from accessions.tests.order_fixtures import cancel
    from reports import selectors

    release(releaser, accession)
    assert status_of(accession) == Status.FINAL
    with patch.object(selectors, "latest_version", wraps=selectors.latest_version) as rule:
        added = place(tech, specimen, titre)[0]  # reopened: the rule decides
        assert status_of(accession) == Status.PRELIMINARY
        assert rule.called
        rule.reset_mock()
        with modify_settings(INSTALLED_APPS={"remove": ["reports"]}):
            assert not apps.is_installed("reports")
            cancel(cs, added)  # an order change: the orders decide
            assert status_of(accession) == Status.IN_PROGRESS
            rule.assert_not_called()
