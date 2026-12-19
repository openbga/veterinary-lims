"""The same dated evidence governs links, queues, entry, completion and independent review."""

from datetime import timedelta
from io import StringIO

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone

from accessions.order_models import OrderedTest
from accessions.tests.test_official_forms import change
from accounts.models import CapabilityEnd, User
from authorizations.models import Authorization
from authorizations.permissions import covered, evidence
from authorizations.services import grant, withdraw
from authorizations.tests.helpers import authorize
from catalog.lab_tests import update_test
from core.models import AuditEvent
from results.models import OrderComment, Result, Review
from results.review_selectors import review_queue
from results.tests.conftest import complete, enter, grant_review, review, write_comment

pytestmark = pytest.mark.django_db
VALUES = {"NA": "Example A", "K": "Example B"}


def match(person, order, action, expected):
    assert evidence(person, order, action) == expected
    assert OrderedTest.objects.filter(covered(person, action), pk=order.pk).exists() == bool(
        expected
    )


@pytest.mark.parametrize("name,role", [("admin", "admin"), ("demo_technologist", "technologist")])
def test_no_implicit_grant_or_direct_action(client, make_user, order, name, role):
    person = grant_review(make_user(name, role))
    client.force_login(person)
    assert not Authorization.objects.exists()
    match(person, order, "entry", None)
    page = client.get(reverse("results:order", args=[order.pk]))
    assert b"Authorization required" in page.content
    for route in ("enter", "comment", "complete"):
        url = reverse(f"results:{route}", args=[order.pk])
        if route != "complete":
            assert client.get(url).status_code == 403
        assert client.post(url).status_code == 403
    for write in (
        lambda: enter(person, order, VALUES),
        lambda: write_comment(person, order, "Example"),
        lambda: complete(person, order),
    ):
        with pytest.raises(PermissionDenied):
            write()
    assert not Result.objects.exists() and not OrderComment.objects.exists()


def test_dates_and_frozen_section_match_test_scope_after_move(
    sup, tech, clinpath, serology, chem, order, day
):
    update_test(
        actor=sup, test_id=chem.pk, expected_revision=chem.revision, reason="Move", section=serology
    )
    authorize(sup, tech, serology)
    for start, end in ((-2, -1), (1, 2)):
        grant(
            actor=sup,
            user=tech,
            section=clinpath,
            action="entry",
            starts_on=day + timedelta(days=start),
            ends_on=day + timedelta(days=end),
            reference="Dated example",
        )
    match(tech, order, "entry", None)
    section = authorize(sup, tech, clinpath, ends_on=day)
    match(tech, order, "entry", {"authorization": section.pk})
    match(tech, order, "review", None)
    direct = authorize(sup, tech, test=chem)
    match(tech, order, "entry", {"authorization": direct.pk})
    withdraw(actor=sup, authorization=direct, reason="Coverage moved")
    match(tech, order, "entry", {"authorization": section.pk})
    enter(tech, order, VALUES)
    assert AuditEvent.objects.filter(actor=tech, after__authorization=section.pk).exists()
    withdraw(actor=sup, authorization=section, reason="End coverage")
    match(tech, order, "entry", None)
    with pytest.raises(PermissionDenied):
        enter(tech, order, {"K": "Changed"}, reason="Example")
    with pytest.raises(PermissionDenied):
        write_comment(tech, order, "Example")
    with pytest.raises(PermissionDenied):
        complete(tech, order)


def test_official_order_keeps_certification_requirement_and_evidence(
    sup, tech, reviewer, clinpath, official, official_order, day
):
    order = official_order
    other = change(official, sup, None)
    entry = authorize(sup, tech, clinpath)
    check = authorize(sup, reviewer, test=other, action="review")
    match(tech, order, "entry", None)
    with pytest.raises(PermissionDenied):
        enter(tech, order, {"RESULT": "Example"})
    certificate = authorize(sup, tech, test=other, action="certification", ends_on=day)
    proof = {"authorization": entry.pk, "certification": certificate.pk}
    match(tech, order, "entry", proof)
    enter(tech, order, {"RESULT": "Example"})
    write_comment(tech, order, "Example")
    complete(tech, order)
    assert (
        AuditEvent.objects.filter(
            actor=tech, after__authorization=entry.pk, after__certification=certificate.pk
        ).count()
        == 4
    )
    match(reviewer, order, "review", None)
    assert not review_queue(reviewer, mine=True).exists()
    with pytest.raises(PermissionDenied):
        review(reviewer, order)
    grant(
        actor=sup,
        user=reviewer,
        test=other,
        action="certification",
        starts_on=day - timedelta(days=2),
        ends_on=day - timedelta(days=1),
        reference="Expired",
    )
    match(reviewer, order, "review", None)
    with pytest.raises(CommandError):
        call_command("check_authorizations", stdout=StringIO())
    certified = authorize(sup, reviewer, test=other, action="certification", ends_on=day)
    match(reviewer, order, "review", {"authorization": check.pk, "certification": certified.pk})
    assert review_queue(reviewer, mine=True).get().pk == order.pk
    review(reviewer, order)
    withdraw(actor=sup, authorization=certified, reason="New assignment")
    assert AuditEvent.objects.filter(
        actor=reviewer,
        action="orderedtest.reviewed",
        after__authorization=check.pk,
        after__certification=certified.pk,
    ).exists()
    assert Review.objects.filter(order=order).exists()


def test_current_role_capability_and_independence_remain_required(
    client, sup, tech, reviewer, clinpath, order, day
):
    writer = grant_review(tech)
    authorize(sup, writer, clinpath, action="both")
    enter(writer, order, VALUES)
    complete(writer, order)
    with pytest.raises(ValidationError):
        review(writer, order)
    assert not review_queue(writer, mine=True).exists()
    assert not review_queue(reviewer, mine=True).exists()
    assert not review_queue(reviewer).get().authorized
    client.force_login(reviewer)
    url = reverse("results:review", args=[order.pk])
    assert client.get(url).status_code == 403
    assert client.post(url).status_code == 403
    access = authorize(sup, reviewer, clinpath, action="review", ends_on=day)
    assert client.get(url).status_code == 200
    assert review_queue(reviewer, mine=True).get().pk == order.pk
    with pytest.raises(PermissionDenied):
        write_comment(reviewer, order, "Example")
    CapabilityEnd.objects.create(
        user=reviewer,
        permission=Permission.objects.get(
            content_type__app_label="accounts", codename="review_results"
        ),
        ends_at=timezone.now() - timedelta(days=1),
    )
    with pytest.raises(PermissionDenied):
        review(reviewer, order)
    assert client.post(url).status_code == 403
    assert Authorization.objects.filter(pk=access.pk).exists()
    User.objects.filter(pk=writer.pk).update(is_active=False)
    with pytest.raises(PermissionDenied):
        enter(writer, order, {"NA": "Edited"}, reason="Update")
    assert not Review.objects.exists()
    client.force_login(sup)
    register = reverse("authorizations:register")
    page = client.get(register)
    assert b"Review capability needed" in page.content
    assert b"Account inactive" in page.content
    reviewer.groups.get(name="pathologist").permissions.add(
        Permission.objects.get(content_type__app_label="accounts", codename="review_results")
    )
    assert b"Review capability needed" not in client.get(register).content
    review(reviewer, order)


def test_coverage_is_read_only_requires_distinct_people_and_checks_prior_authorship(
    sup, tech, reviewer, clinpath, order
):
    def check():
        output = StringIO()
        call_command("check_authorizations", stdout=output)
        assert "No gaps found" in output.getvalue()

    with pytest.raises(CommandError):
        check()
    assert not Authorization.objects.exists()
    writer = grant_review(tech)
    authorize(sup, writer, clinpath, action="both")
    with pytest.raises(CommandError):
        check()
    authorize(sup, sup, clinpath)
    check()
    enter(writer, order, VALUES)
    complete(writer, order)
    with pytest.raises(CommandError):
        check()
    authorize(sup, reviewer, clinpath, action="review")
    check()
    assert Authorization.objects.count() == 3


def test_boundary_dates_use_the_laboratory_day_even_in_a_utc_worker(
    settings, sup, tech, order, clinpath
):
    from django.db import connection

    from accounts.grant_ends import database_today

    with connection.cursor() as cursor:
        cursor.execute("SELECT transaction_timestamp() AT TIME ZONE 'UTC'")
        (utc,) = cursor.fetchone()
    # Pick a laboratory whose day differs from this transaction's UTC day at any hour.
    settings.TIME_ZONE = "Pacific/Kiritimati" if utc.hour >= 10 else "Pacific/Honolulu"
    with timezone.override("UTC"):
        local = database_today()
        assert local != utc.date()
        item = authorize(sup, tech, clinpath, ends_on=local)
        assert item.starts_on == item.ends_on == local
        match(tech, order, "entry", {"authorization": item.pk})
        enter(tech, order, VALUES)
