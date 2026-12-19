"""Third review (2026-12-10): results beside main's newer apps after the merge of 381d4ef.

Turnaround records an order's first completion by a trigger on its status: completing through
results.services.complete_order records it once, later result changes never rewrite it, and a
completed order leaves the overdue and due-today queues and counts on time or late. On the
accession's and the order's pages every region, link and control the results app adds has an
accessible name nothing else on the page has (AGENTS.md 5, docs/ui-standards.md section 3).
"""

from datetime import timedelta
from html.parser import HTMLParser

import pytest
from django.urls import reverse

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.order_fixtures import place
from results.models import OrderComment
from results.tests.conftest import complete, enter, write_comment
from turnaround.models import Completion
from turnaround.selectors import monthly_counts, order_deadline, scheduled_orders, section_deadlines
from turnaround.services import save_target

pytestmark = pytest.mark.django_db

FILLED = {"ALB": "4.0", "GLU": "5.00", "RATIO": "1", "NOTE": "Synthetic note."}


@pytest.fixture
def target(sup, panel):
    return save_target(actor=sup, test_code=panel.code, business_days=0, expected_revision=0)


def fill(tech, order, value):
    enter(tech, order, {**FILLED, "HW": value("NEG").pk})


# --- Turnaround ---------------------------------------------------------------------------------


def test_completion_is_recorded_once_and_never_rewritten(tech, sup, order, value, target):
    assert not Completion.objects.filter(order_id=order.pk).exists()
    fill(tech, order, value)
    assert not Completion.objects.filter(order_id=order.pk).exists()  # in progress is not done
    complete(tech, order)
    first = Completion.objects.get(order_id=order.pk)
    assert first.completed_at is not None

    enter(sup, order, {"ALB": "4.4"}, reason="Synthetic recheck after completion.")
    write_comment(sup, order, "Synthetic comment after completion.")
    write_comment(sup, order, "Synthetic comment, changed.", reason="Synthetic correction.")
    order.refresh_from_db()
    assert order.status == OrderStatus.COMPLETE
    assert list(Completion.objects.filter(order_id=order.pk).values_list("completed_at")) == [
        (first.completed_at,)
    ]
    assert OrderComment.objects.get(order=order).revision == 2


def test_a_completed_order_leaves_the_queues_and_counts_once(tech, sup, order, value, target):
    deadline = order_deadline(sup, order)
    due = deadline.due_day
    assert due is not None
    late_day = due + timedelta(days=3)

    def overdue_ids():
        return set(
            scheduled_orders(sup, deadline="overdue", today=late_day).values_list("pk", flat=True)
        )

    def due_today_ids():
        return set(scheduled_orders(sup, deadline="today", today=due).values_list("pk", flat=True))

    fill(tech, order, value)
    assert order.pk in overdue_ids() and order.pk in due_today_ids()
    assert section_deadlines(sup, today=late_day)["overdue"] == 1
    assert section_deadlines(sup, today=due)["due_today"] == 1
    month = OrderedTest.objects.get(pk=order.pk).accession.received_at.date()
    counts = [row for row in monthly_counts(sup, month) if row["test_code"] == "BIOPANEL"]
    assert [(row["total"], row["open_count"], row["on_time"] + row["late"]) for row in counts] == [
        (1, 1, 0)
    ]

    complete(tech, order)
    assert order.pk not in overdue_ids() and order.pk not in due_today_ids()
    assert section_deadlines(sup, today=late_day)["overdue"] == 0
    assert section_deadlines(sup, today=due)["due_today"] == 0
    counts = [row for row in monthly_counts(sup, month) if row["test_code"] == "BIOPANEL"]
    assert len(counts) == 1
    row = counts[0]
    assert (row["total"], row["open_count"], row["unknown_completion"]) == (1, 0, 0)
    assert row["on_time"] + row["late"] == 1

    # A change after completion leaves the report as it was.
    enter(sup, order, {"ALB": "4.4"}, reason="Synthetic recheck after completion.")
    again = [row for row in monthly_counts(sup, month) if row["test_code"] == "BIOPANEL"]
    assert again == counts


def test_the_results_worklist_drops_a_completed_order(client, tech, order, value, clinpath):
    client.force_login(tech)
    url = reverse("results:worklist", args=[clinpath.pk])
    order_url = reverse("results:order", args=[order.pk])
    fill(tech, order, value)
    assert f'href="{order_url}"' in client.get(url).content.decode()
    complete(tech, order)
    assert f'href="{order_url}"' not in client.get(url).content.decode()


# --- Accessible names ---------------------------------------------------------------------------


class Names(HTMLParser):
    """Accessible names of links, buttons and labelled regions, as a screen reader computes them
    for this markup: aria-label, else aria-labelledby, else the text (visually hidden text
    included, aria-hidden content left out)."""

    VOID = {"input", "img", "br", "hr", "meta", "link", "source", "col", "wbr"}

    def __init__(self, html):
        super().__init__()
        self.ids = {}
        self.items = []  # [kind, name or None, href, labelledby, text parts]
        self.stack = []  # (tag, item or None, hidden, id)
        self.feed(html)
        for item in self.items:
            if item[1] is None and item[3]:
                item[1] = " ".join(self.ids.get(part, "") for part in item[3].split())
            if item[1] is None:
                item[1] = "".join(item[4])
            item[1] = " ".join(item[1].split())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        hidden = attrs.get("aria-hidden") == "true" or any(h for _, _, h, _ in self.stack[-1:])
        item = None
        if tag == "a" and attrs.get("href"):
            item = ["link", attrs.get("aria-label"), attrs["href"], attrs.get("aria-labelledby")]
        elif tag == "button":
            item = ["button", attrs.get("aria-label"), "", attrs.get("aria-labelledby")]
        elif tag in ("section", "nav", "aside", "table", "form") or attrs.get("role") in (
            "region",
            "group",
        ):
            if attrs.get("aria-label") or attrs.get("aria-labelledby"):
                item = [
                    f"region:{tag}",
                    attrs.get("aria-label"),
                    "",
                    attrs.get("aria-labelledby"),
                ]
        if item is not None:
            item.append([])
            self.items.append(item)
        if tag in self.VOID:
            return
        self.stack.append((tag, item, hidden, attrs.get("id")))

    def handle_endtag(self, tag):
        if tag not in {entry[0] for entry in self.stack}:
            return  # a void element's end, or a stray end tag
        while self.stack:
            open_tag, item, hidden, ident = self.stack.pop()
            if ident:
                self.ids.setdefault(ident, "")
            if open_tag == tag:
                break

    def handle_data(self, data):
        if not self.stack or self.stack[-1][2]:
            return
        for _, item, _, ident in self.stack:
            if item is not None:
                item[4].append(data)
            if ident is not None:
                self.ids[ident] = self.ids.get(ident, "") + data

    def controls(self):
        return [(kind, name, href) for kind, name, href, _, _ in self.items if kind == "link"] + [
            (kind, name, href) for kind, name, href, _, _ in self.items if kind == "button"
        ]

    def regions(self):
        return [
            (kind, name, labelledby)
            for kind, name, _, labelledby, _ in self.items
            if kind.startswith("region:")
        ]


def clashes(names, ours):
    """Each control `ours` selects whose name another control of the page also has."""
    controls = names.controls()
    found = []
    for kind, name, href in controls:
        if not ours(href):
            continue
        others = [
            (k, h) for k, n, h in controls if n.lower() == name.lower() and (k, h) != (kind, href)
        ]
        duplicates = [c for c in controls if c == (kind, name, href)]
        if others or len(duplicates) > 1:
            found.append((name, href, others or "the same link twice"))
    return found


def region_clashes(names, heading_ids):
    """Each region or table the results app labels whose name another of its kind also has."""
    regions = names.regions()
    ours = [region for region in regions if region[2] in heading_ids]
    assert ours, f"no region labelled by {heading_ids}"
    found = []
    for kind, name, labelledby in ours:
        others = [
            r
            for r in regions
            if r[0] == kind and r[1].lower() == name.lower() and r[2] != labelledby
        ]
        if others:
            found.append((name, labelledby, others))
    return found


@pytest.fixture
def busy_accession(make_result_user, tech, sup, specimen, order, panel, chem, value):
    """An accession with two orders (results on one) and an account that sees every control."""
    place(tech, specimen, chem)
    fill(tech, order, value)
    write_comment(tech, order, "Synthetic comment.")
    return make_result_user("review3-admin", "admin")


def results_link(href):
    return href.startswith("/results/")


def test_the_accession_page_names_each_results_control_once(client, busy_accession, order):
    client.force_login(busy_accession)
    page = client.get(reverse("accessions:detail", args=[order.accession_id]))
    assert page.status_code == 200
    names = Names(page.content.decode())
    assert region_clashes(names, {"results-heading"}) == []
    found = clashes(names, results_link)
    assert found == [], "Results controls whose accessible name the page also gives others:\n" + (
        "\n".join(repr(entry) for entry in found)
    )


def test_the_order_page_names_each_results_control_once(client, busy_accession, order):
    client.force_login(busy_accession)
    page = client.get(reverse("accessions:order-detail", args=[order.pk]))
    assert page.status_code == 200
    names = Names(page.content.decode())
    assert region_clashes(names, {"order-results-heading"}) == []
    assert clashes(names, results_link) == []


def test_the_results_page_names_each_control_once(client, busy_accession, order):
    client.force_login(busy_accession)
    page = client.get(reverse("results:order", args=[order.pk]))
    assert page.status_code == 200
    names = Names(page.content.decode())
    assert clashes(names, results_link) == []
