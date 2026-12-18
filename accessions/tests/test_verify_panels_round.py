"""Verification of the panels review round (head 3e73da2): order_panel's arguments typed at the
boundary (F-03/F-04), and the panel an order came from on result entry and the worklists, as it
stood when ordered, with accessible names nothing else on the page has (F-02). Synthetic records
only."""

from html.parser import HTMLParser

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from accessions.order_models import OrderedTest
from accessions.orders import order_panel
from accessions.specimen_models import Specimen
from authorizations.tests.helpers import authorize
from catalog.models import Panel, Test
from catalog.panels import create_panel, update_panel
from core.models import AuditEvent

from .order_fixtures import shown

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db


@pytest.fixture
def screen(sup, chem, titre):
    return create_panel(actor=sup, code="SCREEN", name="Screening panel", tests=[chem, titre])


def _call(cs, specimen, chosen, **changes):
    current = Panel.objects.select_related("current_revision").get(pk=chosen.pk)
    values = {
        "actor": cs,
        "specimen_id": specimen.pk,
        "expected_revision": Specimen.objects.get(pk=specimen.pk).revision,
        "panel": chosen.pk,
        "panel_revision_shown": current.current_revision.number,
        "revisions_shown": shown(*Test.objects.filter(pk__in=current.current_revision.test_ids)),
    }
    values.update(changes)
    return lambda: order_panel(**values)


def test_order_panel_refuses_every_malformed_argument(cs, specimen, screen, chem):
    before = OrderedTest.objects.count(), AuditEvent.objects.count()
    bad = {
        "specimen_id": [str(specimen.pk), True, False, 0, None, chem, float(specimen.pk)],
        "expected_revision": ["1", True, None, 1.0],
        "panel": [str(screen.pk), True, False, 0, None, chem, 1.0],
        "panel_revision_shown": ["1", True, None, 1.0],
        "revisions_shown": [None, [], "x", {str(chem.pk): 1}, {chem.pk: "1"}, {chem.pk: True}],
        "priority": [None, 1, True, "urgent"],
        "requested_by": [None, 1, True, "someone"],
        "outside_reason": [1, True, ["x"]],
    }
    for field, values in bad.items():
        for value in values:
            with pytest.raises(ValidationError):
                _call(cs, specimen, screen, **{field: value})()
            assert (OrderedTest.objects.count(), AuditEvent.objects.count()) == before, (
                field,
                value,
            )
    assert len(_call(cs, specimen, screen, panel=screen)()) == 2  # a Panel record is taken


class _Names(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.names = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("a", "button"):
            self.stack.append([attrs.get("aria-label"), []])

    def handle_endtag(self, tag):
        if tag in ("a", "button") and self.stack:
            label, text = self.stack.pop()
            self.names.append(label or " ".join("".join(text).split()))

    def handle_data(self, data):
        for open_ in self.stack:
            open_[1].append(data)


def _unique_links(html):
    parser = _Names()
    parser.feed(html)
    names = [name for name in parser.names if name]
    return sorted({name for name in names if names.count(name) > 1})


def test_the_panel_shows_as_ordered_on_entry_and_worklists(client, cs, sup, specimen, screen, chem):
    orders = _call(cs, specimen, screen)()
    # Then the panel is renamed and given a new code? The code never changes; its name and
    # tests do. What the pages show is the code frozen in the order's panel revision.
    update_panel(
        actor=sup,
        panel_id=screen.pk,
        expected_revision=Panel.objects.get(pk=screen.pk).revision,
        reason="Renamed",
        name="Renamed screening panel",
        tests=[chem],
    )
    order = next(o for o in orders if o.test_id == chem.pk)
    order.refresh_from_db()
    assert order.panel_code == "SCREEN"
    authorize(sup, sup, test=chem)  # the entry page opens only with a personal grant
    client.force_login(sup)
    section = chem.section_id
    pages = {
        "accessions:worklist": reverse("accessions:worklist", args=[section]),
        "results:worklist": reverse("results:worklist", args=[section]),
        "results:order": reverse("results:order", args=[order.pk]),
        "results:enter": reverse("results:enter", args=[order.pk]),
    }
    for name, url in pages.items():
        response = client.get(url)
        assert response.status_code == 200, name
        html = response.content.decode()
        assert "SCREEN" in html, name
        assert "Renamed screening panel" not in html, name
        # The panel line is text, not a link; no link's name repeats with the panel in it, and
        # the panel line does not repeat (one per order shown).
        assert [d for d in _unique_links(html) if "SCREEN" in d or "anel" in d] == [], name
        assert html.count(">SCREEN<") == 1, (
            name
        )  # the chemistry order only; the titre is in serology


# --- Q-3: what reversing the catalog migrations needs in practice ------------------------------


def _migrate(targets=None):
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def _leaf(app):
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT max(name) FROM django_migrations WHERE app = %s", [app])
        return cursor.fetchone()[0]


@pytest.fixture
def back_to_latest():
    yield
    _migrate()


@pytest.mark.django_db(transaction=True)
def test_reversing_the_catalog_with_no_panel_is_refused_while_accessions_has_records(
    back_to_latest, receive, rex
):
    """The release note: reversing the catalog migrations needs no panel and no panel history
    and, since it reverses the accessions migrations first, an empty accessions app too."""
    from django.db import DatabaseError

    receive(animals=[rex])
    assert not Panel.objects.exists()
    from django.db import connection
    from django.db.migrations.recorder import MigrationRecorder

    # Take down only the empty migrations merging the catalog leaves (0015 joins 0009 and 0014,
    # 0016 joins 0010 to it, 0017 joins 0011, 0018 joins 0012): they would otherwise come down
    # before the refusal. The accessions guard on its tip (0062, merging the pooled specimens item
    # into 0061, which merges the many animals item into 0060, which merges the group subjects
    # item into 0059, which merges the add-on tests item into 0058, merging amended reports 0052
    # and official forms 0057) refuses before the titre, calculation, critical limit and culture
    # list migrations (catalog 0009 to 0012, results 0005 to 0008) are reached.
    _migrate([("catalog", "0014_official_forms")])
    leaves = _leaf("catalog"), _leaf("accessions")
    assert {
        ("catalog", "0008_panel_rules"),
        ("accessions", "0051_specimen_decided_at_index"),
    } <= set(MigrationRecorder(connection).applied_migrations())
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        _migrate([("catalog", "0006_reference_interval_rules")])
    assert (
        (_leaf("catalog"), _leaf("accessions"))
        == leaves
        == (
            "0014_official_forms",
            "0062_merge_0054_pool_records_0061_merge",
        )
    )
    _migrate()
    assert _leaf("catalog") == "0022_method_register_rules"
    assert _leaf("accessions") == leaves[1]
