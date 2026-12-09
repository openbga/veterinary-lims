"""Independent review (2026-12-08): the overlap rule and the end rules on every write path, at the
day boundary in several laboratory zones, and what the pages and help say about them.

Synthetic data only: invented codes (EX-...) in an invented system ("Example terms").
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path  # Ruled (F3)
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings  # Ruled (F3)
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, connections, transaction
from django.urls import reverse
from django.utils import timezone

from terminology import importing, selectors, services
from terminology.models import CodeMap

pytestmark = pytest.mark.django_db

SYSTEM = "Example terms"
COLUMNS = (
    "local_kind, local_code, system, code, display, system_release, valid_from, valid_to, note, "
    "is_demo, revision, created_at, created_by_id"
)
ROW = "(" + ", ".join(["%s"] * 13) + ")"


def utc_today():
    with connection.cursor() as cursor:
        cursor.execute("SELECT (now() AT TIME ZONE 'UTC')::date")
        return cursor.fetchone()[0]


def row(keeper, *, start, end=None, local="DOG", system=SYSTEM, code="EX-R", kind="species"):
    return [kind, local, system, code, "", "", start, end, "", False, 1, timezone.now(), keeper.pk]


def raw(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


def refused(sql, params=()):
    """The statement is refused by the database, and the test's transaction goes on."""
    with pytest.raises(DatabaseError):
        with transaction.atomic():
            raw(sql, params)


def insert(keeper, **given):
    raw(f"INSERT INTO terminology_codemap ({COLUMNS}) VALUES {ROW}", row(keeper, **given))
    return CodeMap.objects.order_by("-pk").first()


# --- Write paths that bypass the services --------------------------------------------------------


def test_one_statement_inserting_two_overlapping_maps_is_refused(keeper, day):
    a = row(keeper, start=day - timedelta(days=30))
    b = row(keeper, start=day - timedelta(days=10), code="EX-R2")
    refused(f"INSERT INTO terminology_codemap ({COLUMNS}) VALUES {ROW}, {ROW}", a + b)
    assert not CodeMap.objects.exists()


def test_bulk_create_of_two_overlapping_maps_is_refused(keeper, day):
    maps = [
        CodeMap(
            local_kind="species",
            local_code="DOG",
            system=system,
            code=code,
            valid_from=start,
            created_by=keeper,
        )
        for system, code, start in (
            (SYSTEM, "EX-1", day - timedelta(days=30)),
            ("EXAMPLE TERMS", "EX-2", day - timedelta(days=5)),
        )
    ]
    with pytest.raises(DatabaseError):
        with transaction.atomic():
            CodeMap.objects.bulk_create(maps)
    assert not CodeMap.objects.exists()


def test_an_upsert_that_moves_an_end_into_the_next_map_is_refused(keeper):
    u = utc_today()
    insert(keeper, start=u + timedelta(days=10), end=u + timedelta(days=20))
    insert(keeper, start=u + timedelta(days=20), code="EX-NEXT")
    proposed = row(keeper, start=u + timedelta(days=10), end=u + timedelta(days=10))
    refused(
        f"INSERT INTO terminology_codemap ({COLUMNS}) VALUES {ROW} "
        "ON CONFLICT (local_kind, local_code, lower(system), valid_from) "
        "DO UPDATE SET valid_to = %s",
        [*proposed, u + timedelta(days=30)],
    )
    assert sorted(CodeMap.objects.values_list("valid_to", flat=True), key=str) == sorted(
        [u + timedelta(days=20), None], key=str
    )


def test_an_upsert_that_inserts_an_overlapping_map_is_refused(keeper, day):
    insert(keeper, start=day - timedelta(days=30))
    refused(
        f"INSERT INTO terminology_codemap ({COLUMNS}) VALUES {ROW} ON CONFLICT DO NOTHING",
        row(keeper, start=day - timedelta(days=3), system="example TERMS"),
    )
    assert CodeMap.objects.count() == 1


def test_a_merge_that_inserts_an_overlapping_map_is_refused(keeper, day):
    insert(keeper, start=day - timedelta(days=30))
    refused(
        "MERGE INTO terminology_codemap AS t "
        f"USING (VALUES {ROW}) AS s(local_kind, local_code, system, code, display, "
        "system_release, valid_from, valid_to, note, is_demo, revision, created_at, "
        "created_by_id) "
        "ON t.local_kind = s.local_kind AND t.local_code = s.local_code "
        "AND lower(t.system) = lower(s.system) AND t.valid_from = s.valid_from::date "
        f"WHEN NOT MATCHED THEN INSERT ({COLUMNS}) VALUES (s.local_kind, s.local_code, s.system, "
        "s.code, s.display, s.system_release, s.valid_from::date, s.valid_to::date, s.note, "
        "s.is_demo, s.revision, s.created_at::timestamptz, s.created_by_id)",
        row(keeper, start=day - timedelta(days=3), code="EX-M"),
    )
    assert CodeMap.objects.count() == 1


def test_a_merge_that_moves_an_end_into_the_next_map_or_deletes_is_refused(keeper):
    u = utc_today()
    first = insert(keeper, start=u + timedelta(days=10), end=u + timedelta(days=20))
    insert(keeper, start=u + timedelta(days=20), code="EX-NEXT")
    refused(
        "MERGE INTO terminology_codemap AS t USING (SELECT %s::bigint AS id) AS s ON t.id = s.id "
        "WHEN MATCHED THEN UPDATE SET valid_to = %s",
        [first.pk, u + timedelta(days=25)],
    )
    refused(
        "MERGE INTO terminology_codemap AS t USING (SELECT %s::bigint AS id) AS s ON t.id = s.id "
        "WHEN MATCHED THEN DELETE",
        [first.pk],
    )
    first.refresh_from_db()
    assert first.valid_to == u + timedelta(days=20)


def test_orm_update_and_delete_paths_are_refused(keeper, day):
    ended = insert(keeper, start=day - timedelta(days=30), end=day - timedelta(days=10))
    with pytest.raises(DatabaseError), transaction.atomic():
        CodeMap.objects.filter(pk=ended.pk).update(valid_to=None)
    with pytest.raises(DatabaseError), transaction.atomic():
        CodeMap.objects.filter(pk=ended.pk).delete()
    refused("DELETE FROM terminology_codemap WHERE id = %s", [ended.pk])
    assert CodeMap.objects.filter(pk=ended.pk, valid_to=day - timedelta(days=10)).exists()


# --- The services: keys and ranges ---------------------------------------------------------------


@pytest.mark.parametrize(
    "system",
    [
        " example TERMS ",
        "EXAMPLE TERMS",
        "Example  terms",
        "\texample terms\n",
        "Example    Terms",
    ],
    ids=["spaces", "nbsp", "em-space", "tab-newline", "inner-run"],
)
def test_a_system_spelled_otherwise_is_the_same_key_through_the_service(add_map, day, system):
    add_map()
    with pytest.raises(ValidationError, match="already has a map"):
        add_map(system=system, code="EX-2", valid_from=day)
    assert CodeMap.objects.count() == 1
    found = selectors.code_for("species", "DOG", system=system, on=day)
    assert found is not None and found.code == "EX-0001"


def test_touching_ranges_open_ended_and_past_maps(add_map, day):
    add_map(valid_from=day - timedelta(days=60), valid_to=day - timedelta(days=30), code="EX-A")
    add_map(valid_from=day - timedelta(days=30), code="EX-B")  # touches: valid_to is exclusive
    with pytest.raises(ValidationError, match="already has a map"):
        add_map(valid_from=day + timedelta(days=100), code="EX-C")  # under the open-ended map
    with pytest.raises(ValidationError, match="already has a map"):
        add_map(valid_from=day - timedelta(days=61), valid_to=day - timedelta(days=59), code="X")
    add_map(valid_from=day - timedelta(days=400), valid_to=day - timedelta(days=300), code="EX-D")
    assert selectors.code_for("species", "DOG", system=SYSTEM, on=day - timedelta(days=31)).code
    assert (
        selectors.code_for("species", "DOG", system=SYSTEM, on=day - timedelta(days=30)).code
        == "EX-B"
    )
    assert (
        selectors.code_for("species", "DOG", system=SYSTEM, on=day - timedelta(days=350)).code
        == "EX-D"
    )
    assert selectors.code_for("species", "DOG", system=SYSTEM, on=day - timedelta(days=200)) is None


# --- A service save and a raw insert of one key at the same moment ------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_service_save_and_a_raw_insert_of_one_key_at_once_leave_one(make_user, day, monkeypatch):
    keeper = make_user("keeper-thread", "supervisor")
    holding = threading.Event()
    release = threading.Event()
    real = services._refuse_overlap

    def held(code_map):
        holding.set()
        assert release.wait(20)
        return real(code_map)

    monkeypatch.setattr(services, "_refuse_overlap", held)

    def service_save():
        try:
            return services.create_map(
                actor=keeper,
                local_kind="species",
                local_code="DOG",
                system=" example terms ",
                code="EX-SVC",
                valid_from=day - timedelta(days=30),
            )
        finally:
            connections.close_all()

    def raw_insert():
        try:
            with transaction.atomic():
                raw(
                    f"INSERT INTO terminology_codemap ({COLUMNS}) VALUES {ROW}",
                    row(
                        keeper, start=day - timedelta(days=5), system="EXAMPLE TERMS", code="EX-RAW"
                    ),
                )
            return "inserted"
        except DatabaseError as error:
            return f"refused: {error}"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(service_save)
        assert holding.wait(20)
        second = pool.submit(raw_insert)
        time.sleep(1.0)  # the raw insert is now waiting for the key's lock in the trigger
        assert not second.done()
        release.set()
        first.result(30)
        outcome = second.result(30)
    assert outcome.startswith("refused"), outcome
    assert list(CodeMap.objects.values_list("code", flat=True)) == ["EX-SVC"]


# --- Ends at the day boundary, in several laboratory zones ---------------------------------------

ZONES = ("America/New_York", "Pacific/Kiritimati", "Etc/GMT+12", "Pacific/Auckland", "UTC")
HOURS = ((1, 30), (12, 0), (23, 30))


@pytest.mark.parametrize("zone", ZONES)
@pytest.mark.parametrize("hour", HOURS, ids=lambda h: f"{h[0]:02d}{h[1]:02d}Z")
def test_the_service_is_exact_and_the_trigger_never_lets_a_reached_end_move(
    keeper, settings, monkeypatch, zone, hour
):
    settings.TIME_ZONE = zone
    u = utc_today()
    pinned = datetime.combine(u, clock_time(*hour), tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: pinned)
    lab = pinned.astimezone(ZoneInfo(zone)).date()
    assert services.today() == lab
    wrong_in = []
    errors = []
    n = 0
    for old in [None, *(lab + timedelta(days=k) for k in range(-2, 4))]:
        for new in (lab + timedelta(days=k) for k in range(-2, 5)):
            if old == new:
                continue
            n += 1
            local = f"S{n}"
            start = lab - timedelta(days=100)
            code_map = services.create_map(
                actor=keeper,
                local_kind="species",
                local_code=local,
                system=SYSTEM,
                code="EX-1",
                valid_from=start,
                valid_to=old,
            )
            exact = (old is None or old > lab) and new >= lab
            try:
                services.update_map(
                    actor=keeper,
                    map_id=code_map.pk,
                    expected_revision=code_map.revision,
                    reason="Review",
                    valid_to=new,
                )
                saved = True
            except ValidationError as error:
                saved = False
                text = " ".join(error.messages)
                if exact and not (services.END_NEAR in text or services.END_TOO_EARLY in text):
                    errors.append((old, new, text))
            except Exception as error:  # noqa: BLE001
                errors.append((old, new, repr(error)))
                continue
            if saved and not exact:
                wrong_in.append(("service", old, new))
            # The database alone: a raw move of an end the laboratory has reached.
            if old is not None and old <= lab:
                try:
                    with transaction.atomic():
                        raw(
                            "UPDATE terminology_codemap SET valid_to = %s WHERE id = %s",
                            [lab + timedelta(days=30), code_map.pk],
                        )
                    wrong_in.append(("raw move of a reached end", old))
                except DatabaseError:
                    pass
    assert not errors, errors
    assert not wrong_in, wrong_in


# --- Status filter against the status shown -----------------------------------------------------


def test_a_withdrawn_future_map_is_filtered_as_its_status_reads(client, keeper, add_map, day):
    planned = add_map(valid_from=day + timedelta(days=10), code="EX-W")
    services.update_map(  # withdrawn before it applied: end equal to the first day
        actor=keeper,
        map_id=planned.pk,
        expected_revision=planned.revision,
        reason="Withdrawn",
        valid_to=day + timedelta(days=10),
    )
    client.force_login(keeper)
    assert services.status(CodeMap.objects.get(code="EX-W"))[1] == "Never in use"
    scheduled = client.get(reverse("terminology:map-list"), {"status": "scheduled"}).content
    ended = client.get(reverse("terminology:map-list"), {"status": "ended"}).content
    # services.status calls it "ended" (Never in use); the Not yet in use filter must not list it
    # and the Ended filter must.
    assert b"EX-W" not in scheduled
    assert b"EX-W" in ended


# --- What the help says, against what the code does ----------------------------------------------


def test_help_a_correction_leaves_a_past_days_answer_as_it_was(add_map, keeper, day):
    """map-form.json / services.END_PAST: "what a map answered for a day already past stays as it
    was". A code correction of a map in use on past days rewrites that answer.

    Ruled (F3): the help says what the code does: a correction applies to every day the map is
    in use, days already past included; the sentence is gone from END_PAST and the help."""
    code_map = add_map(valid_from=day - timedelta(days=30), code="EX-OLD")
    past = day - timedelta(days=10)
    assert selectors.code_for("species", "DOG", system=SYSTEM, on=past).code == "EX-OLD"
    services.update_map(
        actor=keeper,
        map_id=code_map.pk,
        expected_revision=code_map.revision,
        reason="Typo",
        code="EX-NEW",
    )
    # Ruled (F3): the correction applies to the past day too, and the help says so.
    assert selectors.code_for("species", "DOG", system=SYSTEM, on=past).code == "EX-NEW"
    assert "already past stays" not in services.END_PAST
    help_text = (Path(settings.BASE_DIR) / "docs/pages/terminology/map-form.json").read_text()
    assert "already past stays" not in help_text
    assert "every day the map is in use, days already past included" in help_text


def test_help_an_end_on_the_new_map_form_is_today_or_later(client, keeper, day):
    """map-form.json: "Enter the first day the map no longer applies in Ends on: today or later."
    and "An end is today or later"; docs/product.md and docs/architecture.md say the same.

    Ruled (F3): a new map with both days past is accepted (loading earlier maps); the help and
    docs say the today-or-later rule is for an end given to a saved map, or moved."""
    client.force_login(keeper)
    response = client.post(
        reverse("terminology:map-create"),
        {
            "local_kind": "species",
            "local_code": "DOG",
            "system": SYSTEM,
            "code": "EX-PAST",
            "valid_from": (day - timedelta(days=60)).isoformat(),
            "valid_to": (day - timedelta(days=30)).isoformat(),
        },
    )
    # Ruled (F3): saved, and the help no longer says an end is today or later without that.
    assert CodeMap.objects.filter(code="EX-PAST").exists(), response.status_code
    for name in ("map-form.json", "map-detail.json"):
        text = (Path(settings.BASE_DIR) / "docs/pages/terminology" / name).read_text()
        assert "An end is today or later and" not in text, name
        assert "both days" in text, name


def test_help_a_correction_without_a_reason_names_the_documented_message(client, keeper, add_map):
    """map-form.json: "Saving without it is refused with A reason is required." """
    code_map = add_map()
    client.force_login(keeper)
    response = client.post(
        reverse("terminology:map-edit", args=[code_map.pk]),
        {"code": "EX-9", "expected_revision": code_map.revision, "reason": ""},
    )
    assert services.REASON_REQUIRED in response.content.decode()


def test_help_another_map_from_the_same_first_day_names_the_documented_message(add_map, day):
    """map-form.json: "Another map from the same first day is also refused (This record already
    has a map in this system from that day.)"

    Ruled (F4): the help quotes the messages the code gives: the overlap message while the other
    map is in use, the first-day message when it was withdrawn before it applied."""
    add_map(valid_from=day)
    with pytest.raises(ValidationError) as caught:
        add_map(valid_from=day, code="EX-2")
    # Ruled (F4)
    assert "already has a map in" in caught.value.messages[0]
    assert "End that map first, or choose other days." in caught.value.messages[0]
    later = add_map(local_code="CAT", valid_from=day + timedelta(days=5))
    services.update_map(
        actor=later.created_by,
        map_id=later.pk,
        expected_revision=later.revision,
        reason="Withdrawn before it applied",
        valid_to=later.valid_from,
    )
    with pytest.raises(ValidationError) as caught:
        add_map(local_code="CAT", valid_from=day + timedelta(days=5), code="EX-3")
    assert "This record already has a map in this system from that day." in caught.value.messages


def test_help_rows_that_became_already_mapped_say_nothing_to_import(keeper, add_map, day):
    """map-import.json: "If every row has become already mapped, the message is Nothing to
    import: every row is already in the code maps."

    Ruled (F4): maps added after the preview change the signed claim, so the import answers with
    the stale message, as the help now says; the new preview shows the rows as already mapped."""
    start = day - timedelta(days=30)
    data = (
        ",".join(importing.NAMES)
        + "\r\n"
        + f"species,DOG,{SYSTEM},EX-0001,,,{start.isoformat()},,\r\n"
    ).encode()
    preview = importing.preview_file(actor=keeper, data=data)
    assert preview.ok and preview.counts["created"] == 1
    add_map(valid_from=start)  # the same row, added by hand after the preview
    with pytest.raises(ValidationError) as caught:
        importing.commit_file(actor=keeper, data=data, token=preview.token)
    # Ruled (F4)
    assert importing.STALE in caught.value.messages
    again = importing.preview_file(actor=keeper, data=data)
    assert again.counts["unchanged"] == 1 and again.counts["created"] == 0


def test_markup_in_a_maps_text_is_shown_as_text_on_every_page(client, keeper, add_map, day):
    bad = '<img src=x onerror="alert(1)">'
    code_map = add_map(code=f"EX{bad}", display=f"D{bad}", system_release=f"R{bad}", note=f"N{bad}")
    services.update_map(
        actor=keeper,
        map_id=code_map.pk,
        expected_revision=code_map.revision,
        reason=f"Why{bad}",
        display=f"D2{bad}",
        code=f"EX2{bad}",
    )
    client.force_login(keeper)
    for url in (
        reverse("terminology:map-list"),
        reverse("terminology:map-list") + "?q=onerror",
        reverse("terminology:map-detail", args=[code_map.pk]),
        reverse("terminology:map-edit", args=[code_map.pk]),
    ):
        body = client.get(url).content.decode()
        assert "<img src=x" not in body, url
        assert "&lt;img src=x" in body, url
