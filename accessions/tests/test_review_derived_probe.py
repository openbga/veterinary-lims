"""Independent review of derived specimens (2026-12-09): probes written by the checker."""

import datetime
import re
import uuid

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen, correct_derived_specimen
from accessions.order_selectors import accession_orders, offered_tests
from accessions.specimen_models import DerivedKind, Specimen
from accessions.specimen_selectors import orderable_specimens, specimens_with_lineage
from accessions.specimens import correct_specimen
from catalog.models import SpecimenType

from .order_fixtures import place
from .specimens.test_verify_recovery import RecordForm

pytest_plugins = ["accessions.tests.order_fixtures"]


def derive(actor, parent, chosen_type, **changes):
    parent = Specimen.objects.get(pk=getattr(parent, "pk", parent))
    values = {
        "actor": actor,
        "parent_id": parent.pk,
        "expected_revision": parent.revision,
        "specimen_type": chosen_type.pk,
        "type_shown": chosen_type.name,
        "kind": DerivedKind.ALIQUOT,
        "made_on": laboratory_today(),
    }
    return add_derived_specimen(**(values | changes))


# --- Display order -------------------------------------------------------------------------------


@pytest.mark.django_db
def test_accession_orders_follow_print_order_across_families(cs, add, serum, chem):
    """Orders on the accession page: -1, -2, then -2.1 (the specimen panel's print order)."""
    first = add(decision="accepted")
    second = add(decision="accepted")
    child_of_second = derive(cs, second, serum)
    on_first = place(cs, first, chem)[0]
    on_second = place(cs, second, chem)[0]
    on_child = place(cs, child_of_second, chem)[0]
    printed = [row.specimen.pk for row in specimens_with_lineage(first.accession_id)]
    assert printed == [first.pk, second.pk, child_of_second.pk]
    listed = [order.specimen_id for order in accession_orders(first.accession_id)]
    assert listed == printed, (on_first.pk, on_second.pk, on_child.pk)


@pytest.mark.django_db
def test_worklist_sorted_by_specimen_puts_sibling_10_after_sibling_9(
    client, cs, specimen, serum, chem, clinpath
):
    children = [derive(cs, specimen, serum) for _ in range(10)]
    ninth, tenth = children[8], children[9]
    assert (ninth.code.endswith(".9"), tenth.code.endswith(".10")) == (True, True)
    place(cs, tenth, chem)
    place(cs, ninth, chem)
    client.force_login(cs)
    page = client.get(reverse("accessions:worklist", args=[clinpath.pk]), {"sort": "specimen"})
    assert page.status_code == 200
    text = page.content.decode()
    assert text.index(f">{ninth.code}<") < text.index(f">{tenth.code}<")


# --- Identity in the database --------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE accessions_specimen SET code = code || '9' WHERE id = %(child)s",
        "UPDATE accessions_specimen SET parent_id = NULL WHERE id = %(child)s",
        "UPDATE accessions_specimen SET parent_id = %(other)s WHERE id = %(child)s",
        "UPDATE accessions_specimen SET sequence = 7 WHERE id = %(child)s",
        "INSERT INTO accessions_specimen SELECT * FROM accessions_specimen WHERE id = %(child)s "
        "ON CONFLICT (id) DO UPDATE SET code = EXCLUDED.code || '.1'",
        "MERGE INTO accessions_specimen t USING (SELECT %(child)s AS id) s ON t.id = s.id "
        "WHEN MATCHED THEN UPDATE SET parent_id = %(other)s",
        "DELETE FROM accessions_specimen WHERE id = %(child)s",
    ],
)
def test_identity_and_parent_are_fixed_on_every_sql_path(cs, add, serum, statement):
    root = add(decision="accepted")
    other = add(decision="accepted")
    child = derive(cs, root, serum)
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(statement, {"child": child.pk, "other": other.pk})
    except DatabaseError:
        pass
    child.refresh_from_db()
    assert (child.parent_id, child.code, child.sequence) == (root.pk, f"{root.code}.1", 1)


@pytest.mark.django_db
def test_queryset_update_cannot_move_a_child(cs, add, serum):
    root = add(decision="accepted")
    other = add(decision="accepted")
    child = derive(cs, root, serum)
    with pytest.raises(DatabaseError), transaction.atomic():
        Specimen.objects.filter(pk=child.pk).update(parent=other)
    with pytest.raises(DatabaseError), transaction.atomic():
        Specimen.objects.filter(pk=root.pk).update(decision="rejected")


# --- Who may open the forms ----------------------------------------------------------------------


@pytest.mark.django_db
def test_inactive_account_gets_neither_form(client, make_user, cs, specimen, serum):
    child = derive(cs, specimen, serum)
    for role in ("technologist", "supervisor"):
        user = make_user(f"inactive-{role}", role, is_active=False)
        client.force_login(user)
        for url in (
            reverse("accessions:derived-add", args=[specimen.pk]),
            reverse("accessions:derived-correct", args=[child.pk]),
        ):
            for method in (client.get, client.post):
                response = method(url)
                assert response.status_code in (302, 403)
                if response.status_code == 302:
                    assert reverse("account_login") in response.url
        client.logout()


# --- Testability follows the received ancestor at any depth --------------------------------------


@pytest.mark.django_db
def test_great_grandchild_follows_a_root_corrected_to_deviation(cs, specimen, serum, chem):
    child = derive(cs, specimen, serum)
    grandchild = derive(cs, child, serum)
    great = derive(cs, grandchild, serum)
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        decision="deviation",
        deviation="Tube under-filled.",
        client_consulted=True,
        client_asked=True,
        report_statement="Results may be affected by an under-filled tube.",
        reason="Fill level checked.",
    )
    assert set(orderable_specimens(specimen.accession_id).values_list("pk", flat=True)) >= {
        child.pk,
        grandchild.pk,
        great.pk,
    }
    inside, _outside = offered_tests(great)
    assert chem in set(inside)
    place(cs, great, chem)


# --- Escaping ------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_type_names_are_escaped_in_lineage_and_forms(client, cs, specimen):
    marked = SpecimenType.objects.create(
        code="MARKUP", name="<b>Bold</b> & co", container="Tube", coolant="cold_packs"
    )
    child = derive(cs, specimen, marked)
    client.force_login(cs)
    for url in (
        reverse("accessions:specimen-detail", args=[specimen.pk]),
        reverse("accessions:specimen-detail", args=[child.pk]),
        reverse("accessions:detail", args=[specimen.accession_id]),
        reverse("accessions:derived-add", args=[child.pk]),
        reverse("accessions:derived-correct", args=[child.pk]),
    ):
        text = client.get(url).content.decode()
        assert "<b>Bold</b>" not in text, url
        assert "&lt;b&gt;Bold&lt;/b&gt;" in text, url


# --- A stale form is refused, keeps the typing, and can then be saved -----------------------------


@pytest.mark.django_db
def test_stale_add_form_refused_with_typing_kept_then_saved(client, cs, specimen, edta):
    client.force_login(cs)
    url = reverse("accessions:derived-add", args=[specimen.pk])
    drawn = RecordForm(client.get(url).content.decode()).values
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        containers=2,
        reason="Count checked.",
    )
    typed = drawn | {
        "kind": DerivedKind.SLIDE.value,
        "specimen_type": str(edta.pk),
        "made_on": laboratory_today().isoformat(),
    }
    refused = client.post(url, typed)
    assert refused.status_code == 200
    page = refused.content.decode()
    again = RecordForm(page).values
    assert again["kind"] == DerivedKind.SLIDE.value
    assert again["specimen_type"] == str(edta.pk)
    assert again["made_on"] == laboratory_today().isoformat()
    assert not Specimen.objects.filter(parent=specimen).exists()
    saved = client.post(url, again)
    assert saved.status_code == 302
    assert Specimen.objects.filter(parent=specimen, kind="slide").count() == 1


@pytest.mark.django_db
def test_depth_limit_is_an_ordinary_refusal_on_the_form(client, cs, specimen, serum):
    tip = specimen
    while len(tip.code) + 2 <= 40:
        tip = derive(cs, tip, serum)
    client.force_login(cs)
    url = reverse("accessions:derived-add", args=[tip.pk])
    values = RecordForm(client.get(url).content.decode()).values | {
        "kind": DerivedKind.ALIQUOT.value,
        "specimen_type": str(serum.pk),
        "made_on": laboratory_today().isoformat(),
    }
    response = client.post(url, values)
    assert response.status_code == 200
    assert "exceeds the supported length" in response.content.decode()


# --- Dates ---------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_correcting_a_child_date_before_its_parent_was_made_is_refused(
    cs, specimen, serum, receive, rex, add
):
    received = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=4)
    from accessions.days import laboratory_date

    day = laboratory_date(received)
    accession = receive(animals=[rex], received_at=received, collected_on=day)
    root = add(accession_id=accession.pk, subject=accession.subjects.get(), decision="accepted")
    child = derive(cs, root, serum, made_on=day + datetime.timedelta(days=2))
    grandchild = derive(cs, child, serum, made_on=day + datetime.timedelta(days=2))
    with pytest.raises(ValidationError, match="parent was made"):
        correct_derived_specimen(
            actor=cs,
            specimen_id=grandchild.pk,
            expected_revision=grandchild.revision,
            parent_revision=child.revision,
            specimen_type=serum.pk,
            type_shown=serum.name,
            kind=grandchild.kind,
            made_on=day + datetime.timedelta(days=1),
            reason="Bench log checked.",
        )


@pytest.mark.django_db
def test_lineage_page_shows_no_receipt_controls_on_a_derived_specimen(client, cs, specimen, serum):
    child = derive(cs, specimen, serum)
    client.force_login(cs)
    text = client.get(reverse("accessions:specimen-detail", args=[child.pk])).content.decode()
    assert reverse("accessions:specimen-correct", args=[child.pk]) not in text
    assert reverse("accessions:specimen-decide", args=[child.pk]) not in text
    assert reverse("accessions:derived-correct", args=[child.pk]) in text
    assert re.search(r"Source specimens", text)


# --- Forms: blank and malformed input ------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("reason", ["  ", "\u00a0", "\u3000\u2003\u00a0"])
def test_blank_correction_reason_is_refused_with_typing_kept(client, cs, specimen, serum, reason):
    child = derive(cs, specimen, serum)
    client.force_login(cs)
    url = reverse("accessions:derived-correct", args=[child.pk])
    posted = RecordForm(client.get(url).content.decode()).values | {
        "kind": DerivedKind.BLOCK.value,
        "reason": reason,
    }
    response = client.post(url, posted)
    assert response.status_code == 200
    assert "reason" in response.context["form"].errors
    assert RecordForm(response.content.decode()).values["kind"] == DerivedKind.BLOCK.value
    child.refresh_from_db()
    assert child.kind == DerivedKind.ALIQUOT and child.revision == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "changes",
    [
        {"specimen_type": "abc"},
        {"specimen_type": "99999999999999999999"},
        {"made_on": "2026-13-45"},
        {"kind": "nope"},
        {"expected_revision": "x"},
        {"expected_revision": "99999999999999999999"},
        {"shown": "garbage"},
        {"shown": ""},
    ],
)
@pytest.mark.parametrize("page", ["add", "correct"])
def test_malformed_posts_are_ordinary_refusals(client, cs, specimen, serum, changes, page):
    child = derive(cs, specimen, serum)
    client.force_login(cs)
    url = reverse(f"accessions:derived-{page}", args=[specimen.pk if page == "add" else child.pk])
    posted = RecordForm(client.get(url).content.decode()).values | {
        "kind": DerivedKind.BLOCK.value,
        "specimen_type": str(serum.pk),
        "made_on": laboratory_today().isoformat(),
        "reason": "Bench log checked.",
    }
    response = client.post(url, posted | changes)
    assert response.status_code == 200
    assert response.context["form"].errors
    assert Specimen.objects.filter(parent__isnull=False).count() == 1


# --- The author's seed test sorts audit events by a random key ------------------------------------


@pytest.mark.django_db
def test_audit_events_sorted_by_time_come_back_in_creation_order(cs, monkeypatch):
    # Ruled (D-01): event time determines creation order even when UUID order is reversed.
    from core.audit import record_event
    from core.models import AuditEvent

    ids = iter(uuid.UUID(int=n) for n in range(12, 0, -1))
    monkeypatch.setattr(AuditEvent._meta.pk, "get_default", lambda: next(ids))
    for number in range(12):
        record_event(actor=cs, action="review.probe", obj=cs, after={"n": number})
    events = AuditEvent.objects.filter(action="review.probe")
    assert [e.after["n"] for e in events.order_by("pk")] == list(reversed(range(12)))
    assert [e.after["n"] for e in events.order_by("occurred_at", "pk")] == list(range(12))
