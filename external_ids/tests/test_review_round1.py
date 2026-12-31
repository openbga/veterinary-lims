"""Round one of the independent review: the cases its own tests do not reach directly."""

import html
import re
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from accounts.kept import FIELD
from accounts.models import AccountSession
from external_ids.identifiers import KEY_MAX, KEY_TOO_LONG, LIMITS, TOO_LONG, VALUE_MAX
from external_ids.models import ExternalIdentifier, ExternalSystem
from external_ids.services import (
    IDENTIFIER_CHANGED,
    add_identifier,
    end_identifier,
    update_system,
)

pytestmark = pytest.mark.django_db


def field(page, name):
    return html.unescape(re.search(rf'name="{name}" value="([^"]*)"', page).group(1))


def _expire(user):
    AccountSession.objects.filter(user=user, ended_at__isnull=True).update(
        last_active_at=timezone.now() - timedelta(minutes=45)
    )


def test_an_ending_given_back_after_a_session_limit_is_refused_when_the_system_changed(
    client, cs, sup, rex, visits, add
):
    """EXT-01 and EXT-03 for End: typed, the session ends, the system's scheme is reworded, the
    person signs in, the copy is given back with the shown revision it was typed against, and
    the save is refused as changed with the typing kept."""
    row = add(rex, visits, "Example-310")
    url = reverse("external_ids:end", args=[row.pk])
    client.force_login(cs)
    first = client.get(url).content.decode()
    draft = {
        FIELD: field(first, FIELD),
        "expected_revision": field(first, "expected_revision"),
        "reason": "Example written on the wrong animal",
    }
    _expire(cs)
    assert client.post(url, draft).status_code == 302
    update_system(
        actor=sup,
        system_id=visits.pk,
        expected_revision=visits.revision,
        reason="Example rewording",
        scheme="Requisition number",
    )
    client.force_login(cs)
    recovered = client.get(url).content.decode()
    assert "data-vr-kept-restored" in recovered
    assert field(recovered, "expected_revision") == draft["expected_revision"]
    response = client.post(
        url,
        {"reason": draft["reason"], "expected_revision": field(recovered, "expected_revision")},
    )
    assert response.status_code == 200
    assert IDENTIFIER_CHANGED in response.content.decode()
    assert draft["reason"] in html.unescape(response.content.decode())
    assert not ExternalIdentifier.objects.get(pk=row.pk).is_ended


def test_a_system_edit_given_back_after_a_session_limit_does_not_overwrite_a_later_edit(
    client, sup, make_user, visits
):
    other = make_user("sup2", "supervisor")
    url = reverse("external_ids:system-edit", args=[visits.pk])
    client.force_login(sup)
    first = client.get(url).content.decode()
    draft = {
        FIELD: field(first, FIELD),
        "expected_revision": field(first, "expected_revision"),
        "name": "Example draft name",
        "scheme": visits.scheme,
        "is_active": "on",
        "reason": "Example draft",
    }
    _expire(sup)
    assert client.post(url, draft).status_code == 302
    update_system(
        actor=other,
        system_id=visits.pk,
        expected_revision=1,
        reason="Example verified name",
        name="Example verified name",
    )
    client.force_login(sup)
    recovered = client.get(url).content.decode()
    assert "data-vr-kept-restored" in recovered
    client.post(url, {**draft, "expected_revision": field(recovered, "expected_revision")})
    visits.refresh_from_db()
    assert (visits.name, visits.revision) == ("Example verified name", 2)


def test_an_ending_drawn_before_a_system_rename_is_refused(cs, sup, rex, visits, add):
    row = add(rex, visits, "Example-311")
    drawn = row.shown_revision
    update_system(
        actor=sup, system_id=visits.pk, expected_revision=1, reason="Example", name="Example B"
    )
    with pytest.raises(ValidationError, match="changed"):
        end_identifier(actor=cs, identifier_id=row.pk, expected_revision=drawn, reason="Example")
    fresh = ExternalIdentifier.objects.select_related("system").get(pk=row.pk)
    assert fresh.shown_revision == drawn + 1 and fresh.revision == 1
    end_identifier(
        actor=cs, identifier_id=row.pk, expected_revision=fresh.shown_revision, reason="Example"
    )


def test_retiring_a_system_also_moves_the_shown_revision(cs, sup, rex, visits, add):
    row = add(rex, visits, "Example-312")
    update_system(
        actor=sup, system_id=visits.pk, expected_revision=1, reason="Example", is_active=False
    )
    assert ExternalIdentifier.objects.select_related("system").get(pk=row.pk).shown_revision == 2


def test_the_demonstration_flag_is_a_bool_set_once(cs, rex, visits):
    with pytest.raises(ValidationError):
        add_identifier(
            actor=cs,
            kind="animal",
            record_id=rex.pk,
            system=visits.pk,
            value="Example-313",
            system_shown=str(visits),
            demonstration="yes",
        )
    row = add_identifier(
        actor=cs,
        kind="animal",
        record_id=rex.pk,
        system=visits.pk,
        value="Example-313",
        system_shown=str(visits),
        demonstration=True,
    )
    assert row.demonstration
    table = ExternalIdentifier._meta.db_table
    with pytest.raises(IntegrityError, match="demonstration"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"UPDATE {table} SET demonstration = false WHERE id = %s", [row.pk])
    assert ExternalIdentifier.objects.get(pk=row.pk).demonstration


def test_a_demonstration_value_is_marked_on_the_record_page_and_its_own(client, cs, rex, visits):
    row = add_identifier(
        actor=cs,
        kind="animal",
        record_id=rex.pk,
        system=visits.pk,
        value="Example-314",
        system_shown=str(visits),
        demonstration=True,
    )
    ExternalSystem.objects.filter(pk=visits.pk).update(name="Northwood Practice")
    client.force_login(cs)
    for url in (
        reverse("animal:detail", args=[rex.pk]),
        reverse("external_ids:detail", args=[row.pk]),
    ):
        assert "Demonstration value" in client.get(url).content.decode()


def test_the_two_limits_are_each_named(add, rex, visits):
    with pytest.raises(ValidationError) as written:
        add(rex, visits, "A" * (VALUE_MAX + 1))
    assert written.value.message_dict["value"] == [TOO_LONG % LIMITS]
    with pytest.raises(ValidationError) as compared:
        add(rex, visits, "ﷺ" * 41)  # 41 characters written, a key of 615
    assert compared.value.message_dict["value"] == [KEY_TOO_LONG % LIMITS]
    said = KEY_TOO_LONG % LIMITS
    assert str(KEY_MAX) in said and str(VALUE_MAX) in said
