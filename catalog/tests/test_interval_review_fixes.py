"""Cases beside each fix of the reference-interval review (RI-01 to RI-16), on synthetic records.
The review's own reproductions are the test_review_interval_*.py files."""

import datetime
import html
import io
import re

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from animals.models import Species
from catalog import intervals
from catalog.interval_forms import IntervalForm, IntervalPreviewForm, whole_number
from catalog.interval_models import ReferenceInterval
from catalog.intervals import (
    END_NEAR,
    ISOLATION,
    NO_UNIT,
    UNCLAIMED,
    UnitShown,
    create_interval,
    update_interval,
)
from catalog.lab_tests import update_component
from catalog.models import Unit
from core.models import AuditEvent

from . import test_interval_database_rules as db_rules
from .test_interval_database_rules import raw_insert

setting = db_rules.setting

pytestmark = pytest.mark.django_db
UNITS_SHOWN_INPUT = re.compile(r'<input\b[^>]*\bname="units_shown"[^>]*>')


def units_shown_from(response):
    """The add form's units_shown as the rendered page draws it (the hidden input's value):
    what a browser posts back with the component it shows."""
    tag = UNITS_SHOWN_INPUT.search(response.content.decode()).group(0)
    value = re.search(r'\bvalue="([^"]*)"', tag)
    return html.unescape(value.group(1)) if value else ""


def db_today():
    with connection.cursor() as cursor:
        cursor.execute("SELECT CURRENT_DATE")
        return cursor.fetchone()[0]


def add(setting, **details):
    details.setdefault("low", "1")
    details.setdefault("source", "Synthetic study")
    details.setdefault("valid_from", db_today() - datetime.timedelta(days=30))
    details.setdefault("unit_shown", UNCLAIMED)  # a test factory: it says it claims no unit
    return create_interval(
        actor=setting["keeper"],
        component=setting["wbc"],
        species=setting["dog"],
        **details,
    )


def sql(statement, params=()):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(statement, params)


# RI-01: the unit the form showed


def test_the_service_saves_nothing_when_the_unit_shown_is_not_the_components(setting):
    other = Unit.objects.create(code="G-L", symbol="×10⁹/L")
    with pytest.raises(ValidationError, match="unit is now ×10³/µL") as refused:
        add(setting, unit_shown=UnitShown(other.pk, other.revision))
    assert "component" in refused.value.message_dict
    with pytest.raises(ValidationError, match="unit is now"):
        add(setting, unit_shown=NO_UNIT)  # the form showed no unit
    assert not ReferenceInterval.objects.exists()
    unit = setting["unit"]
    assert add(setting, unit_shown=UnitShown(unit.pk, unit.revision)).unit == unit


@pytest.mark.parametrize("claim", ["id", "none", "without-revision"])
def test_an_incomplete_claim_is_no_claim(setting, claim):
    """R3-03: a claim for numbers a person typed carries the unit's revision; a bare id, None,
    or a UnitShown without its revision is refused before anything is read."""
    unit = setting["unit"]
    with pytest.raises(TypeError):
        add(
            setting,
            unit_shown={
                "id": lambda: unit.pk,
                "none": lambda: None,
                "without-revision": lambda: UnitShown(unit.pk),
            }[claim](),
        )
    assert not ReferenceInterval.objects.exists()


def test_a_post_naming_the_component_alone_is_refused_and_redrawn_with_its_unit(client, setting):
    """R2-01: the claim is required. A post naming the component by id alone saves nothing,
    keeps what was typed, names the unit as it now is, and the form drawn again carries that
    unit's wording, so the next save claims it."""
    client.force_login(setting["keeper"])
    data = {
        "component": setting["wbc"].pk,
        "species": setting["dog"].pk,
        "low": "1",
        "source": "Synthetic",
        "valid_from": "2026-01-01",
    }
    response = client.post(reverse("catalog:interval-create"), data)
    assert response.status_code == 200
    form = response.context["form"]
    assert "unit is now ×10³/µL" in form.errors["component"][0]
    assert form["low"].value() == "1"
    unit = setting["unit"]
    assert form["units_shown"].value() == f"{unit.pk}:{unit.revision}"
    assert not ReferenceInterval.objects.exists()
    again = data | {
        "component": f"{setting['wbc'].pk}:{unit.pk}",
        "units_shown": units_shown_from(response),
    }
    assert client.post(reverse("catalog:interval-create"), again).status_code == 302


def test_a_claim_without_the_units_wording_is_refused_even_after_a_page_showed_it(client, setting):
    """The post must carry units_shown for the chosen unit: nothing about what a page showed is
    kept elsewhere (no session), so a post without it is refused like a bare component id, and
    the form drawn again carries the wording that the next post claims."""
    client.force_login(setting["keeper"])
    unit = setting["unit"]
    shown = client.get(reverse("catalog:interval-create"))
    assert units_shown_from(shown) == f"{unit.pk}:{unit.revision}"
    data = {
        "component": f"{setting['wbc'].pk}:{unit.pk}",
        "species": setting["dog"].pk,
        "low": "1",
        "source": "Synthetic",
        "valid_from": "2026-01-01",
    }
    refused = client.post(reverse("catalog:interval-create"), data)
    assert "unit is now ×10³/µL" in refused.context["form"].errors["component"][0]
    assert not ReferenceInterval.objects.exists()
    assert not any(key.startswith("catalog.") for key in client.session.keys())
    again = data | {"units_shown": units_shown_from(refused)}
    assert client.post(reverse("catalog:interval-create"), again).status_code == 302


def test_a_stale_units_shown_is_refused_even_with_the_page_last_drawn_current(client, setting):
    """The posted wording wins over the session's: a form opened before a correction is refused
    though a later page showed the corrected unit."""
    from catalog.services import update_unit

    client.force_login(setting["keeper"])
    unit = setting["unit"]
    old = f"{unit.pk}:{unit.revision}"
    update_unit(
        actor=setting["keeper"],
        unit_id=unit.pk,
        expected_revision=unit.revision,
        reason="Correct the symbol",
        symbol="×10^3/µL",
    )
    client.get(reverse("catalog:interval-create"))  # another page shows the corrected unit
    data = {
        "component": f"{setting['wbc'].pk}:{unit.pk}",
        "units_shown": old,
        "species": setting["dog"].pk,
        "low": "1",
        "source": "Synthetic",
        "valid_from": "2026-01-01",
    }
    response = client.post(reverse("catalog:interval-create"), data)
    assert "unit is now ×10^3/µL" in response.context["form"].errors["component"][0]
    assert not ReferenceInterval.objects.exists()


@pytest.mark.parametrize("value", ["abc", "1:x", ":", "²", "999999:1"])
def test_a_component_value_that_names_no_offered_component_is_a_field_error(setting, value):
    form = IntervalForm({"component": value, "species": setting["dog"].pk, "low": "1"})
    assert "component" in form.errors


# RI-02: READ COMMITTED only


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_saving_at_a_stricter_isolation_is_refused_by_service_and_database(setting, isolation):
    kept = add(setting)
    for attempt in (
        lambda: add(setting, sex="male"),
        lambda: update_interval(
            actor=setting["keeper"],
            interval_id=kept.pk,
            expected_revision=1,
            reason="x",
            source="Other",
        ),
    ):
        with pytest.raises(ValidationError, match=re.escape(ISOLATION[:40])):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
                attempt()
    with pytest.raises(DatabaseError, match="READ COMMITTED"):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
            raw_insert(setting, sex="female")
    assert ReferenceInterval.objects.count() == 1


# RI-03 and RI-04: the database's own date


def test_the_database_lets_an_end_be_set_from_its_yesterday_on(setting):
    kept = add(setting)
    with pytest.raises(IntegrityError, match="not set earlier than yesterday"):
        sql(
            "UPDATE catalog_referenceinterval SET valid_to = %s WHERE id = %s",
            [db_today() - datetime.timedelta(days=2), kept.pk],
        )
    ReferenceInterval.objects.filter(pk=kept.pk).update(
        valid_to=db_today() - datetime.timedelta(days=1)
    )


@pytest.mark.parametrize(("days", "moves"), [(1, False), (2, True), (0, False), (-5, False)])
def test_the_database_moves_an_end_only_two_or_more_days_ahead(setting, days, moves):
    end = db_today() + datetime.timedelta(days=days)
    kept = add(setting, valid_to=end)
    try:
        ReferenceInterval.objects.filter(pk=kept.pk).update(
            valid_to=end + datetime.timedelta(days=30)
        )
    except IntegrityError as exc:
        assert "no longer moves" in str(exc)
        moved = False
    else:
        moved = True
    assert moved == moves


def test_the_service_says_why_when_the_database_will_not_move_a_near_end(setting, monkeypatch):
    """The laboratory's day may be the database's yesterday (a western zone after midnight UTC):
    an end on the database's tomorrow has not been reached for the laboratory, so the service
    allows moving it, and the database, unsure, refuses. The person sees why."""
    monkeypatch.setattr(intervals, "today", lambda: db_today() - datetime.timedelta(days=1))
    kept = add(setting, valid_to=db_today() + datetime.timedelta(days=1))
    with pytest.raises(ValidationError) as refused:
        update_interval(
            actor=setting["keeper"],
            interval_id=kept.pk,
            expected_revision=1,
            reason="Later",
            valid_to=db_today() + datetime.timedelta(days=20),
        )
    assert refused.value.message_dict == {"valid_to": [END_NEAR]}
    kept.refresh_from_db()
    assert kept.revision == 1
    assert not AuditEvent.objects.filter(action="referenceinterval.updated").exists()


def test_a_component_unit_change_waits_a_day_after_an_end_in_both_paths(setting):
    """An end on the database's UTC date has not been reached everywhere: the database refuses
    the unit change. The service decides from the laboratory's day (R2-11: either expectation is
    computed from its own clock, so this holds at any hour): when the laboratory has reached that
    end, it says the unit can change from tomorrow; when its day is still before it, the
    interval has not ended."""
    other = Unit.objects.create(code="G-L", symbol="×10⁹/L")
    end = db_today()
    add(setting, valid_to=end)
    expected = intervals.UNIT_ENDED_LATELY if end <= intervals.today() else intervals.UNIT_IN_USE
    with pytest.raises(ValidationError, match=re.escape(expected)):
        update_component(
            actor=setting["keeper"],
            component_id=setting["wbc"].pk,
            expected_revision=1,
            reason="x",
            unit=other,
        )
    with pytest.raises(IntegrityError, match="has not ended"):
        sql(
            "UPDATE catalog_component SET unit_id = %s WHERE id = %s",
            [other.pk, setting["wbc"].pk],
        )


# RI-05: the laboratory's day


@pytest.mark.parametrize("thread_zone", ["UTC", "Asia/Tokyo", "Pacific/Honolulu"])
def test_today_is_the_settings_day_whatever_the_thread_zone(settings, monkeypatch, thread_zone):
    settings.TIME_ZONE = "America/New_York"
    stamp = datetime.datetime(2026, 1, 15, 1, 30, tzinfo=datetime.UTC)
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    with timezone.override(thread_zone):
        assert intervals.today() == datetime.date(2026, 1, 14)


def test_status_and_filters_read_the_laboratory_day(setting, settings, monkeypatch, client):
    kept = add(setting, valid_to=db_today())
    settings.TIME_ZONE = "UTC"
    stamp = datetime.datetime.combine(db_today(), datetime.time(12), tzinfo=datetime.UTC)
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    with timezone.override("Pacific/Honolulu"):  # still the day before there
        assert kept.state[0] == "ended"
        client.force_login(setting["keeper"])
        listed = client.get(reverse("catalog:interval-list"), {"status": "ended"})
        assert list(listed.context["page_obj"]) == [kept]


# RI-06 and RI-12: what the database refuses


@pytest.mark.parametrize(
    "columns",
    [
        {"low": "Infinity"},
        {"high": "-Infinity"},
        {"low": "NaN"},
        {"age_under_days": "NaN", "age_under_unit": "days"},
        {"age_from_unit": "days"},
        {"age_under_unit": "weeks"},
    ],
)
def test_non_finite_numbers_and_units_without_an_age_are_refused(setting, columns):
    with pytest.raises((IntegrityError, DatabaseError)):
        raw_insert(setting, **columns)


@pytest.mark.parametrize("bound", ["age_from", "age_under"])
def test_the_service_and_form_refuse_an_age_unit_without_an_age(setting, bound):
    with pytest.raises(ValidationError) as refused:
        add(setting, **{f"{bound}_unit": "years"})
    assert bound in refused.value.message_dict
    form = IntervalForm({f"{bound}_unit": "years"})
    assert bound in form.errors


# RI-07 and RI-13: the preview


def test_the_preview_offers_retired_records_marked(setting, client):
    dog = setting["dog"]
    Species.objects.filter(pk=dog.pk).update(is_active=False)
    form = IntervalPreviewForm()
    labels = [label for _value, label in form.fields["species"].choices]
    assert "Dog (retired)" in labels


def test_the_preview_accepts_the_neutered_sexes_where_the_species_uses_them(setting, client):
    client.force_login(setting["keeper"])
    response = client.get(
        reverse("catalog:interval-preview"),
        {"test": setting["wbc"].test_id, "species": setting["dog"].pk, "sex": "female_spayed"},
    )
    assert not response.context["form"].errors


# RI-08: conflicts name demonstration values


def test_a_conflict_with_a_laboratory_interval_carries_no_demonstration_mark(setting):
    add(setting)
    with pytest.raises(ValidationError) as refused:
        add(setting)
    assert "Demonstration values" not in str(refused.value)
    demo = add(setting, sex="male", is_demo=True)
    with pytest.raises(ValidationError, match=r"\(Demonstration values\)"):
        add(setting, sex="male")
    assert demo.is_demo


# RI-10: the seed and the laboratory's own edits


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")


def test_the_seed_leaves_out_what_the_laboratory_refuses_and_reports_it(demo_env, monkeypatch):
    """A demonstration seeded before intervals, whose cats the laboratory has since retired: the
    seed adds the dogs' intervals, leaves out the cats', and says how many it left out."""
    from django.core.management import call_command

    import catalog.demo_intervals as demo_intervals
    from core.seeding import SeedContext

    monkeypatch.setattr(demo_intervals, "seed_reference_intervals", lambda ctx: None)
    call_command("seed_demo", verbosity=0)
    monkeypatch.undo()
    cat = Species.objects.get(code="CAT")
    Species.objects.filter(pk=cat.pk).update(is_active=False)
    out = io.StringIO()
    with transaction.atomic():
        demo_intervals.seed_reference_intervals(SeedContext(password="unused", stdout=out))
    cats = sum(1 for row in demo_intervals.DEMO_INTERVALS if row[2] == "CAT") + 2  # K, twice
    assert not ReferenceInterval.objects.filter(species=cat).exists()
    assert ReferenceInterval.objects.filter(is_demo=True).count() == 35 - cats
    assert f"{cats} of 35 demonstration intervals left out" in out.getvalue()
    Species.objects.filter(pk=cat.pk).update(is_active=True)
    assert not Species.objects.get(pk=cat.pk).reference_intervals.exists()


def test_the_seed_skips_an_interval_that_conflicts_with_the_laboratorys(demo_env, monkeypatch):
    from django.core.management import call_command

    import catalog.demo_intervals as demo_intervals
    from accounts.models import User
    from catalog.models import Component
    from core.seeding import SeedContext

    monkeypatch.setattr(demo_intervals, "seed_reference_intervals", lambda ctx: None)
    call_command("seed_demo", verbosity=0)
    monkeypatch.undo()
    supervisor = User.objects.get(username="demo_supervisor")
    dog = Species.objects.get(code="DOG")
    potassium = Component.objects.get(test__code="CHEM", code="K")
    # The seed adds only into an empty table; this test adds the laboratory's interval inside
    # the seed's own run, just before the seed reaches it, as an upgrade could find it.
    real_create = demo_intervals.create_interval
    added = {}

    def create_first_the_laboratorys(**kwargs):
        if not added:
            added["lab"] = real_create(
                actor=supervisor,
                component=potassium,
                unit_shown=UnitShown(potassium.unit_id, potassium.unit.revision),
                species=dog,
                low="3.0",
                high="6.0",
                source="The laboratory's own study",
                valid_from=db_today() - datetime.timedelta(days=900),
            )
        return real_create(**kwargs)

    monkeypatch.setattr(demo_intervals, "create_interval", create_first_the_laboratorys)
    out = io.StringIO()
    with transaction.atomic():
        demo_intervals.seed_reference_intervals(SeedContext(password="unused", stdout=out))
    lab = added["lab"]
    lab.refresh_from_db()
    assert (lab.source, lab.is_demo, lab.valid_to, lab.revision) == (
        "The laboratory's own study",
        False,
        None,
        1,
    )
    assert not ReferenceInterval.objects.filter(
        component=potassium, species=dog, is_demo=True
    ).exists()
    assert ReferenceInterval.objects.filter(is_demo=True).count() == 35 - 1
    assert "1 of 35 demonstration intervals left out" in out.getvalue()


# RI-14 and RI-15: values the field cannot hold, and negative zero


@pytest.mark.parametrize(
    ("field", "value"),
    [("low", "1e1000"), ("high", "-1E+999999"), ("low", "1E+12"), ("age_from", "1e1000")],
)
def test_numbers_too_large_are_field_errors(setting, field, value):
    details = {field: value}
    if field == "age_from":
        details["age_from_unit"] = "years"
    with pytest.raises(ValidationError) as refused:
        add(setting, **details)
    assert field in refused.value.message_dict


def test_the_largest_whole_limit_and_an_exponent_within_it_are_kept(setting):
    kept = add(setting, low="1E+11", high="999999999999")
    kept.refresh_from_db()
    assert (str(kept.low), str(kept.high)) == ("100000000000", "999999999999")


@pytest.mark.parametrize("value", ["-0", "-0.0", "-0.000000"])
def test_negative_zero_is_zero_in_the_record_and_its_audit(setting, value):
    kept = add(setting, low=value, high="1")
    kept.refresh_from_db()
    assert not kept.low.is_signed()
    event = AuditEvent.objects.get(object_id=str(kept.pk))
    assert event.after["low"] == str(kept.low)


def test_a_negative_zero_age_is_zero(setting):
    kept = add(setting, age_from="-0", age_from_unit="years", age_under=1, age_under_unit="years")
    assert not kept.age_from_days.is_signed()


# RI-16: whole numbers from queries and posts


@pytest.mark.parametrize(
    ("value", "number"),
    # The frame's parser (core.ids): ASCII digits only, at most 19, no spaces.
    [
        ("12", 12),
        (" 7 ", None),
        ("²", None),
        ("٣", None),
        ("12a", None),
        ("-1", None),
        ("", None),
        ("9" * 20, None),
    ],
)
def test_whole_number_takes_ascii_digits_only(value, number):
    assert whole_number(value) == number


@pytest.mark.parametrize("value", ["٣", "1.0", "-1"])
def test_the_add_page_ignores_any_prefill_that_is_not_ascii_digits(client, setting, value):
    client.force_login(setting["keeper"])
    response = client.get(reverse("catalog:interval-create"), {"component": value})
    assert response.status_code == 200
    assert not response.context["form"]["component"].value()


@pytest.mark.parametrize("value", ["٣", "1.5", " "])
def test_the_edit_page_answers_a_bad_revision_with_a_form_error(client, setting, value):
    kept = add(setting)
    client.force_login(setting["keeper"])
    response = client.post(
        reverse("catalog:interval-edit", args=[kept.pk]),
        {"source": "Other", "reason": "x", "expected_revision": value, "valid_to": ""},
    )
    assert response.status_code == 200
    # Django's IntegerField reads ٣ as 3, which is then a stale revision: a form error either way.
    assert response.context["form"].errors
    kept.refresh_from_db()
    assert (kept.source, kept.revision) == ("Synthetic study", 1)


# The catalog's lock order: what PostgreSQL may still raise is not a server error on a page.


@pytest.mark.parametrize("sqlstate", ["40P01", "40001"])
@pytest.mark.parametrize("page", ["create", "edit"])
def test_a_deadlock_or_serialization_failure_keeps_the_input(
    client, setting, monkeypatch, sqlstate, page
):
    from catalog import interval_views

    class Cause(Exception):
        pass

    def fail(**kwargs):
        cause = Cause()
        cause.sqlstate = sqlstate
        raise DatabaseError("simulated") from cause

    kept = add(setting)
    client.force_login(setting["keeper"])
    unit = setting["unit"]
    if page == "create":
        monkeypatch.setattr(interval_views.intervals, "create_interval", fail)
        url = reverse("catalog:interval-create")
        data = {
            "component": f"{setting['wbc'].pk}:{unit.pk}",
            "units_shown": f"{unit.pk}:{unit.revision}",
            "species": setting["dog"].pk,
            "sex": "male",
            "low": "1.25",
            "source": "Synthetic",
            "valid_from": "2026-01-01",
        }
        typed = ("low", "1.25")
    else:
        monkeypatch.setattr(interval_views.intervals, "update_interval", fail)
        url = reverse("catalog:interval-edit", args=[kept.pk])
        data = {"source": "Typed source", "reason": "x", "expected_revision": 1, "valid_to": ""}
        typed = ("source", "Typed source")
    response = client.post(url, data)
    assert response.status_code == 200
    form = response.context["form"]
    assert interval_views.SAVED_MEANWHILE in form.non_field_errors()
    assert form[typed[0]].value() == typed[1]


# The claim on a redrawn form (round 3): told, then saved; never replaced silently.


def test_a_redraw_for_another_error_keeps_the_posted_claim(client, setting):
    client.force_login(setting["keeper"])
    page = client.get(reverse("catalog:interval-create"))
    posted = {
        "component": f"{setting['wbc'].pk}:{setting['unit'].pk}",
        "units_shown": units_shown_from(page) + " 999999:4",  # an extra unit, kept as posted
        "species": setting["dog"].pk,
        "low": "1",
        "source": "",
        "valid_from": "2026-01-01",
    }
    response = client.post(reverse("catalog:interval-create"), posted)
    form = response.context["form"]
    assert "source" in form.errors and "component" not in form.errors
    assert units_shown_from(response) == posted["units_shown"]


def test_a_redraw_after_a_changed_unit_carries_the_current_claim_with_the_other_errors(
    client, setting
):
    from catalog.services import update_unit

    client.force_login(setting["keeper"])
    page = client.get(reverse("catalog:interval-create"))
    unit = setting["unit"]
    corrected = update_unit(
        actor=setting["keeper"],
        unit_id=unit.pk,
        expected_revision=unit.revision,
        reason="Correct the symbol",
        symbol="×10^3/µL",
    )
    posted = {
        "component": f"{setting['wbc'].pk}:{unit.pk}",
        "units_shown": units_shown_from(page),
        "species": setting["dog"].pk,
        "low": "1",
        "source": "",
        "valid_from": "2026-01-01",
    }
    response = client.post(reverse("catalog:interval-create"), posted)
    form = response.context["form"]
    assert {"source", "component"} <= set(form.errors)
    assert units_shown_from(response) == f"{unit.pk}:{corrected.revision}"
    retry = posted | {"source": "Synthetic", "units_shown": units_shown_from(response)}
    assert client.post(reverse("catalog:interval-create"), retry).status_code == 302


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("5:1 5:1", {5: 1}),
        ("5:1 5:2", {}),
        ("5:1 6:3 5:2", {6: 3}),
        ("5:x 5:1", {5: 1}),
    ],
)
def test_a_unit_given_two_revisions_is_no_claim(value, shown):
    from catalog.interval_forms import parse_units_shown

    assert parse_units_shown(value) == shown
