"""Assignment preserves responsibility, history and independent sign-out. The case list names
each case's submitter, owner and the specimen's own subject, and search finds it by them."""

from functools import partial

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.order_models import OrderedTest
from accessions.tests.language_fixtures import shown
from accessions.tests.pool_fixtures import sources  # noqa: F401  the pooled specimens
from accessions.tests.test_order_concurrency import race
from core.models import AuditEvent
from results.pathology_assignments import CLOSED, STALE, assign_case, assignment_claim
from results.pathology_models import CaseAssignment
from results.pathology_selectors import latest_assignment
from results.permissions import can_review
from results.tests import test_narrative

pathology = test_narrative.pathology
waiting = test_narrative.waiting

pytestmark = pytest.mark.django_db
REASON = "Reallocated at the case meeting."


def save(actor, order, *, pathologist=None, claim=False, reason=""):
    order = OrderedTest.objects.get(pk=order.pk)
    return partial(
        assign_case,
        actor=actor,
        order_id=order.pk,
        shown=assignment_claim(actor, order, latest_assignment(order.pk)),
        claim=claim,
        pathologist_id=pathologist.pk if pathologist else None,
        reason=reason,
    )


def test_assignment_and_change_are_attributed_without_granting_review(
    client, pathology, sup, tech, make_user
):
    first_reader = make_user("first-pathologist", "pathologist")
    next_reader = make_user("second-pathologist", "pathologist")
    assert not can_review(first_reader)
    assigned = save(sup, pathology, pathologist=first_reader)()
    assert (assigned.pathologist, assigned.recorded_by, assigned.reason) == (first_reader, sup, "")
    assert assigned.recorded_at
    with pytest.raises(ValidationError, match="Give a reason"):
        save(sup, pathology, pathologist=next_reader)()
    switched = save(sup, pathology, pathologist=next_reader, reason=REASON)()
    with pytest.raises(ValidationError, match="already taken"):
        save(first_reader, pathology, claim=True)()
    save(sup, pathology, reason=REASON)()
    taken = save(first_reader, pathology, claim=True, reason=REASON)()
    assert list(
        pathology.case_assignments.order_by("number").values_list("pathologist_id", flat=True)
    ) == [
        first_reader.pk,
        next_reader.pk,
        None,
        first_reader.pk,
    ]
    assert switched.number == 2 and taken.recorded_by_id == first_reader.pk
    events = AuditEvent.objects.filter(action="results.case_assignment_changed")
    assert events.count() == 4
    event = events.get(object_id=str(switched.pk))
    assert event.reason == REASON and event.actor == sup
    assert event.before["pathologist"] == first_reader.pk
    assert event.after["pathologist"] == next_reader.pk
    assert not can_review(first_reader)

    client.force_login(tech)
    order_page = client.get(reverse("results:order", args=[pathology.pk]))
    assert order_page.status_code == 200
    assert "second-pathologist" in order_page.content.decode()
    assert REASON in order_page.content.decode()
    assert "Assign pathologist</a>" not in order_page.content.decode()
    assert "Take case</a>" not in order_page.content.decode()

    with pytest.raises(DatabaseError), transaction.atomic():
        CaseAssignment.objects.filter(pk=assigned.pk).update(pathologist=next_reader)
    with pytest.raises(DatabaseError), transaction.atomic():
        switched.delete()


def test_eligible_role_is_rechecked_and_supervisor_can_replace_a_former_assignee(
    client, pathology, sup, pathologist, tech, clinic, make_user
):
    form_url = reverse("results:case-assign", args=[pathology.pk])
    claim_url = reverse("results:case-take", args=[pathology.pk])
    client.force_login(sup)
    shown = client.get(form_url).context["form"]["shown"].value()
    pathologist.groups.clear()
    refused = client.post(form_url, {"shown": shown, "pathologist": pathologist.pk})
    assert refused.status_code == 200 and refused.context["form"].errors["pathologist"]
    assert not CaseAssignment.objects.exists()

    replacement = make_user("replacement", "pathologist")
    assigned = save(sup, pathology, pathologist=replacement)()
    replacement.groups.clear()
    client.force_login(tech)
    assert client.get(form_url).status_code == 403
    assert client.get(claim_url).status_code == 403
    order_page = client.get(reverse("results:order", args=[pathology.pk]))
    assert "no longer eligible" in order_page.content.decode()
    assert latest_assignment(pathology.pk) == assigned
    new_reader = make_user("new-reader", "pathologist")
    assert save(sup, pathology, pathologist=new_reader, reason=REASON)().pathologist == new_reader

    portal = make_user("portal-case-user", client=clinic)
    client.force_login(portal)
    assert client.get(form_url).status_code == 403
    assert client.get(reverse("results:pathology-cases")).status_code == 403


@pytest.mark.django_db(transaction=True)
def test_concurrent_self_claims_commit_one_assignment_and_audit(make_user, pathology):
    first = make_user("first-concurrent-path", "pathologist")
    second = make_user("second-concurrent-path", "pathologist")
    winner, loser = race(save(first, pathology, claim=True), save(second, pathology, claim=True))
    assert winner.pathologist == first
    assert isinstance(loser, ValidationError) and loser.messages == [STALE]
    assert CaseAssignment.objects.get() == winner
    assert AuditEvent.objects.filter(action="results.case_assignment_changed").count() == 1


def test_pending_sign_out_can_be_assigned_and_signed_order_closes_old_form(
    client, waiting, pathologist, reviewer, sup
):
    assign = save(sup, waiting, pathologist=pathologist)
    assigned = assign()
    stale_change = save(sup, waiting, reason=REASON)
    assert assigned.pathologist == pathologist
    test_narrative.approve(client, waiting, reviewer)
    with pytest.raises(ValidationError, match=CLOSED):
        stale_change()
    assert CaseAssignment.objects.get() == assigned
    assert AuditEvent.objects.filter(action="results.case_assignment_changed").count() == 1


def test_claim_does_not_allow_a_supervisor_without_the_pathologist_role_to_bypass_form(
    sup, pathology
):
    with pytest.raises(PermissionDenied):
        save(sup, pathology, claim=True)()


def test_due_today_and_overdue_link_to_exactly_the_assigned_case(
    client, sup, waiting, pathologist, monkeypatch, django_assert_num_queries
):
    from datetime import datetime, time, timedelta

    from django.utils import timezone

    from accessions.days import laboratory_zone
    from core import dashboards
    from results.pathology_forms import PATHOLOGY_CASES
    from turnaround.services import save_target

    save(pathologist, waiting, claim=True)()
    save_target(actor=sup, test_code=waiting.test_code, business_days=0, expected_revision=0)
    read = PATHOLOGY_CASES.filtered(pathologist, {"queue": "mine"}).get()
    when_due = datetime.combine(read.due_day, time(12), laboratory_zone())
    figure = next(row for row in dashboards.figures() if row.key == "results.your_cases")
    with monkeypatch.context() as clock:
        days = iter([read.due_day] * 3 + [read.due_day + timedelta(days=1)])
        clock.setattr("results.pathology_forms.laboratory_today", lambda: next(days))
        with django_assert_num_queries(1):
            totals = figure.measure(pathologist, read.due_day)
        counted = dashboards.count(figure, pathologist, read.due_day)
    assert totals["count"] == counted["count"] == 1
    assert totals["oldest"] == counted["oldest_at"] == waiting.accession.received_at
    assert {part["key"]: part["count"] for part in counted["parts"]} == {
        "stat": 0,
        "overdue": 0,
        "due_today": 1,
    }
    for day, expected in ((0, "due_today"), (1, "overdue")):
        monkeypatch.setattr(timezone, "now", lambda day=day: when_due + timedelta(days=day))
        client.force_login(pathologist)
        figures = client.get(reverse("dashboard")).context["figures"]
        case_figure = next(figure for figure in figures if figure["key"] == "results.your_cases")
        part = next(part for part in case_figure["parts"] if part["key"] == expected)
        assert part["count"] == 1
        assert list(client.get(part["url"]).context["page_obj"]) == [waiting]

    pathologist.groups.add(sup.groups.get())
    pathologist.groups.remove(pathologist.groups.get(name="pathologist"))
    assert not PATHOLOGY_CASES.filtered(pathologist, {"queue": "mine"}).exists()
    assert not PATHOLOGY_CASES.filtered(pathologist, {"queue": "unassigned"}).exists()
    owned = PATHOLOGY_CASES.filtered(pathologist, {}).get(pk=waiting.pk)
    assert not owned.pathologist_eligible and owned.current_pathologist_id == pathologist.pk


def test_other_sections_counts_only_open_orders_on_the_same_accession(
    client, sup, pathology, pathologist, tech, specimen, make_test, clinpath, dog, serum
):
    from accessions.tests.order_fixtures import cancel, place
    from catalog.services import create_section
    from results.pathology_forms import PATHOLOGY_CASES

    save(pathologist, pathology, claim=True)()
    other = create_section(actor=sup, code="OTHER", name="Other section")
    same_section = make_test("SAME", "Same section order", clinpath, [dog], [serum])
    other_a = make_test("OTHER-A", "First other order", other, [dog], [serum])
    other_b = make_test("OTHER-B", "Second other order", other, [dog], [serum])
    place(tech, specimen, same_section)
    (a,) = place(tech, specimen, other_a)
    only_one = {"queue": "outside", "other_orders": "one"}
    assert list(PATHOLOGY_CASES.filtered(pathologist, only_one)) == [pathology]
    client.force_login(pathologist)
    list_url = reverse("results:pathology-cases")
    response = client.get(list_url, only_one)
    chip = next(item for item in response.context["active_filters"] if item["name"] == "queue")
    remaining = client.get(list_url + chip["remove_url"])
    assert remaining.status_code == 200
    assert not remaining.context["filter_form"].errors
    assert list(remaining.context["page_obj"]) == [pathology]
    (b,) = place(tech, specimen, other_b)
    assert (
        PATHOLOGY_CASES.filtered(pathologist, {"queue": "outside"}).get().outside_section_count == 2
    )
    assert not PATHOLOGY_CASES.filtered(pathologist, only_one).exists()
    cancel(sup, a)
    assert list(PATHOLOGY_CASES.filtered(pathologist, only_one)) == [pathology]
    cancel(sup, b)
    assert not PATHOLOGY_CASES.filtered(pathologist, {"queue": "outside"}).exists()


@pytest.mark.django_db(transaction=True)
def test_assigning_waits_for_assignee_role_removal_and_refuses_the_stale_choice(
    sup, pathology, pathologist
):
    work = save(sup, pathology, pathologist=pathologist)
    _, refused = race(pathologist.groups.clear, work)
    assert isinstance(refused, ValidationError)
    assert "Pathologist role" in refused.message_dict["pathologist"][0]
    assert not CaseAssignment.objects.exists()
    assert not AuditEvent.objects.filter(action="results.case_assignment_changed").exists()


def test_assignment_rolls_back_when_its_audit_cannot_be_written(
    pathology, pathologist, monkeypatch
):
    def refuse(**event):
        raise ValidationError("Synthetic audit refusal.")

    monkeypatch.setattr("results.pathology_assignments.record_event", refuse)
    with pytest.raises(ValidationError, match="Synthetic audit refusal"):
        save(pathologist, pathology, claim=True)()
    assert not CaseAssignment.objects.exists()


def _expire_and_post(client, user, address, values):
    from datetime import timedelta

    from django.db.models.functions import Now

    from accounts import kept, sessions
    from accounts.models import AccountSession
    from turnaround.tests.test_form_recovery import hidden, sign_in

    sign_in(client, user)
    page = client.get(address)
    assert page.status_code == 200
    token = hidden(page, kept.FIELD)
    form = page.context["form"]
    typed = {**values}
    for name in ("shown", "expected_number"):
        if name in form.fields:
            typed[name] = form[name].value()
    session = client.session[sessions.SESSION_KEY]
    AccountSession.objects.filter(pk=session).update(
        started_at=Now() - timedelta(hours=2), last_active_at=Now() - timedelta(hours=1)
    )
    expired = client.post(address, {**typed, kept.FIELD: token})
    assert expired.status_code == 302
    assert AccountSession.objects.get(pk=session).ending == AccountSession.Ending.INACTIVITY
    return expired.url, typed


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("retired", [False, True])
def test_expired_reassignment_restores_exact_claim_and_choice(
    client, sup, pathology, pathologist, make_user, retired
):
    from turnaround.tests.test_form_recovery import sign_in

    first = save(sup, pathology, pathologist=pathologist)()
    proposed = make_user("new-pathologist", "pathologist")
    address = reverse("results:case-assign", args=[pathology.pk])
    expired, typed = _expire_and_post(
        client, sup, address, {"pathologist": str(proposed.pk), "reason": REASON}
    )
    if retired:
        proposed.groups.clear()
        pathologist.groups.clear()
    assert sign_in(client, sup, expired) == address
    page = client.get(address)
    form = page.context["form"]
    assert "is back in the form" in page.content.decode()
    assert "Current assignment" in page.content.decode()
    assert form["shown"].value() == typed["shown"]
    assert form["reason"].value() == REASON
    chosen = form["pathologist"].value()
    if retired:
        assert str(chosen) != str(proposed.pk)
        refused = client.post(address, {**typed, "pathologist": ""})
        assert refused.status_code == 200
        assert refused.context["form"]["reason"].value() == REASON
        assert refused.context["form"].errors["pathologist"]
        assert latest_assignment(pathology.pk) == first
    else:
        assert str(chosen) == str(proposed.pk)
        opposed = client.post(address, {**typed, "clear_assignment": "on"})
        assert opposed.status_code == 200
        assert opposed.context["form"].errors["clear_assignment"]
        assert opposed.context["form"]["reason"].value() == REASON
        assert latest_assignment(pathology.pk) == first
        assert client.post(address, typed).status_code == 302
        assert latest_assignment(pathology.pk).pathologist == proposed


@pytest.mark.django_db(transaction=True)
def test_expired_take_keeps_reason_and_refuses_after_case_is_taken(
    client, sup, pathologist, pathology, make_user
):
    from turnaround.tests.test_form_recovery import sign_in

    other = make_user("takes-the-case", "pathologist")
    save(sup, pathology, pathologist=other)()
    save(sup, pathology, reason=REASON)()
    address = reverse("results:case-take", args=[pathology.pk])
    expired, typed = _expire_and_post(client, pathologist, address, {"reason": REASON})
    current = save(other, pathology, claim=True, reason=REASON)()
    assert sign_in(client, pathologist, expired) == address
    page = client.get(address)
    assert "This record changed after you typed it" in page.content.decode()
    assert "Someone has already taken this case" in page.content.decode()
    assert page.context["form"]["shown"].value() == typed["shown"]
    assert page.context["form"]["reason"].value() == REASON
    assert client.post(address, typed).status_code == 200
    assert latest_assignment(pathology.pk) == current


@pytest.mark.django_db(transaction=True)
def test_expired_deadline_restores_initial_hours_without_authorizing_stale_save(client, sup):
    from core.models import Lab
    from results.pathology_assignments import DEADLINE_CHANGED, set_preliminary_deadline
    from results.pathology_selectors import preliminary_deadline
    from turnaround.tests.test_form_recovery import sign_in

    Lab.objects.get_or_create(pk=1, defaults={"name": "Example Laboratory"})
    address = reverse("results:preliminary-deadline")
    expired, typed = _expire_and_post(client, sup, address, {"hours": "24"})
    current = set_preliminary_deadline(actor=sup, expected_number=0, hours=3)
    assert sign_in(client, sup, expired) == address
    page = client.get(address)
    assert "This record changed after you typed it" in page.content.decode()
    assert page.context["form"]["hours"].value() == "24"
    assert str(page.context["form"]["expected_number"].value()) == str(typed["expected_number"])
    refused = client.post(address, typed)
    assert refused.status_code == 200 and DEADLINE_CHANGED in refused.content.decode()
    assert refused.context["form"]["hours"].value() == "24"
    assert preliminary_deadline() == current


def test_unsaved_actor_is_refused_before_locking(pathology):
    from accounts.models import User

    with pytest.raises(PermissionDenied):
        assign_case(actor=User(), order_id=pathology.pk, shown="", claim=True)


def test_the_case_list_reads_the_same_number_of_queries_for_more_cases(
    client,
    sup,
    cs,
    pathology,
    pathologist,
    tech,
    specimen,
    clinpath,
    dog,
    serum,
    make_user,
    receive,
    add,
    farm,
    site,
    sources,  # noqa: F811
):
    from accessions.models import Accession
    from accessions.tests.order_fixtures import place
    from catalog.lab_tests import add_component, create_test
    from catalog.models import ResultKind
    from catalog.tests.method_helpers import approve_for_orders
    from reports.tests.subject_examples import group_specimen, pooled_order

    list_url = reverse("results:pathology-cases")
    save(pathologist, pathology, claim=True)()
    # Whom each case is about is read along: an owner, a group and a pool add no query per row.
    Accession.objects.filter(pk=pathology.accession_id).update(owner=farm)
    client.force_login(pathologist)
    client.get(list_url)  # warm what is read once and save the page size
    with CaptureQueriesContext(connection) as few:
        assert len(client.get(list_url).context["page_obj"]) == 1
    readers = [make_user(f"reader-{n}", "pathologist") for n in range(3)]
    for n in range(6):
        test = create_test(
            actor=sup,
            code=f"NARR-{n}",
            name=f"Example pathology {n}",
            section=clinpath,
            species=[dog],
            specimen_types=[serum],
        )
        add_component(
            actor=sup, test_id=test.pk, code="NAR", name="NAR", kind=ResultKind.NARRATIVE, order=1
        )
        approve_for_orders(sup, test)
        (order,) = place(tech, specimen, test)
        if n % 2:
            save(sup, order, pathologist=readers[n % 3])()
    place(tech, group_specimen(cs, receive, add, farm, site, dog), pathology.test)
    pooled_order(cs, sup, sources, pathology.test)
    with CaptureQueriesContext(connection) as many:
        assert len(client.get(list_url).context["page_obj"]) == 9
    assert len(many) == len(few)  # no query per row


def first_cell(response):
    """The first row's row header (the Accession column) as rendered."""
    assert response.status_code == 200
    body = response.content.decode().split("<tbody>", 1)[1]
    return body.split('<th scope="row">', 1)[1].split("</th>", 1)[0]


def tags(html):
    """The texts of the signalment tags in `html`."""
    found = html.split('<ul class="vr-signalment"', 1)[1].split("</ul>", 1)[0]
    return [part.split("</li>", 1)[0].rsplit(">", 1)[-1] for part in found.split("<li")[1:]]


def test_each_case_names_the_submitter_the_owner_and_the_specimens_subject(
    client, pathology, pathologist, subject, farm
):
    from accessions.models import Accession

    list_url = reverse("results:pathology-cases")
    client.force_login(pathologist)
    response = client.get(list_url)
    assert 'class="table table-hover vr-table vr-table-subjects"' in response.content.decode()
    cell = first_cell(response)
    accession = pathology.accession
    assert accession.number in cell
    # One line: the submitter (and owner) and the subject; then its signalment tags.
    line = cell[cell.index('<div class="small">') : cell.index("</div>")]
    assert shown(line).strip() == f"{accession.submitter.name} · Rex AN-000901"
    assert '<span class="vr-id vr-muted">AN-000901</span>' in line
    assert tags(cell) == ["Dog", "Beagle", subject.get_sex_display(), subject.age_text]
    # The owner shows only when the accession names one, and it is never the submitter.
    Accession.objects.filter(pk=accession.pk).update(owner=farm)
    cell = first_cell(client.get(list_url))
    assert f"{accession.submitter.name} · Owner {farm.name} · Rex" in shown(cell)
    Accession.objects.filter(pk=accession.pk).update(owner=None, owner_name="Example Owner")
    assert " · Owner Example Owner · Rex" in shown(first_cell(client.get(list_url)))


def test_search_finds_a_case_by_the_submitter_or_the_animal(
    client, pathology, pathologist, rex, clinic
):
    list_url = reverse("results:pathology-cases")
    client.force_login(pathologist)
    for search in (clinic.name.upper(), "rex", rex.number.lower()):
        found = client.get(list_url, {"q": search}).context["page_obj"]
        assert list(found) == [pathology], search
    assert not client.get(list_url, {"q": "Nobody here"}).context["page_obj"]


def test_a_group_case_shows_the_groups_number_name_species_and_kind(
    client, pathology, pathologist, tech, cs, receive, add, farm, site, dog
):
    from accessions.tests.order_fixtures import place
    from reports.tests.subject_examples import GROUP_NAME, group_specimen

    specimen = group_specimen(cs, receive, add, farm, site, dog)
    (order,) = place(tech, specimen, pathology.test)
    number = specimen.subject.number
    list_url = reverse("results:pathology-cases")
    client.force_login(pathologist)
    cell = first_cell(client.get(list_url, {"q": GROUP_NAME.lower()}))
    assert f" · Owner {farm.name} · {number} {GROUP_NAME} " in shown(cell)
    assert tags(cell) == ["Dog", "Pen"]
    for search in ("meadow", number):
        assert list(client.get(list_url, {"q": search}).context["page_obj"]) == [order]


def test_a_pooled_case_shows_the_pool_and_its_species(
    client,
    pathology,
    pathologist,
    cs,
    sup,
    sources,  # noqa: F811
):
    from reports.tests.subject_examples import POOL, pooled_order

    order = pooled_order(cs, sup, sources, pathology.test)
    list_url = reverse("results:pathology-cases")
    client.force_login(pathologist)
    response = client.get(list_url, {"q": POOL.lower()})
    cell = first_cell(response)
    assert f" · Pool {POOL} " in shown(cell) and tags(cell) == ["Dog"]
    assert list(response.context["page_obj"]) == [order]
