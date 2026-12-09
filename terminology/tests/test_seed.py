"""The demonstration seed of the code maps (core.seeding, run by seed_demo): maps added once, each
in its own savepoint, marked as demonstration values, in the invented code system, with nothing in
the future at any hour in any zone (rules 23 and 24), and the pages that show them (rule 24).

Synthetic data only. TERMINOLOGY_TEST_CLOCK (the autouse pinned_clock fixture of conftest) moves
the clock of every test here when it is set.
"""

import html
import io
from datetime import timedelta

import pytest
from django.core.management import call_command

import core.seeding
from accounts.models import User
from animals.models import Breed, Species
from animals.services import update_species
from catalog.models import Component, Test, Unit
from core.models import AuditEvent
from terminology import seed, services
from terminology.models import CodeMap
from terminology.tests.pages import LIST, content, detail

pytestmark = pytest.mark.django_db
FULL_SEEDS = core.seeding.SEED_APPS


@pytest.fixture(autouse=True)
def passwords(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")


def run_seed(monkeypatch, apps=FULL_SEEDS):
    """seed_demo over `apps`; returns what it printed."""
    monkeypatch.setattr(core.seeding, "SEED_APPS", apps)
    out = io.StringIO()
    call_command("seed_demo", verbosity=0, stdout=out)
    return out.getvalue()


def without_maps(monkeypatch):
    return run_seed(monkeypatch, tuple(app for app in FULL_SEEDS if app != "terminology"))


def seeded_maps():
    return {(m.local_kind, m.local_code, m.code): m for m in CodeMap.objects.all()}


def configuration():
    """What the laboratory configured, for proof the map seed changed none of it."""
    return (
        sorted(Species.objects.values_list("code", "is_active", "revision")),
        sorted(Breed.objects.values_list("species__code", "name", "is_active", "revision")),
        sorted(Unit.objects.values_list("code", "is_active", "revision")),
        sorted(Test.objects.values_list("code", "is_active", "revision")),
        sorted(Component.objects.values_list("code", "is_active", "revision")),
        AuditEvent.objects.exclude(object_type__startswith="terminology.").count(),
    )


def test_the_seed_adds_the_demonstration_maps_once(monkeypatch):
    first_day = services.today()
    output = run_seed(monkeypatch)
    last_day = services.today()
    maps = list(CodeMap.objects.all())
    assert len(maps) == len(seed.DEMO_MAPS) + 1  # and the earlier HORSE map
    assert "Left out" not in output
    # Every one is a demonstration value in the invented system, under a code that says so.
    assert all(m.is_demo for m in maps)
    assert {m.system for m in maps} == {services.DEMO_SYSTEM}
    assert "invented" in services.DEMO_SYSTEM
    assert all(m.code.startswith("DEMO-") for m in maps)
    assert all(m.note == seed.NOTE for m in maps)
    # Written through the audited service as the demonstration's supervisor.
    created = AuditEvent.objects.filter(action="codemap.created")
    assert created.count() == len(maps)
    assert {e.actor.username for e in created} == {seed.SEED_ACTOR}
    assert {e.reason for e in created} == {seed.REASON}
    assert all(e.after["is_demo"] is True for e in created)
    assert {m.created_by.username for m in maps} == {seed.SEED_ACTOR}
    # Every kind of map the product offers a code for is shown.
    kinds = {m.local_kind for m in maps}
    assert kinds == {"species", "specimen_type", "test", "component", "unit", "choice_value"}
    # Thirty days before the laboratory's day (which may turn over while the seed runs).
    starts = {m.valid_from for m in CodeMap.objects.filter(valid_to__isnull=True)}
    assert starts <= {first_day - timedelta(days=30), last_day - timedelta(days=30)}


def test_nothing_starts_after_the_laboratorys_today(monkeypatch):
    run_seed(monkeypatch)
    day = services.today()
    assert not CodeMap.objects.filter(valid_from__gt=day).exists()
    assert all(
        services.status(m, day)[0] in ("in_use", "ended") for m in CodeMap.objects.all()
    )  # none is scheduled
    starts = {m.valid_from for m in CodeMap.objects.filter(valid_to__isnull=True)}
    assert starts == {day - timedelta(days=30)}
    assert all(m.valid_to is None or m.valid_to <= day for m in CodeMap.objects.all())


@pytest.mark.parametrize(
    "zone", ["Pacific/Kiritimati", "Pacific/Pago_Pago", "UTC", "America/New_York", "Asia/Kolkata"]
)
def test_the_seed_runs_in_any_zone_with_nothing_in_the_future(monkeypatch, settings, zone):
    settings.TIME_ZONE = zone
    run_seed(monkeypatch)
    day = services.today()
    assert CodeMap.objects.count() == len(seed.DEMO_MAPS) + 1
    assert not CodeMap.objects.filter(valid_from__gt=day).exists()
    assert not any(services.status(m, day)[0] == "scheduled" for m in CodeMap.objects.all())


def test_horse_has_one_map_that_ended_and_another_in_use(monkeypatch):
    run_seed(monkeypatch)
    day = services.today()
    horse = list(CodeMap.objects.filter(local_kind="species", local_code="HORSE"))
    assert sorted(services.status(m, day)[0] for m in horse) == ["ended", "in_use"]
    ended = next(m for m in horse if services.status(m, day)[0] == "ended")
    current = next(m for m in horse if services.status(m, day)[0] == "in_use")
    assert ended.valid_to <= current.valid_from  # one after the other, never both in use
    assert ended.system_release == seed.EARLIER_RELEASE
    assert current.system_release == seed.RELEASE
    assert ended.valid_from < ended.valid_to <= day
    # The answer for today is the current one; for a day in the earlier map's time, the earlier.
    from terminology.selectors import code_for

    assert code_for("species", "HORSE", system=services.DEMO_SYSTEM, on=day) == current
    assert (
        code_for(
            "species", "HORSE", system="demonstration CODE system (INVENTED)", on=ended.valid_from
        )
        == ended
    )


def test_the_seed_changes_no_configuration(monkeypatch):
    without_maps(monkeypatch)
    configured = configuration()
    run_seed(monkeypatch)
    assert CodeMap.objects.exists()
    assert configuration() == configured


def test_the_seed_leaves_a_second_run_alone(monkeypatch):
    run_seed(monkeypatch)
    before = (
        sorted(CodeMap.objects.values_list("pk", "code", "revision")),
        AuditEvent.objects.count(),
    )
    output = run_seed(monkeypatch)
    after = (
        sorted(CodeMap.objects.values_list("pk", "code", "revision")),
        AuditEvent.objects.count(),
    )
    assert after[0] == before[0]
    assert "Left out" not in output
    assert AuditEvent.objects.filter(action="codemap.created").count() == len(before[0])


def test_the_seed_adds_nothing_where_the_laboratory_has_maps_of_its_own(monkeypatch, add_map):
    without_maps(monkeypatch)
    add_map(local_code="DOG", system="LOINC", code="OWN-1")
    own = AuditEvent.objects.count()
    output = run_seed(monkeypatch)
    assert list(CodeMap.objects.values_list("code", flat=True)) == ["OWN-1"]
    assert AuditEvent.objects.count() == own and "Left out" not in output


def test_a_retired_record_leaves_its_maps_out_and_the_rest_stand(monkeypatch):
    without_maps(monkeypatch)
    supervisor = User.objects.get(username=seed.SEED_ACTOR)
    horse = Species.objects.get(code="HORSE")
    update_species(
        actor=supervisor,
        species_id=horse.pk,
        expected_revision=horse.revision,
        reason="Retired for the test",
        is_active=False,
    )
    configured = configuration()
    output = run_seed(monkeypatch)
    codes = {(m.local_kind, m.local_code) for m in CodeMap.objects.all()}
    assert ("species", "HORSE") not in codes
    assert CodeMap.objects.count() == len(seed.DEMO_MAPS) + 1 - 2  # the HORSE pair is left out
    assert {("species", "DOG"), ("species", "CAT"), ("unit", "G-DL")} <= codes
    assert "Left out 2 demonstration code maps whose record the laboratory does not have" in output
    assert "or has retired." in output
    # Nothing the laboratory configured was touched: the retired species is still retired.
    assert configuration() == configured
    assert not Species.objects.get(code="HORSE").is_active


def test_a_missing_record_leaves_its_map_out_and_says_how_many(monkeypatch):
    without_maps(monkeypatch)
    with_missing = (
        ("species", "NO-SUCH-SPECIES", "DEMO-MISSING-1", "Missing (demonstration term)"),
        ("breed", "DOG/NO-SUCH-BREED", "DEMO-MISSING-2", "Missing (demonstration term)"),
        *seed.DEMO_MAPS,
    )
    monkeypatch.setattr(seed, "DEMO_MAPS", with_missing)
    output = run_seed(monkeypatch)
    assert CodeMap.objects.count() == len(with_missing) - 2 + 1
    assert not CodeMap.objects.filter(local_code__startswith="NO-SUCH").exists()
    assert "Left out 2 demonstration code maps whose record the laboratory does not have" in output


def test_one_left_out_map_says_it_in_the_singular(monkeypatch):
    without_maps(monkeypatch)
    monkeypatch.setattr(
        seed, "DEMO_MAPS", (("species", "NO-SUCH", "DEMO-X-1", "x"), *seed.DEMO_MAPS)
    )
    output = run_seed(monkeypatch)
    assert "Left out 1 demonstration code map whose record" in output


def test_a_map_the_laboratorys_rules_refuse_falls_alone(monkeypatch):
    """Each map is added in its own savepoint: one refused (a code the service will not take)
    leaves out that map only, and says so."""
    without_maps(monkeypatch)
    refused = ("species", "DOG", "DEMO-BAD\tCODE", "Refused")  # a tab does not print
    monkeypatch.setattr(seed, "DEMO_MAPS", (refused, *seed.DEMO_MAPS))
    output = run_seed(monkeypatch)
    codes = list(CodeMap.objects.values_list("code", flat=True))
    assert "DEMO-BAD\tCODE" not in codes
    assert "DEMO-SP-0001" in codes  # the real DOG map, which came after, was added
    assert CodeMap.objects.count() == len(seed.DEMO_MAPS) - 1 + 1
    assert "Left out 1 demonstration code map" in output


def test_a_record_that_is_missing_does_not_stop_the_seed_when_no_record_exists_at_all(monkeypatch):
    """A laboratory with none of the demonstration's records: every map is left out, none is
    written, the seed says how many and does not fail."""
    monkeypatch.setattr(core.seeding, "SEED_APPS", ("clients", "terminology"))
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    out = io.StringIO()
    call_command("seed_demo", verbosity=0, stdout=out)
    assert not CodeMap.objects.exists()
    assert f"Left out {len(seed.DEMO_MAPS) + 1} demonstration code maps" in out.getvalue()


# --- What the pages show of them (rule 24) -------------------------------------------------------


def test_every_seeded_map_is_marked_on_the_list(client, monkeypatch, make_user):
    run_seed(monkeypatch)
    client.force_login(make_user("reader", "technologist"))
    response = client.get(LIST, {"per_page": 25})
    body = html.unescape(content(response))
    maps = CodeMap.objects.count()
    assert len(response.context["page_obj"]) == maps
    assert body.count(services.DEMO_MARK) == maps
    assert services.DEMO_SYSTEM in body


def test_a_seeded_maps_page_and_its_other_maps_are_marked(client, monkeypatch, make_user):
    run_seed(monkeypatch)
    client.force_login(make_user("reader", "technologist"))
    for code_map in CodeMap.objects.filter(local_code="HORSE"):
        body = html.unescape(content(client.get(detail(code_map))))
        assert "invented for the demonstration" in body
        # The page's own mark and the other map's mark in the table of other maps.
        assert body.count(services.DEMO_MARK) >= 3, code_map.code
        assert code_map.code in body


def test_the_seeded_maps_name_the_record_they_point_at(client, monkeypatch, make_user):
    run_seed(monkeypatch)
    client.force_login(make_user("reader", "technologist"))
    dog = CodeMap.objects.get(code="DEMO-SP-0001")
    body = html.unescape(content(client.get(detail(dog))))
    assert "Dog" in body and "no record with this code yet" not in body
