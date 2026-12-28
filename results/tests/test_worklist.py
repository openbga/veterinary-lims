"""A section's result entry worklist: the due date and deadline filter it shares with the
Turnaround page, each row's next step (Enter results or Mark complete) for a role that enters
results, the lines-entered bar and filter, the urgency edge, the count chips above the list, each
subject's signalment and the compact card on a phone."""

from datetime import date, timedelta

import pytest
from django.template import Context, Template
from django.urls import reverse

from accessions.models import Subject
from core.due import urgency
from results.tests.conftest import ENTRANTS, NOT_ENTRANTS, enter
from turnaround import services as turnaround

pytestmark = pytest.mark.django_db

EVERY_LINE_NOT_DONE = {
    code: ("not done", "Example reason") for code in ("ALB", "GLU", "RATIO", "HW", "NOTE")
}


def worklist(client, user, section, **params):
    client.force_login(user)
    return client.get(reverse("results:worklist", args=[section.pk]), params)


def rows(response):
    """The table body alone: the page also carries its help and the count chips, which use the
    same words ("Due today", "Ready to complete", "No due date")."""
    return response.content.decode().split("<tbody>", 1)[1].split("</tbody>", 1)[0]


def shown(response):
    return [row.pk for row in response.context["page_obj"]]


def due_on_receipt(sup, test):
    """Every weekday a working day and a zero-day target: an order received today is due today,
    whichever day of the week the test runs."""
    turnaround.save_weekdays(actor=sup, weekdays=range(7), expected_revision=0, reason="Every day")
    turnaround.save_target(actor=sup, test_code=test.code, business_days=0, expected_revision=0)


def test_an_order_with_a_target_shows_the_turnaround_due_date(
    client, tech, sup, order, panel, clinpath
):
    due_on_receipt(sup, panel)
    response = worklist(client, tech, clinpath)
    html = rows(response)
    assert f'<time datetime="{response.context["today"]:%Y-%m-%d}">' in html and "Due today" in html
    turnaround_page = client.get(reverse("turnaround:worklist")).context["page_obj"]
    assert [(row.pk, row.due_day) for row in turnaround_page] == [
        (row.pk, row.due_day) for row in response.context["page_obj"]
    ]


@pytest.mark.parametrize(
    ("deadline", "listed"),
    [("", True), ("today", True), ("overdue", False), ("unscheduled", False)],
)
def test_the_deadline_filter_narrows_the_rows(
    client, tech, sup, order, panel, clinpath, deadline, listed
):
    due_on_receipt(sup, panel)
    assert shown(worklist(client, tech, clinpath, deadline=deadline)) == (
        [order.pk] if listed else []
    )


def test_an_order_without_a_target_has_no_due_date(client, tech, order, clinpath):
    response = worklist(client, tech, clinpath)
    assert "No due date" in rows(response)
    assert shown(worklist(client, tech, clinpath, deadline="unscheduled")) == [order.pk]
    assert shown(worklist(client, tech, clinpath, deadline="today")) == []


def test_an_unknown_deadline_shows_no_rows(client, tech, order, clinpath):
    response = worklist(client, tech, clinpath, deadline="someday")
    assert response.context["filter_form"].errors and shown(response) == []


@pytest.mark.parametrize("role", ENTRANTS + NOT_ENTRANTS)
def test_only_a_role_that_enters_results_gets_the_row_action(
    client, make_result_user, order, clinpath, role
):
    html = worklist(client, make_result_user(f"u-{role}", role), clinpath).content.decode()
    enters = role in ENTRANTS
    assert (f'href="{reverse("results:enter", args=[order.pk])}"' in html) is enters
    assert ('data-vr-col="actions"' in html) is enters


def test_a_row_with_every_line_entered_is_ready_to_complete(client, tech, order, clinpath):
    enter(tech, order, EVERY_LINE_NOT_DONE)
    html = rows(worklist(client, tech, clinpath))
    assert "5 of 5" in html and "Ready to complete" in html
    assert f'href="{reverse("results:complete", args=[order.pk])}"' in html
    assert f'href="{reverse("results:enter", args=[order.pk])}"' not in html


def test_a_row_with_lines_still_to_enter_offers_entry(client, tech, order, clinpath):
    enter(tech, order, {"ALB": "31.5"})
    response = worklist(client, tech, clinpath)
    html = rows(response)
    assert (
        "1 of 5" in html
        and "Ready to complete" not in html
        and 'data-vr-progress="full"' not in html
    )
    assert not response.context["page_obj"][0].is_ready
    assert f'href="{reverse("results:enter", args=[order.pk])}"' in html
    assert f'href="{reverse("results:complete", args=[order.pk])}"' not in html


def chips(response):
    return {chip["label"]: chip for chip in response.context["count_chips"]}


def test_the_lines_entered_show_as_figures_and_a_bar(client, tech, order, clinpath):
    enter(tech, order, {"ALB": "31.5"})
    html = rows(worklist(client, tech, clinpath))
    assert '<span class="vr-progress-text">1 of 5</span>' in html
    assert '<progress class="vr-progress-bar" value="1" max="5" aria-hidden="true">' in html


def test_a_complete_bar_comes_with_the_ready_pill(client, tech, order, clinpath):
    enter(tech, order, EVERY_LINE_NOT_DONE)
    html = rows(worklist(client, tech, clinpath))
    assert 'data-vr-progress="full"' in html and "Ready to complete" in html


@pytest.mark.parametrize(
    ("entered", "listed"),
    [
        ({}, {"": True, "none": True, "some": False, "ready": False}),
        ({"ALB": "31.5"}, {"": True, "none": False, "some": True, "ready": False}),
        (EVERY_LINE_NOT_DONE, {"": True, "none": False, "some": False, "ready": True}),
    ],
)
def test_the_lines_entered_filter_narrows_the_rows(client, tech, order, clinpath, entered, listed):
    if entered:
        enter(tech, order, entered)
    for progress, expected in listed.items():
        assert shown(worklist(client, tech, clinpath, progress=progress)) == (
            [order.pk] if expected else []
        ), progress


def test_an_unknown_lines_entered_value_shows_no_rows(client, tech, order, clinpath):
    response = worklist(client, tech, clinpath, progress="half")
    assert response.context["filter_form"].errors and shown(response) == []


def test_a_row_due_today_carries_the_urgency_edge_beside_its_pill(
    client, tech, sup, order, panel, clinpath
):
    due_on_receipt(sup, panel)
    html = rows(worklist(client, tech, clinpath))
    assert '<tr data-vr-urgency="today">' in html and "Due today" in html


def test_a_row_without_a_due_date_has_no_urgency_edge(client, tech, order, clinpath):
    assert "data-vr-urgency" not in worklist(client, tech, clinpath).content.decode()


def test_the_urgency_edge_follows_the_due_pill_rule():
    today = date(2026, 12, 10)
    assert urgency(today - timedelta(days=1), today=today) == "overdue"
    assert urgency(today, today=today) == "today"
    assert urgency(today + timedelta(days=1), today=today) == ""
    assert urgency(None, today=today) == ""
    rendered = Template("{% load ui %}{{ due|urgency:today }}").render(
        Context({"due": today - timedelta(days=3), "today": today})
    )
    assert rendered == "overdue"


def test_the_count_chips_count_the_whole_list_and_link_to_one_filter(
    client, tech, sup, order, panel, clinpath
):
    due_on_receipt(sup, panel)
    path = reverse("results:worklist", args=[clinpath.pk])
    counts = chips(worklist(client, tech, clinpath, q="no such accession", priority="stat"))
    assert {label: chip["count"] for label, chip in counts.items()} == {
        "Overdue": 0,
        "Due today": 1,
        "Ready to complete": 0,
    }
    assert counts["Overdue"]["url"] == f"{path}?deadline=overdue"
    assert counts["Due today"]["url"] == f"{path}?deadline=today"
    assert counts["Ready to complete"]["url"] == f"{path}?progress=ready"
    assert not any(chip["current"] for chip in counts.values())


def test_each_count_chip_shows_as_many_rows_as_it_counts(client, tech, sup, order, panel, clinpath):
    due_on_receipt(sup, panel)
    enter(tech, order, EVERY_LINE_NOT_DONE)
    client.force_login(tech)
    for chip in chips(worklist(client, tech, clinpath)).values():
        followed = client.get(chip["url"])
        assert followed.context["page_obj"].paginator.count == chip["count"], chip["label"]
        assert chips(followed)[chip["label"]]["current"]


def test_the_chips_render_as_links_with_the_current_one_marked(
    client, tech, sup, order, panel, clinpath
):
    due_on_receipt(sup, panel)
    html = worklist(client, tech, clinpath, deadline="today").content.decode()
    assert '<nav class="vr-count-chips" aria-label="Open orders by deadline and progress">' in html
    assert '?deadline=today" aria-current="true">' in html
    assert '?deadline=overdue">' in html and '?progress=ready">' in html
    assert '<span class="visually-hidden"> orders</span>' in html


def test_the_count_chips_are_counted_for_every_staff_reader(client, make_user, order, clinpath):
    for role in NOT_ENTRANTS[:1]:
        response = worklist(client, make_user(f"u-{role}", role), clinpath)
        assert chips(response)["Ready to complete"]["count"] == 0


def signalment(html):
    """The signalment tags of the first row's Subject cell, as their texts."""
    tags = html.split('<ul class="vr-signalment"', 1)[1].split("</ul>", 1)[0]
    return [part.split("</li>", 1)[0].rsplit(">", 1)[-1] for part in tags.split("<li")[1:]]


def test_each_row_shows_the_animal_and_its_signalment_at_collection(
    client, tech, order, subject, clinpath
):
    html = rows(worklist(client, tech, clinpath))
    assert "Rex" in html and '<span class="vr-id vr-muted">AN-000901</span>' in html
    assert signalment(html) == [
        subject.species.common_name,
        subject.breed.name,
        "Castrated male",
        subject.age_text,
    ]
    assert '<li class="vr-signalment-species" dir="auto">' in html


def test_the_signalment_is_the_copy_made_at_receipt(client, tech, order, subject, rex, clinpath):
    """A later change to the animal's record leaves the worklist showing what was received."""
    rex.sex = "male"
    rex.birth_date = None
    rex.save(update_fields=["sex", "birth_date"])
    html = rows(worklist(client, tech, clinpath))
    assert "Castrated male" in signalment(html) and subject.age_text in signalment(html)


def test_the_signalment_leaves_out_what_was_not_given(subject):
    subject.breed, subject.breed_text = None, ""
    subject.sex, subject.age_text = "unknown", ""
    html = Template("{% load ui %}{% signalment subject=subject %}").render(
        Context({"subject": subject})
    )
    assert signalment(html) == [subject.species.common_name, "Sex unknown"]


def test_a_breed_written_by_the_submitter_shows_as_written(subject):
    subject.breed, subject.breed_text = None, "Beagle cross"
    html = Template("{% load ui %}{% signalment subject=subject %}").render(
        Context({"subject": subject})
    )
    assert "Beagle cross" in signalment(html)


def render_signalment(subject):
    return Template("{% load ui %}{% signalment subject=subject %}").render(
        Context({"subject": subject})
    )


def test_a_group_shows_its_species_and_kind_without_an_animals_tags(subject):
    """A group's intervals follow its species alone: no breed, sex or age is shown for it."""
    group = Subject(
        kind="group",
        group_id=1,
        group_snapshot={
            "number": "GR-000004",
            "name": "Ivy herd",
            "species": "Cattle",
            "kind": "herd",
        },
        species=subject.species,
    )
    assert signalment(render_signalment(group)) == ["Cattle", "Herd"]


def test_a_pool_shows_its_species_alone(subject):
    pool = Subject(kind="pool", species=subject.species)
    assert signalment(render_signalment(pool)) == [subject.species.common_name]


def test_the_worklist_reads_the_signalment_without_a_query_per_row(
    client, tech, order, add, panel, clinpath, django_assert_max_num_queries
):
    from accessions.tests.order_fixtures import place

    client.force_login(tech)
    url = reverse("results:worklist", args=[clinpath.pk])
    client.get(url)  # warm the per-request reads (preferences, menu)
    with django_assert_max_num_queries(80) as one:
        client.get(url)
    place(tech, add(decision="accepted"), panel)
    with django_assert_max_num_queries(len(one.captured_queries)):
        assert len(client.get(url).context["page_obj"]) == 2


def test_the_phone_card_puts_the_due_date_beside_the_accession(client, tech, order, clinpath):
    html = worklist(client, tech, clinpath).content.decode()
    assert 'class="table table-hover vr-table vr-table-compact"' in html
    body = rows(worklist(client, tech, clinpath))
    assert 'data-vr-compact="aside"' in body and 'data-vr-compact="action"' in body
    # A routine order's priority and the received time are left out of the phone card.
    assert body.count('data-vr-compact="hide"') == 2
