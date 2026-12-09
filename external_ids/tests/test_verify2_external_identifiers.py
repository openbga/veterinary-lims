"""Independent checks of the second external identifier round using synthetic records."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.kept import FIELD
from accounts.models import AccountSession
from core.page_docs import document_for_route
from external_ids.models import ExternalIdentifier
from external_ids.services import create_system, update_system

from . import conftest as app_fixtures
from . import test_independent_review as original
from .test_independent_review import field

pytestmark = pytest.mark.django_db


def test_restored_add_explains_the_empty_choice_and_saves_an_explicit_reselection(
    client, cs, sup, rex, visits
):
    client.force_login(cs)
    url = reverse("external_ids:add", args=["animal", rex.pk])
    source = client.get(url).content.decode()
    number = "Example-visit-581"
    AccountSession.objects.filter(user=cs, ended_at__isnull=True).update(
        last_active_at=timezone.now() - timedelta(minutes=45)
    )
    signed_out = client.post(
        url,
        {
            FIELD: field(source, FIELD),
            "shown": field(source, "shown"),
            "system": visits.pk,
            "value": number,
        },
    )
    assert signed_out.status_code == 302
    update_system(
        actor=sup,
        system_id=visits.pk,
        expected_revision=visits.revision,
        scheme="Referral slip",
        reason="Example scheme change",
    )
    client.force_login(cs)
    restored = client.get(url)
    page = restored.content.decode()
    assert "data-vr-kept-restored" in page
    assert not restored.context["form"]["system"].value()
    assert field(page, "value") == number
    assert "Referral slip" in page
    explanation = re.search(r'<div[^>]*id="id_system_helptext"[^>]*>(.*?)</div>', page, re.S)[1]
    assert "session ends" in explanation and "choose it again" in explanation
    assert "list as it reads now" in explanation
    response = client.post(
        url, {"shown": field(page, "shown"), "system": visits.pk, "value": number}
    )
    assert response.status_code == 302
    saved = ExternalIdentifier.objects.select_related("system").get(animal=rex, value=number)
    assert (saved.system_id, saved.system.scheme) == (visits.pk, "Referral slip")


@pytest.mark.parametrize(
    "query",
    [
        pytest.param("\u200b", id="zero-width-space"),
        pytest.param("   ", id="ordinary-spaces"),
        pytest.param("\t", id="tab"),
        pytest.param("\u2028", id="line-separator"),
    ],
)
def test_only_an_empty_query_opens_the_system_inventory(
    query, client, cs, rex, visits, referral, add
):
    row = add(rex, visits, "Example-571")
    add(rex, referral, "Example-572")
    client.force_login(cs)
    url = reverse("external_ids:find")
    assert list(client.get(url, {"system": visits.pk, "q": ""}).context["page_obj"]) == [row]
    assert list(client.get(url, {"q": query}).context["page_obj"]) == []
    scoped = client.get(url, {"system": visits.pk, "q": query})
    assert list(scoped.context["page_obj"]) == []


def test_kind_filter_alone_still_prompts_for_a_number_or_system(
    client, cs, rex, visits, referral, add
):
    row = add(rex, visits, "Example-573")
    client.force_login(cs)
    url = reverse("external_ids:find")
    inventory = client.get(url, {"system": visits.pk, "kind": "animal"})
    assert list(inventory.context["page_obj"]) == [row]
    title = rb'<p class="vr-empty-title">([^<]+)</p>'
    empty_inventory = client.get(url, {"system": referral.pk})
    assert re.findall(title, empty_inventory.content) == [b"No identifiers match"]
    no_search = client.get(url, {"kind": "animal"})
    assert list(no_search.context["page_obj"]) == []
    assert re.findall(title, no_search.content) == [b"Type an identifier to search"]


@pytest.mark.parametrize("route", ["add", "correct"])
def test_padded_value_fits_the_input_and_the_limit_applies_to_the_written_number(
    route, client, cs, rex, visits, add
):
    client.force_login(cs)
    if route == "add":
        url = reverse("external_ids:add", args=["animal", rex.pk])
        page = client.get(url).content.decode()
        data = {"system": visits.pk, "shown": field(page, "shown")}
    else:
        row = add(rex, visits, "Example-575")
        url = reverse("external_ids:correct", args=[row.pk])
        page = client.get(url).content.decode()
        data = {
            "reason": "Example correction",
            "expected_revision": field(page, "expected_revision"),
        }
    number = "X" * 200
    padded = f" {number} "
    input_tag = re.search(r'<input\b[^>]*\bname="value"[^>]*>', page)[0]
    limit = re.search(r'\bmaxlength="(\d+)"', input_tag)
    assert limit is None or int(limit[1]) >= len(padded)
    rejected = client.post(url, {**data, "value": f" {number}X "})
    assert rejected.status_code == 200
    assert "200 characters" in str(rejected.context["form"].errors["value"])
    accepted = client.post(url, {**data, "value": padded})
    assert accepted.status_code == 302
    saved = ExternalIdentifier.objects.get(animal=rex)
    assert (saved.value, saved.key) == (number, number.lower())


@pytest.mark.parametrize("route", ["accessions:list", "animal:list"])
def test_both_sides_of_the_published_list_example(route, client, cs, accession, rex, visits, add):
    target = accession if route == "accessions:list" else rex
    add(target, visits, "ex - 922")
    client.force_login(cs)
    url = reverse(route)
    search_help = next(
        item["description"]
        for section in document_for_route(route)["sections"]
        for item in section.get("items", [])
        if item["label"] == "Search"
    )
    assert "EX-922 finds EX-922 and ex - 922 but not EX922" in search_help
    assert list(client.get(url, {"q": "EX-922"}).context["page_obj"]) == [target]
    assert list(client.get(url, {"q": "EX922"}).context["page_obj"]) == []


@override_settings(TIME_ZONE="America/New_York")
@pytest.mark.parametrize("route", ["detail", "system-detail"])
def test_visible_history_text_names_the_laboratory_day_and_hour(
    route, client, cs, sup, rex, add, monkeypatch
):
    evening = datetime(2025, 7, 8, 1, 30, tzinfo=UTC)
    with monkeypatch.context() as patch:
        patch.setattr(timezone, "now", lambda: evening)
        system = create_system(actor=sup, code="EX-CLOCK", name="Example Clinic", scheme="Slip")
        row = add(rex, system, "Example-574")
    client.force_login(cs)
    obj = row if route == "detail" else system
    with timezone.override("Asia/Tokyo"):
        page = client.get(reverse(f"external_ids:{route}", args=[obj.pk])).content.decode()
    times = re.findall(r'<time class="vr-timeline-meta"[^>]*>([^<]*)</time>', page)
    assert times == ["2025-07-07 21:30 EDT"]


@pytest.mark.parametrize("launch_hour,launch_minute", [(1, 25), (23, 25), (23, 58)])
def test_recovery_five_minutes_before_the_target_including_midnight(
    launch_hour, launch_minute, client, cs, sup, rex, visits, add, monkeypatch
):
    # Exercise the candidate fixture at a known launch minute. Translate its resulting
    # time back by the same offset so PostgreSQL sees exactly the fixture's actual lag.
    real_now = app_fixtures.REAL_NOW
    actual_start = real_now()
    launch = actual_start.replace(hour=launch_hour, minute=launch_minute, second=0, microsecond=0)
    translation = launch - actual_start
    wanted = (launch + timedelta(minutes=5)).strftime("%H:%M")
    monkeypatch.setattr(app_fixtures, "REAL_NOW", lambda: real_now() + translation)
    monkeypatch.setenv("EXTERNAL_IDS_TEST_CLOCK", wanted)
    app_fixtures.test_clock.__wrapped__(monkeypatch)
    fixture_now = timezone.now
    monkeypatch.setattr(timezone, "now", lambda: fixture_now() - translation)
    original.test_resumed_correction_still_checks_the_revision_it_was_typed_against(
        client, cs, sup, rex, visits, add
    )
