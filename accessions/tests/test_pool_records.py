"""Membership identity and eligibility with actual PostgreSQL constraints."""

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse

from accessions.derived import add_derived_specimen, correct_derived_specimen
from accessions.models import OrderedTest, Pool, PoolMember, PoolRevision, Specimen, Subject
from accessions.order_selectors import offered_tests
from accessions.pool_rules import IDENTITY, MEMBER_FIXED
from accessions.pools import ELIGIBLE, STALE, record_pool
from accessions.services import cancel_accession, correct_accession
from accessions.specimens import add_specimen, correct_specimen
from animals.models import Animal
from catalog.tests.method_helpers import approve_for_orders
from core.models import AuditEvent

from .order_fixtures import place
from .pool_fixtures import amend, choice, receipt, set_limit, source_records, store

pytest_plugins = ["accessions.tests.order_fixtures", "accessions.tests.pool_fixtures"]
pytestmark = pytest.mark.django_db


def check_deferred():
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")


def test_approving_a_method_preserves_the_pool_limit(
    sources, cs, tech, sup, make_test, serology, serum
):
    target = store(tech, sources)
    waiting = make_test("POOL", "Pooled example", serology, [], [serum], approved=False)
    test = set_limit(sup, waiting, sources)
    previous = test.current_revision
    with pytest.raises(ValidationError, match="has no approved method"):
        place(cs, target, test)
    assert not OrderedTest.objects.exists()
    approve_for_orders(sup, test)
    (order,) = place(cs, target, test)
    assert order.test_revision.method.is_approved
    assert order.test_revision.pool_member_limit == previous.pool_member_limit == len(sources)
    assert previous.method_id is None


def test_record_preserves_identity_order_and_scope(sources, cs, tech, sup, titre, chem):
    a, b, c = sources
    count = Animal.objects.count()
    target = store(tech, [b, a])
    assert target.subject.kind == "pool" and target.subject.label == "Pool EXT-A"
    assert target.subject.animal_id is target.subject.group_id is target.parent_id is None
    assert Animal.objects.count() == count
    pool = target.subject.pool
    first = pool.revisions.get()
    assert list(first.members.values_list("specimen_id", flat=True)) == [b.pk, a.pk]
    assert first.created_by == tech
    assert not hasattr(target, "bulk_row")
    assert target.pk not in choice(cs, target.accession).specimens
    assert target.pk not in [s.pk for s in sources]
    with pytest.raises(ValidationError, match="no recorded pool limit"):
        place(cs, target, titre)
    test = set_limit(sup, titre, [b, a])
    inside, outside = offered_tests(target)
    assert list(inside) == [test] and not outside
    with pytest.raises(ValidationError, match="no recorded pool limit"):
        place(cs, target, chem, test)
    assert not OrderedTest.objects.exists()
    (order,) = place(cs, target, test)
    assert order.specimen == target
    set_limit(sup, test, sources)
    with pytest.raises(ValidationError, match="allow fewer"):
        amend(cs, target, sources)
    with pytest.raises(PermissionDenied):
        amend(tech, target, [c, b])
    with pytest.raises(ValidationError, match="reason"):
        amend(cs, target, [c, b], reason=" ")
    with pytest.raises(ValidationError, match="Change the membership"):
        amend(cs, target, [b, a])
    before = choice(cs, target.accession, target).claim
    corrected = amend(cs, target, [c, b])
    assert corrected.pk == target.pk and corrected.revision == 2
    order.refresh_from_db()
    assert order.revision == 2 and order.test_revision.pool_member_limit == len([b, a])
    with pytest.raises(ValidationError, match=STALE):
        amend(cs, target, [a, c], pool_shown=before)
    latest = pool.revisions.latest("number")
    assert latest.number == 2 and latest.created_by == cs
    assert list(latest.members.values_list("specimen_id", flat=True)) == [c.pk, b.pk]
    assert list(first.members.values_list("specimen_id", flat=True)) == [b.pk, a.pk]
    event = AuditEvent.objects.get(action="specimen.pool_corrected")
    assert event.actor == cs and event.reason == latest.reason
    assert event.before["membership"] == first.pk and event.after["membership"] == latest.pk
    assert event.after["members"] == [c.pk, b.pk]
    with pytest.raises(ValidationError, match="already on"):
        store(cs, [b, c], reference="ext-a")
    with pytest.raises(ValidationError, match="already on"):
        store(cs, [b, c], reference=" Ext / A ")
    other = store(cs, [a, c], reference="EXT-B")
    assert other.subject != target.subject and other.pk != target.pk
    assert Pool.objects.count() == 2
    check_deferred()


def test_an_identifier_is_kept_as_written_and_compared_by_its_key(sources, cs):
    a, b, c = sources
    target = store(cs, [a, b], reference="Lot 7 / Pen B (ÉTÉ)")
    pool = target.subject.pool
    assert (pool.reference, pool.reference_key) == ("Lot 7 / Pen B (ÉTÉ)", "lot7penbété")
    for same in ["LOT-7 PEN-B ÉTÉ", "lot7penbÉtÉ"]:
        with pytest.raises(ValidationError, match="already on"):
            store(cs, [b, c], reference=same)
    for refused in ["Lot\t7", "--- / ---", "\u200bLot 7", "L" * 61]:
        with pytest.raises(ValidationError):
            store(cs, [b, c], reference=refused)
    widest = store(cs, [b, c], reference="Ⅻ-" + "x" * 58)
    assert len(widest.subject.pool.reference) == 60
    assert Pool.objects.count() == 2


def test_no_bad_subject_or_partial_records(sources, cs, make_user, cow, farm, receive, serum):
    a, b, _ = sources
    original = choice(cs, a.accession).claim
    duplicate = add_specimen(
        actor=cs, accession_id=a.accession_id, subject=a.subject_id, **receipt(serum)
    )
    pending = add_specimen(
        actor=cs,
        accession_id=a.accession_id,
        subject=a.subject_id,
        **(receipt(serum) | {"decision": "pending"}),
    )
    other = source_records(cs, receive(animals=[a.subject.animal, cow], owner=farm), serum)
    for members in ([a], [a, a], [a, duplicate], [a, other[0]], [a, pending], other):
        with pytest.raises(ValidationError, match=ELIGIBLE):
            store(cs, members)
    with pytest.raises(ValidationError, match=STALE):
        store(cs, [a, b], pool_shown=original)
    with pytest.raises(ValidationError):
        store(cs, [a, b], reference=" ")
    with pytest.raises(ValidationError):
        store(cs, [a, b], decision="pending")
    outsider = make_user("outsider", "billing")
    with pytest.raises(PermissionDenied):
        record_pool(
            actor=outsider,
            accession_id=a.accession_id,
            reference="EXT-X",
            members=[a.pk, b.pk],
            pool_shown=original,
            **receipt(serum),
        )
    assert not Pool.objects.exists() and not Subject.objects.filter(kind="pool").exists()
    assert not AuditEvent.objects.filter(action="specimen.pool_recorded").exists()


def test_lineage_and_reclassification(sources, cs, serum, edta, today):
    a, b, c = sources
    child = add_derived_specimen(
        actor=cs,
        parent_id=a.pk,
        expected_revision=a.revision,
        kind="slide",
        made_on=today,
        specimen_type=serum,
        type_shown=serum.name,
    )
    target = store(cs, [child, b])
    with pytest.raises(ValidationError):
        add_derived_specimen(
            actor=cs,
            parent_id=target.pk,
            expected_revision=target.revision,
            kind="slide",
            made_on=today,
            specimen_type=serum,
            type_shown=serum.name,
        )
    with pytest.raises(ValidationError, match=IDENTITY):
        add_specimen(
            actor=cs, accession_id=target.accession_id, subject=target.subject_id, **receipt(serum)
        )
    with pytest.raises(ValidationError, match=MEMBER_FIXED):
        correct_derived_specimen(
            actor=cs,
            specimen_id=child.pk,
            expected_revision=child.revision,
            parent_revision=a.revision,
            kind=child.kind,
            made_on=today,
            specimen_type=edta,
            type_shown=edta.name,
            reason="Other type",
        )
    for record, other in [(b, c), (target, c), (c, target)]:
        with pytest.raises(ValidationError):
            correct_specimen(
                actor=cs,
                specimen_id=record.pk,
                expected_revision=record.revision,
                subject=other.subject_id,
                reason="Other subject",
            )
        with pytest.raises(IntegrityError), transaction.atomic():
            Specimen.objects.filter(pk=record.pk).update(subject_id=other.subject_id)
    amend(cs, target, [child, c])
    original = PoolMember.objects.get(specimen=b)
    correct_specimen(
        actor=cs,
        specimen_id=b.pk,
        expected_revision=b.revision,
        subject=a.subject_id,
        reason="Different subject on the external register",
    )
    original.refresh_from_db()
    assert original.subject == b.subject and original.specimen.subject == a.subject
    assert child.parent_id == a.pk and target.parent_id is None
    updated = correct_accession(
        actor=cs,
        accession_id=a.accession_id,
        expected_revision=a.accession.revision,
        client_reference="REVISED-REF",
        reason="Corrected the reference",
    )
    assert updated.client_reference == "REVISED-REF"
    check_deferred()


def test_database_guards(sources, cs, titre):
    a, b, c = sources
    target = store(cs, [a, b])
    pool = target.subject.pool
    first = pool.revisions.get()
    check_deferred()
    for rows, change in (
        (Pool.objects.filter(pk=pool.pk), {"reference": "OTHER"}),
        (PoolRevision.objects.filter(pk=first.pk), {"member_count": len(sources)}),
        (PoolMember.objects.filter(revision=first), {"subject": c.subject}),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            rows.update(**change)
    with pytest.raises(IntegrityError), transaction.atomic():
        PoolMember.objects.filter(revision=first).delete()
    with pytest.raises(IntegrityError), transaction.atomic():
        PoolMember.objects.create(
            revision=first,
            position=len(sources),
            specimen=c,
            subject=c.subject,
            specimen_revision=c.revision,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        OrderedTest.objects.create(
            accession=target.accession,
            specimen=target,
            test=titre,
            test_revision=titre.current_revision,
            ordered_by=cs,
        )
    with pytest.raises(IntegrityError, match="complete ordered"), transaction.atomic():
        PoolRevision.objects.create(
            pool=pool, number=2, member_count=len(sources), created_by=cs, reason="Missing members"
        )
        check_deferred()
    with pytest.raises(IntegrityError), transaction.atomic():
        revision = PoolRevision.objects.create(
            pool=pool, number=2, member_count=len(sources), created_by=cs, reason="Wrong subject"
        )
        PoolMember.objects.create(
            revision=revision,
            position=1,
            specimen=a,
            subject=c.subject,
            specimen_revision=a.revision,
        )
    with pytest.raises(IntegrityError, match="pool subject"), transaction.atomic():
        Subject.objects.create(
            accession=a.accession, sequence=5, kind="pool", species=a.subject.species
        )
        check_deferred()
    cancel_accession(
        actor=cs,
        accession_id=a.accession_id,
        expected_revision=a.accession.revision,
        reason="Withdrawn",
    )
    with pytest.raises(ValidationError, match="cancelled"):
        amend(cs, target, [c, a])
    check_deferred()


def test_staff_forms_retain_safe_values_recheck_access_and_refuse_stale_choices(
    sources, cs, tech, sup, make_user, client, serum
):
    a, b, c = sources
    path = reverse("accessions:pool-add", args=[a.accession_id])
    client.force_login(make_user("invoices", "billing"))
    assert client.get(path).status_code == client.post(path).status_code == 403
    client.force_login(cs)
    form = client.get(path).context["form"]
    assert "subject" not in form.fields
    data = {
        "reference": "EXT-CASE",
        "members": [b.pk, a.pk],
        "shown": form.initial["shown"],
        "specimen_type": serum.pk,
        "containers": "1",
        "decision": "accepted",
        "coolant_state": "none",
        "collected_on": a.accession.collected_on.isoformat(),
    }
    invalid = client.post(path, data | {"members": [b.pk, b.pk]}).context["form"]
    assert invalid["reference"].value() == "EXT-CASE"
    assert "members" in invalid.errors and not Pool.objects.exists()
    client.force_login(sup)
    changed_actor = client.post(path, data)
    assert STALE in changed_actor.content.decode() and not Pool.objects.exists()
    client.force_login(cs)
    correct_specimen(
        actor=cs,
        specimen_id=c.pk,
        expected_revision=c.revision,
        containers=2,
        reason="Updated receipt record",
    )
    stale = client.post(path, data)
    assert STALE in stale.content.decode() and not Pool.objects.exists()
    data["shown"] = stale.context["form"].initial["shown"]
    response = client.post(path, data)
    assert response.status_code == 302
    target = Specimen.objects.get(subject__kind="pool")
    assert response.url == reverse("accessions:specimen-detail", args=[target.pk])
    for page in ["accessions:list", "accessions:specimen-list"]:
        found = client.get(reverse(page), {"q": "ext-case"})
        assert b"EXT-CASE" in found.content
    correction = reverse("accessions:pool-correct", args=[target.pk])
    client.force_login(tech)
    assert client.get(correction).status_code == client.post(correction).status_code == 403
    client.force_login(cs)
    shown = client.get(correction).context["form"].initial["pool_shown"]
    data = {"members": [c.pk, a.pk], "pool_shown": shown}
    invalid = client.post(correction, data)
    assert "reason" in invalid.context["form"].errors
    assert invalid.context["form"]["members"].value() == [str(c.pk), str(a.pk)]
    amend(cs, target, [b, c])
    stale = client.post(correction, data | {"reason": "Updated source"})
    assert STALE in stale.content.decode()
    assert target.subject.pool.revisions.count() == 2
    assert client.get(reverse("accessions:pool-correct", args=[b.pk])).status_code == 404


def test_one_pool_order_claim_never_transfers_to_another_or_an_individual(
    sources, cs, sup, titre, client
):
    from .test_order_views import drawn, order_data, order_url

    a, b, c = sources
    target = store(cs, [a, b])
    second = store(cs, [a, c], reference="EXT-B")
    test = set_limit(sup, titre, [a, b])
    client.force_login(cs)
    claim = drawn(client, target)
    for source, destination in [(second, target), (target, second), (a, target), (target, a)]:
        response = client.post(
            order_url(destination), order_data(drawn(client, source), tests=[test])
        )
        assert response.status_code == 200 and response.context["form"].errors
        assert not OrderedTest.objects.exists()
    amend(cs, target, [b, c])
    stale = client.post(order_url(target), order_data(claim, tests=[test]))
    assert stale.status_code == 200 and stale.context["form"].errors
    saved = client.post(order_url(target), order_data(drawn(client, target), tests=[test]))
    assert saved.status_code == 302
    order = OrderedTest.objects.get()
    assert order.specimen == target and order.test_revision == test.current_revision
    assert b"EXT-A" in client.get(reverse("accessions:order-detail", args=[order.pk])).content


def test_panel_respects_every_frozen_test_limit(sources, cs, sup, chem, titre, client):
    from catalog.panels import create_panel

    from .test_order_panels import order_from

    a, b, c = sources
    target = store(cs, [a, b])
    set_limit(sup, titre, sources)
    panel = create_panel(actor=sup, code="SYNTH", name="External record panel", tests=[chem, titre])
    client.force_login(cs)
    path = reverse("accessions:order-panel", args=[target.pk])
    assert b"External record panel" not in client.get(path).content
    with pytest.raises(ValidationError, match="no recorded pool limit"):
        order_from(cs, target, panel)
    assert not OrderedTest.objects.exists()
    set_limit(sup, chem, [a, b])
    assert b"External record panel" in client.get(path).content
    orders = order_from(cs, target, panel)
    assert {order.test_id for order in orders} == {chem.pk, titre.pk}
    assert all(order.specimen_id == target.pk for order in orders)
    with pytest.raises(ValidationError, match="allow fewer"):
        amend(cs, target, [a, b, c])


@pytest.mark.parametrize("correcting", [False, True])
@pytest.mark.parametrize("changed", [False, True])
def test_member_order_after_session_limit_and_invalid_post(
    sources, cs, serum, client, correcting, changed
):
    """The browser reads selected options in DOM order, including on a restored form."""
    import re

    from .test_premises_kept_typing import end_session_and_keep, kept_token
    from .test_views import drawn_value

    first, second, third = sources
    if correcting:
        target = store(cs, [first, second])
        url = reverse("accessions:pool-correct", args=[target.pk])
        field, text = "reason", "External record updated"
        data = {}
    else:
        url = reverse("accessions:pool-add", args=[first.accession_id])
        field, text = "reference", "EXTERNAL-DRAFT"
        data = {
            "specimen_type": str(serum.pk),
            "containers": "1",
            "collected_on": first.accession.collected_on.isoformat(),
            "decision": "accepted",
            "coolant_state": "none",
        }
    client.force_login(cs)
    original = client.get(url)
    claim = original.context["form"].kept_claim
    expected = [str(third.pk), str(first.pk)]
    data.update({claim: drawn_value(original, claim), field: text, "members": expected})
    end_session_and_keep(client, cs, kept_token(original), data)
    if changed:
        correct_specimen(
            actor=cs,
            specimen_id=third.pk,
            expected_revision=third.revision,
            containers=2,
            reason="Updated while the draft was kept",
        )
    client.force_login(cs)
    restored = client.get(url)
    assert b"data-vr-kept-restored" in restored.content
    assert restored.context["form"][field].value() == text

    def selected(response):
        control = response.context["form"]["members"]
        return re.findall(r'<option value="([0-9]+)"[^>]*selected', str(control))

    if changed:
        assert not selected(restored)
        assert STALE in restored.content.decode()
        return
    assert selected(restored) == expected
    invalid = client.post(
        url, data | {field: "", claim: drawn_value(restored, claim), "members": selected(restored)}
    )
    assert field in invalid.context["form"].errors
    assert selected(invalid) == expected
    saved = client.post(
        url, data | {claim: drawn_value(invalid, claim), "members": selected(invalid)}
    )
    assert saved.status_code == 302
    latest = Pool.objects.get().revisions.latest("number")
    assert list(latest.members.values_list("specimen_id", flat=True)) == [third.pk, first.pk]
