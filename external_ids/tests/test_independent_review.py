"""Independent checks of identity, form claims, draft recovery and the audit/log boundary."""

import html
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.urls import reverse
from django.utils import timezone

from accounts.models import AccountSession, KeptDraft
from external_ids.forms import AddIdentifierForm
from external_ids.models import ExternalIdentifier
from external_ids.selectors import identifier_carriers, search_identifiers
from external_ids.services import correct_identifier, update_system

from .helpers import events


def field(page, name):
    return html.unescape(re.search(rf'name="{name}" value="([^"]*)"', page).group(1))


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["orm", "update", "upsert", "merge"])
@pytest.mark.parametrize(
    "change", ["no_target", "two_targets", "different_target", "system", "kind"]
)
def test_existing_identity_survives_every_update_path(
    path, change, rex, cow, accession, visits, referral, add
):
    identifier = add(rex, visits, "Example-47")
    updates = {
        "no_target": {"animal_id": None},
        "two_targets": {"accession_id": accession.pk},
        "different_target": {"animal_id": cow.pk},
        "system": {"system_id": referral.pk},
        "kind": {"kind": "accession"},
    }[change]
    column, value = next(iter(updates.items()))
    table = ExternalIdentifier._meta.db_table
    # For an upsert, the proposed INSERT is a legal complete row. Only the UPDATE is invalid.
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        if path == "orm":
            ExternalIdentifier.objects.filter(pk=identifier.pk).update(**updates)
        else:
            if path == "update":
                sql = f"UPDATE {table} SET {column}=%s WHERE id=%s"
                params = [value, identifier.pk]
            elif path == "upsert":
                sql = (
                    f"INSERT INTO {table} SELECT * FROM {table} WHERE id=%s "
                    f"ON CONFLICT (id) DO UPDATE SET {column}=%s"
                )
                params = [identifier.pk, value]
            else:
                sql = (
                    f"MERGE INTO {table} t USING (VALUES (%s::bigint)) s(id) ON t.id=s.id "
                    f"WHEN MATCHED THEN UPDATE SET {column}=%s"
                )
                params = [identifier.pk, value]
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
    assert refused.value.__cause__.sqlstate == "23514"
    assert ExternalIdentifier.objects.get(pk=identifier.pk).record == rex


@pytest.mark.django_db
def test_search_trusts_supplied_database_key(add, rex, visits):
    identifier = add(rex, visits, "Example-original")
    ExternalIdentifier.objects.filter(pk=identifier.pk).update(key="separate")
    for text, expected in [("Example-original", []), ("separate", [identifier.pk])]:
        assert list(identifier_carriers(visits, text).values_list("pk", flat=True)) == expected
        assert list(search_identifiers(text).values_list("pk", flat=True)) == expected


@pytest.mark.django_db(transaction=True)
def test_post_checks_the_scheme_that_the_operator_actually_saw(
    client, cs, sup, accession, visits, monkeypatch
):
    """Schedule a committed rename between rendering the select and rendering its hidden claim."""
    client.force_login(cs)
    url = reverse("external_ids:add", args=["accession", accession.pk])
    original = AddIdentifierForm.shown_token

    def rename():
        try:
            update_system(
                actor=sup,
                system_id=visits.pk,
                expected_revision=visits.revision,
                reason="Example configuration change",
                scheme="Example requisition number",
            )
        finally:
            connections.close_all()

    def interleave(form):
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(rename).result(timeout=15)
        return original(form)

    with monkeypatch.context() as patch:
        patch.setattr(AddIdentifierForm, "shown_token", interleave)
        page = client.get(url).content.decode()
    options = re.findall(r"<option[^>]*>.*?</option>", page, re.S)
    assert any(str(visits) in opt for opt in options), options
    posted = client.post(
        url, {"shown": field(page, "shown"), "system": visits.pk, "value": "Example-201"}
    )
    assert not ExternalIdentifier.objects.exists(), posted.status_code


@pytest.mark.django_db
def test_request_logs_titles_and_audit_keep_their_separate_fields(
    client, cs, accession, visits, caplog
):
    visits.name = "Example <clinic> & partners"
    visits.save(update_fields=["name"])
    first, second = "Example <V&42>", "Example <V&24>"
    reason = "Example <correction> & recheck"
    ended = "Example <end> & archive"
    url = reverse("external_ids:add", args=["accession", accession.pk])
    client.force_login(cs)
    caplog.set_level(logging.INFO)
    token = field(client.get(url).content.decode(), "shown")
    data = {"system": visits.pk, "shown": token, "value": first}
    assert client.post(url, data).status_code == 302
    assert client.post(url, data).status_code == 200
    row = ExternalIdentifier.objects.get()
    assert (
        client.post(
            reverse("external_ids:correct", args=[row.pk]),
            {
                "expected_revision": 1,
                "value": second,
                "reason": reason,
            },
        ).status_code
        == 302
    )
    assert (
        client.post(
            reverse("external_ids:end", args=[row.pk]),
            {
                "expected_revision": 2,
                "reason": ended,
            },
        ).status_code
        == 302
    )
    history = events(row)
    assert [e.after["value"] for e in history] == [first, second, second]
    assert [e.reason for e in history] == ["", reason, ended]
    assert all(e.actor == cs for e in history)
    assert history[1].before["value"] == first
    row.refresh_from_db()
    assert history[-1].after["ended_at"] == row.ended_at.isoformat()
    detail = client.get(reverse("external_ids:detail", args=[row.pk])).content.decode()
    for text in [first, second, visits.name, reason, ended]:
        assert html.escape(text) in detail
        assert text not in detail
    for url in [
        reverse("external_ids:detail", args=[row.pk]),
        reverse("accessions:detail", args=[accession.pk]),
        reverse("external_ids:find", query={"q": second}),
    ]:
        page = client.get(url).content.decode()
        title = html.unescape(re.search(r"<title>(.*?)</title>", page, flags=re.S)[1])
        assert first not in title and second not in title
    assert first not in str(row) and second not in str(row)
    assert sum("method=POST" in r.getMessage() for r in caplog.records) == 4
    assert not any(t in caplog.text for t in [first, second, reason, ended])


@pytest.mark.django_db
def test_resumed_correction_still_checks_the_revision_it_was_typed_against(
    client, cs, sup, rex, visits, add
):
    row = add(rex, visits, "Example-140")
    url = reverse("external_ids:correct", args=[row.pk])
    client.force_login(cs)
    first = client.get(url).content.decode()
    from accounts.kept import FIELD

    draft = {
        FIELD: field(first, FIELD),
        "expected_revision": 1,
        "value": "Example-141",
        "reason": "Example archived slip",
    }
    AccountSession.objects.filter(user=cs, ended_at__isnull=True).update(
        last_active_at=timezone.now() - timedelta(minutes=45)
    )
    assert client.post(url, draft).status_code == 302
    assert KeptDraft.objects.get(user=cs).values["value"] == draft["value"]
    correct_identifier(
        actor=sup,
        identifier_id=row.pk,
        expected_revision=1,
        value="Example-142",
        reason="Example verified slip",
    )
    client.force_login(cs)
    recovered = client.get(url).content.decode()
    assert "data-vr-kept-restored" in recovered
    assert field(recovered, "value") == draft["value"]
    client.post(
        url,
        {
            "value": draft["value"],
            "reason": draft["reason"],
            "expected_revision": field(recovered, "expected_revision"),
        },
    )
    row.refresh_from_db()
    assert (row.value, row.revision) == ("Example-142", 2)


@pytest.mark.django_db
def test_correction_checks_which_scheme_the_operator_read(client, cs, sup, rex, visits, add):
    row = add(rex, visits, "Example-201")
    url = reverse("external_ids:correct", args=[row.pk])
    client.force_login(cs)
    page = client.get(url).content.decode()
    assert str(visits) in page
    update_system(
        actor=sup,
        system_id=visits.pk,
        expected_revision=visits.revision,
        reason="Example change to the numbering scheme",
        scheme="Requisition number",
    )
    client.post(
        url,
        {
            "value": "Example-202",
            "reason": "Visit slip transposed",
            "expected_revision": field(page, "expected_revision"),
        },
    )
    row.refresh_from_db()
    assert (row.revision, row.value) == (1, "Example-201")


@pytest.mark.django_db
@pytest.mark.parametrize("page", ["correct", "end"])
def test_account_without_staff_role_is_refused_before_identifier_read(
    page, client, make_user, rex, visits, add
):
    from django.test.utils import CaptureQueriesContext

    row = add(rex, visits, "Example-201")
    client.force_login(make_user("example-unassigned"))
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse(f"external_ids:{page}", args=[row.pk]))
    assert response.status_code == 403
    assert not any('FROM "external_ids_externalidentifier"' in query["sql"] for query in queries), (
        "Staff-only identifier records were fetched before refusing this account."
    )


def test_seed_and_account_fixture_passwords_match_the_exact_synthetic_allowlist(settings):
    import tomllib

    from .conftest import PASSWORD
    from .test_seed import SHARED

    with (settings.BASE_DIR / ".gitleaks.toml").open("rb") as source:
        config = tomllib.load(source)
    rules = [pattern for group in config["allowlists"] for pattern in group["regexes"]]
    assert all(
        any(re.fullmatch(pattern, fixture) for pattern in rules) for fixture in (PASSWORD, SHARED)
    )


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["upsert", "merge"])
@pytest.mark.parametrize("shape", ["no_target", "two_targets", "wrong_kind", "missing_target"])
def test_insert_requires_one_existing_target_of_the_right_kind(
    method, shape, cs, rex, accession, visits
):
    table = ExternalIdentifier._meta.db_table
    columns = (
        "system_id, kind, animal_id, accession_id, value, key, created_by_id, "
        "created_at, end_reason, revision"
    )
    values = "%s, 'animal', %s, %s, 'Example-17', 'example-17', %s, now(), '', 1"
    if method == "upsert":
        statement = f"INSERT INTO {table} ({columns}) VALUES ({values}) ON CONFLICT DO NOTHING"
    else:
        statement = (
            f"MERGE INTO {table} USING (SELECT 1) src ON false "
            f"WHEN NOT MATCHED THEN INSERT ({columns}) VALUES ({values})"
        )
    targets = {
        "no_target": (None, None),
        "two_targets": (rex.pk, accession.pk),
        "wrong_kind": (None, accession.pk),
        "missing_target": (-1, None),
    }
    with pytest.raises(IntegrityError) as refused, transaction.atomic(), connection.cursor() as cur:
        cur.execute(statement, [visits.pk, *targets[shape], cs.pk])
        cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert refused.value.__cause__.sqlstate == ("23503" if shape == "missing_target" else "23514")
    assert not ExternalIdentifier.objects.exists()


@pytest.mark.django_db
def test_identifier_and_its_event_roll_back_together(monkeypatch, add, rex, visits):
    def unavailable(**kwargs):
        raise RuntimeError("Synthetic history failure")

    monkeypatch.setattr("external_ids.services.record_event", unavailable)
    with pytest.raises(RuntimeError, match="Synthetic history failure"):
        add(rex, visits, "Example-64")
    assert not ExternalIdentifier.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("action", ["correct", "end", "system-edit"])
def test_draft_marker_contains_revision_of_the_form_being_kept(
    client, sup, add, rex, visits, action
):
    from django.core import signing

    from accounts.kept import FIELD, SALT

    row = visits if action == "system-edit" else add(rex, visits, "Example-8")
    client.force_login(sup)
    page = client.get(reverse(f"external_ids:{action}", args=[row.pk])).content.decode()
    drawn = int(field(page, "expected_revision"))
    assert signing.loads(field(page, FIELD), salt=SALT).get("v") == drawn


@pytest.mark.django_db
@pytest.mark.parametrize("route", ["system-detail", "find"])
def test_help_task_matches_the_system_count_and_lookup_it_opens(
    client, add, rex, visits, cs, route
):
    from core.page_docs import document_for_route

    add(rex, visits, "Example-visit-11")
    add(rex, visits, "Example-visit-12")
    client.force_login(cs)
    system_page = client.get(reverse("external_ids:system-detail", args=[visits.pk]))
    task_doc = document_for_route(f"external_ids:{route}")
    if route == "system-detail":
        # A single animal can have two numbers of a system.
        assert system_page.context["current"] == 2
        assert not any(
            "how many records carry" in step for task in task_doc["tasks"] for step in task["steps"]
        )
    else:
        opened = client.get(system_page.context["find_url"])
        assert opened.status_code == 200
        # If the help advertises a complete inventory, following its steps should deliver it.
        promises_inventory = any("See every number" in task["title"] for task in task_doc["tasks"])
        assert not promises_inventory or len(opened.context["page_obj"]) == 2
