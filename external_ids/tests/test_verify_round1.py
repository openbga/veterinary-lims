"""Independent verification of the external identifier review round on synthetic records."""

import html
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import connection, connections
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.kept import FIELD, REVISION_MAX
from accounts.models import AccountSession, KeptDraft
from core.models import AuditEvent
from core.page_docs import document_for_route
from external_ids.forms import SHOWN_SALT
from external_ids.identifiers import clean_value
from external_ids.models import ExternalIdentifier, ExternalSystem
from external_ids.services import correct_identifier, create_system, end_identifier, update_system

from .test_independent_review import field

pytestmark = pytest.mark.django_db


def test_add_draft_requires_a_new_choice_if_the_kept_scheme_has_changed(
    client, cs, sup, rex, visits
):
    client.force_login(cs)
    url = reverse("external_ids:add", args=["animal", rex.pk])
    original = client.get(url).content.decode()
    typed = "Example-visit-526"
    AccountSession.objects.filter(user=cs, ended_at__isnull=True).update(
        last_active_at=timezone.now() - timedelta(minutes=45)
    )
    client.post(
        url,
        {
            FIELD: field(original, FIELD),
            "system": visits.pk,
            "value": typed,
            "shown": field(original, "shown"),
        },
    )
    assert KeptDraft.objects.get(user=cs).values["value"] == typed
    update_system(
        actor=sup,
        system_id=visits.pk,
        expected_revision=1,
        scheme="Referral number",
        reason="Example change",
    )
    client.force_login(cs)
    restored = client.get(url)
    page = restored.content.decode()
    assert "data-vr-kept-restored" in page
    value = field(page, "value")
    assert value == typed
    # A cleared choice makes the unchanged submission fail validation. Retaining the
    # original signed claim would also refuse the changed scheme.
    selected = restored.context["form"]["system"].value()
    client.post(url, {"system": selected or "", "value": value, "shown": field(page, "shown")})
    assert not ExternalIdentifier.objects.filter(value=typed).exists()


@pytest.mark.django_db(transaction=True)
def test_invalid_add_response_signs_the_same_choices_it_displays(client, cs, sup, rex, visits):
    client.force_login(cs)
    url = reverse("external_ids:add", args=["animal", rex.pk])
    original = client.get(url).content.decode()
    renamed = False

    def rename():
        try:
            update_system(
                actor=sup,
                system_id=visits.pk,
                expected_revision=1,
                scheme="Referral number",
                reason="Example rewording",
            )
        finally:
            connections.close_all()

    def schedule_after_read(execute, sql, params, many, context):
        nonlocal renamed
        result = execute(sql, params, many, context)
        if not renamed and 'FROM "external_ids_externalsystem"' in sql and sql.startswith("SELECT"):
            renamed = True
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(rename).result(timeout=20)
        return result

    with connection.execute_wrapper(schedule_after_read):
        response = client.post(
            url, {"system": visits.pk, "value": "", "shown": field(original, "shown")}
        )
    assert renamed and response.status_code == 200
    page = response.content.decode()
    label = re.search(rf'<option value="{visits.pk}"[^>]*>([^<]+)</option>', page)[1]
    claim = signing.loads(field(page, "shown"), salt=SHOWN_SALT)
    assert claim["s"][str(visits.pk)] == html.unescape(label)


@pytest.mark.parametrize("route", ["add", "correct"])
def test_page_accepts_maximum_written_value_with_ordinary_outer_spaces(
    route, client, cs, add, rex, visits
):
    value = "X" * 200
    assert clean_value(f" {value} ") == (value, value.lower())
    client.force_login(cs)
    if route == "add":
        url = reverse("external_ids:add", args=["animal", rex.pk])
        data = {"system": visits.pk, "shown": field(client.get(url).content.decode(), "shown")}
    else:
        row = add(rex, visits, "Example-100")
        url = reverse("external_ids:correct", args=[row.pk])
        data = {"reason": "Example correction", "expected_revision": row.shown_revision}
    response = client.post(url, {**data, "value": f" {value} "})
    assert ExternalIdentifier.objects.filter(value=value).exists(), response.status_code


def test_find_distinguishes_empty_system_inventory_from_invalid_nonempty_text(
    client, cs, add, rex, visits
):
    rows = [add(rex, visits, value) for value in ("Example-111", "Example-unrelated")]
    client.force_login(cs)
    url = reverse("external_ids:find")
    assert set(client.get(url, {"system": visits.pk}).context["page_obj"]) == set(rows)
    invalid = client.get(url, {"q": "Example\u200b111", "system": visits.pk})
    assert list(invalid.context["page_obj"]) == []


def test_find_help_describes_inventory_without_typed_text(client, cs, add, rex, visits):
    row = add(rex, visits, "Example-111")
    client.force_login(cs)
    page = client.get(reverse("external_ids:find"), {"system": visits.pk})
    assert list(page.context["page_obj"]) == [row]
    help_page = document_for_route("external_ids:find")
    assert not any(
        item.startswith("Nothing is shown until you type something.")
        and "system" not in item.lower()
        for item in help_page["good_to_know"]
    )


@override_settings(TIME_ZONE="America/New_York")
@pytest.mark.parametrize("route", ["detail", "system-detail"])
def test_history_uses_laboratory_day_in_external_identifier_pages(
    route, client, cs, sup, rex, add, monkeypatch
):
    instant = datetime(2025, 1, 8, 1, 30, tzinfo=UTC)
    with monkeypatch.context() as patch:
        patch.setattr(timezone, "now", lambda: instant)
        system = create_system(actor=sup, code="EX-TEST", name="Example", scheme="Visit")
        row = add(rex, system, "Example-111")
    obj = row if route == "detail" else system
    event = AuditEvent.objects.get(object_type=obj._meta.label_lower, object_id=str(obj.pk))
    assert event.occurred_at == instant
    client.force_login(cs)
    with timezone.override("Asia/Tokyo"):
        page = client.get(reverse(f"external_ids:{route}", args=[obj.pk])).content.decode()
    shown = re.search(r'<time class="vr-timeline-meta" datetime="([^"]+)"', page)[1]
    assert shown == instant.astimezone(ZoneInfo("America/New_York")).isoformat()


def test_fresh_composite_claim_is_usable_after_either_change_and_stale_after_both(
    cs, sup, rex, visits, add
):
    row = add(rex, visits, "Example-1")
    rev = row.shown_revision
    row = correct_identifier(
        actor=cs,
        identifier_id=row.pk,
        expected_revision=rev,
        value="Example-2",
        reason="Example transcription",
    )
    second = row.shown_revision
    update_system(
        actor=sup,
        system_id=visits.pk,
        expected_revision=1,
        scheme="Referral",
        reason="Example rewording",
    )
    for stale in (rev, second):
        with pytest.raises(ValidationError, match="changed"):
            end_identifier(
                actor=cs, identifier_id=row.pk, expected_revision=stale, reason="Example"
            )
    latest = ExternalIdentifier.objects.select_related("system").get(pk=row.pk)
    assert latest.shown_revision == second + 1
    ended = end_identifier(
        actor=cs, identifier_id=row.pk, expected_revision=latest.shown_revision, reason="Example"
    )
    assert ended.ended_at is not None


def test_kept_copy_supports_a_sum_larger_than_either_valid_database_counter(
    client, cs, rex, visits, add
):
    row = add(rex, visits, "Example-7")
    # Seed a reachable counter state directly instead of performing billions of corrections.
    near_half = REVISION_MAX // 2 + 2
    ExternalIdentifier.objects.filter(pk=row.pk).update(revision=near_half)
    ExternalSystem.objects.filter(pk=visits.pk).update(revision=near_half)
    client.force_login(cs)
    url = reverse("external_ids:correct", args=[row.pk])
    page = client.get(url).content.decode()
    assert int(field(page, "expected_revision")) == 2 * near_half - 1
    # Ruled (V-06): no change in behaviour. Beyond the draft store's range the page carries no
    # recovery marker (about a billion corrections of one record); the form itself still saves.
    posted = client.post(
        url,
        {
            "value": "Example-8",
            "reason": "Example correction",
            "expected_revision": field(page, "expected_revision"),
        },
    )
    assert posted.status_code == 302
    assert ExternalIdentifier.objects.get(pk=row.pk).value == "Example-8"


def test_session_recovery_still_runs_just_before_the_requested_clock_minute(
    client, cs, sup, rex, visits, add, monkeypatch
):
    """Exercise the same offset as a 23:30 run launched at 23:25, on any test day."""
    from . import conftest as app_fixtures
    from . import test_independent_review as original_review

    wanted = (datetime.now(UTC) + timedelta(minutes=5)).strftime("%H:%M")
    monkeypatch.setenv("EXTERNAL_IDS_TEST_CLOCK", wanted)
    app_fixtures.test_clock.__wrapped__(monkeypatch)
    original_review.test_resumed_correction_still_checks_the_revision_it_was_typed_against(
        client, cs, sup, rex, visits, add
    )


@pytest.mark.parametrize("route", ["accessions:list", "animal:list"])
def test_documented_example_searches_match_the_external_number_on_the_list(
    route, client, cs, accession, rex, visits, add
):
    target = accession if route == "accessions:list" else rex
    add(target, visits, "ex 922")
    client.force_login(cs)
    response = client.get(reverse(route), {"q": "EX-922"})
    assert list(response.context["page_obj"]) == []
    description = next(
        item["description"]
        for section in document_for_route(route)["sections"]
        for item in section["items"]
        if item["label"] == "Search"
    )
    assert "EX-922 finds EX-922 and ex 922" not in description


@pytest.mark.parametrize("sort", ["value", "-value", "system", "-system", "kind", "-kind"])
def test_find_sorts_within_current_and_ended_groups(sort, client, cs, rex, visits, referral, add):
    ended = add(rex, visits, "EX-001")
    end_identifier(
        actor=cs,
        identifier_id=ended.pk,
        expected_revision=ended.shown_revision,
        reason="Example obsolete value",
    )
    current = add(rex, referral, "EX-999")
    client.force_login(cs)
    page = client.get(reverse("external_ids:find"), {"q": "EX-", "sort": sort})
    assert list(page.context["page_obj"]) == [current, ended]


@pytest.mark.parametrize("change_again", [False, True], ids=["unchanged", "scheme-reverted"])
def test_returned_correction_keeps_the_combined_revision_when_both_counters_advanced(
    change_again, client, cs, sup, rex, visits, add
):
    row = add(rex, visits, "Example-10")
    correct_identifier(
        actor=cs,
        identifier_id=row.pk,
        expected_revision=1,
        value="Example-20",
        reason="Example source correction",
    )
    update_system(
        actor=sup,
        system_id=visits.pk,
        expected_revision=1,
        scheme="Example reworded visit",
        reason="Example rewording",
    )
    url = reverse("external_ids:correct", args=[row.pk])
    client.force_login(cs)
    original = client.get(url).content.decode()
    assert field(original, "expected_revision") == "3"
    draft = {
        "expected_revision": "3",
        "value": "Example-30",
        "reason": "Example checked slip",
        FIELD: field(original, FIELD),
    }
    AccountSession.objects.filter(user=cs, ended_at__isnull=True).update(
        last_active_at=timezone.now() - timedelta(minutes=45)
    )
    assert client.post(url, draft).status_code == 302
    if change_again:
        update_system(
            actor=sup,
            system_id=visits.pk,
            expected_revision=2,
            scheme=visits.scheme,
            reason="Restore earlier example wording",
        )
    client.force_login(cs)
    restored = client.get(url)
    assert b"data-vr-kept-restored" in restored.content
    form = restored.context["form"]
    assert str(form["expected_revision"].value()) == "3"
    posted = client.post(
        url, {key: form[key].value() for key in ("value", "reason", "expected_revision")}
    )
    row.refresh_from_db()
    if change_again:
        assert (posted.status_code, row.value, row.revision) == (200, "Example-20", 2)
    else:
        assert (posted.status_code, row.value, row.revision) == (302, "Example-30", 3)
