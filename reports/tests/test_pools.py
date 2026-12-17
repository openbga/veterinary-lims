"""Attribution from the signed entry page to a released, immutable report."""

import json

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from accessions.add_ons import final_released
from accessions.derived import add_derived_specimen
from accessions.orders import cancel_order
from accessions.pool_models import PoolRevision
from accessions.pool_rules import FINAL_RELEASED, RELEASED
from accessions.pool_selectors import membership_open
from accessions.pools import HAS_RESULTS
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import place
from accessions.tests.pool_fixtures import amend, choice, set_limit, source_records, store
from accessions.tests.test_add_ons import request_for
from accessions.tests.test_bulk_receipt import submission  # noqa: F401
from accessions.tests.test_bulk_results import received, route  # noqa: F401
from accessions.tests.test_order_concurrency import race
from animals.models import Animal
from core.models import AuditEvent
from reports import pdf
from reports.content import read_accession
from reports.display import shown
from results.models import Flag, Judgement, Result
from results.tests.conftest import complete, enter, review
from results.tests.test_intervals import interval  # noqa: F401

from .conftest import claim_now, finish, pdf_text, release
from .test_portal import portal_account

pytest_plugins = ["accessions.tests.pool_fixtures"]
pytestmark = pytest.mark.django_db

VALUE = {"RESULT": "EXT-READING"}


def test_entry_correction_review_and_one_frozen_result(
    sources, titre, cs, tech, sup, releaser, client
):
    a, b, c = sources
    target = store(cs, [b, a])
    accession = target.accession
    (order,) = place(cs, target, set_limit(sup, titre, [b, a]))
    client.force_login(tech)
    entry = reverse("results:enter", args=[order.pk])
    assert b.display_code in client.get(entry).content.decode()
    version = order.revision
    amend(cs, target, [b, c])
    with pytest.raises(ValidationError):
        enter(tech, order, VALUE, expected_revision=version)
    assert not Result.objects.filter(order=order).exists()
    enter(tech, order, VALUE)
    assert not membership_open(target)
    assert (
        reverse("accessions:pool-correct", args=[target.pk])
        not in client.get(reverse("accessions:specimen-detail", args=[target.pk])).content.decode()
    )
    with pytest.raises(ValidationError, match=HAS_RESULTS):
        amend(cs, target, [a, c])
    pool = target.subject.pool
    with pytest.raises(IntegrityError, match="after results"), transaction.atomic():
        PoolRevision.objects.create(
            pool=pool, number=3, member_count=2, reason="Too late", created_by=cs
        )
    assert (
        c.display_code in client.get(reverse("results:complete", args=[order.pk])).content.decode()
    )
    complete(tech, order)
    client.force_login(releaser)
    for page in ["results:order", "results:review"]:
        response = client.get(reverse(page, args=[order.pk]))
        assert response.status_code == 200
        assert response.context["pool_revision"] == pool.revisions.latest("number")
        assert (
            b.display_code in response.content.decode()
            and c.display_code in response.content.decode()
        )
    review(releaser, order)
    event = AuditEvent.objects.get(action="orderedtest.reviewed")
    assert event.after["pool_membership"] == pool.revisions.latest("number").pk
    version = release(releaser, accession).version
    frozen = json.loads(version.content)
    assert frozen["format"] == 4 and len(frozen["animals"]) == len(sources)
    assert frozen["pools"] == [
        {
            "place": target.subject.sequence,
            "number": "EXT-A",
            "species": b.subject.species_name,
            "revision": 2,
            "members": [
                {
                    "specimen": s.display_code,
                    "animal": s.subject.sequence,
                    "number": s.subject.number,
                }
                for s in [b, c]
            ],
        }
    ]
    assert "Corrected the supplied list" not in version.content
    listed = [s for s in frozen["specimens"] if "pool" in s]
    assert len(listed) == 1 and listed[0]["pool"] == target.subject.sequence
    assert not {"animal", "group"}.intersection(listed[0])
    for rendered in [
        client.get(reverse("reports:version", args=[version.pk])).content.decode(),
        " ".join(pdf_text(version.pdf)),
    ]:
        assert rendered.count("EXT-READING") == 1
        assert "Pool EXT-A" in rendered and "Membership 2" in rendered
        assert rendered.count(b.display_code) >= 2 and rendered.count(c.display_code) >= 2
    original = (version.content, bytes(version.pdf))
    Animal.objects.filter(pk=b.subject.animal_id).update(name="Later synthetic name")
    set_limit(sup, titre, sources)
    version.refresh_from_db()
    assert (version.content, bytes(version.pdf)) == original
    with pytest.raises(ValidationError, match=FINAL_RELEASED):
        store(cs, [b, c], reference="EXT-OTHER")


def test_a_new_pool_may_follow_a_preliminary_report_until_a_final_one(
    sources, titre, cs, tech, sup, releaser, client
):
    a, b, c = sources
    first = store(cs, [a, b])
    accession = first.accession
    limited = set_limit(sup, titre, sources)
    (done,) = place(cs, first, limited)
    (pending,) = place(cs, c, limited)
    finish(done, tech, releaser, VALUE)
    release(releaser, accession)
    accession.refresh_from_db()
    assert not final_released(accession)
    client.force_login(cs)
    add = reverse("accessions:pool-add", args=[accession.pk])
    assert client.get(add).status_code == 200
    later = store(cs, [b, c], reference="EXT-LATER")
    assert not membership_open(later)
    with pytest.raises(ValidationError, match=RELEASED):
        amend(cs, later, [a, c])
    finish(pending, tech, releaser)
    release(releaser, accession)
    for reopened in [False, True]:
        if reopened:
            place(cs, c, titre, requested_by="add_on", add_on=request_for(c))
        accession.refresh_from_db()
        assert final_released(accession)
        with pytest.raises(ValidationError, match=FINAL_RELEASED):
            store(cs, [a, c], reference=f"EXT-FINAL-{reopened}")
        response = client.get(add, follow=True)
        assert FINAL_RELEASED in response.content.decode()
    assert accession.subjects.filter(kind="pool").count() == 2


def test_three_individual_orders_stay_in_the_column_and_the_pool_is_separate(
    received,  # noqa: F811
    cs,
    tech,
    sup,
    panel,
    titre,
    releaser,
    client,
    interval,  # noqa: F811
):
    first, second, third = received.orders.order_by("specimen__sequence")
    a, b, c = (order.specimen for order in [first, second, third])
    target = store(cs, [c, a, b])
    set_limit(sup, panel, [c, a, b])
    panel.refresh_from_db()
    (order,) = place(cs, target, panel)
    interval("ALB", low="32.0", high="37.0")
    enter(tech, order, {"ALB": "31.0"})
    line = Result.objects.get(order=order)
    assert line.flag == Flag.NONE and line.interval_id is None
    assert line.judgement == Judgement.NO_INTERVAL and line.age_days is None
    client.force_login(tech)
    column = client.get(route(received, "ALB"))
    assert set(column.context["form"].names.values()) == {first.pk, second.pk, third.pk}
    finish(place(cs, target, set_limit(sup, titre, [c, a, b]))[0], tech, releaser, VALUE)
    version = release(releaser, received).version
    frozen = json.loads(version.content)
    layout = shown(frozen)
    assert len(layout["animal_rows"]) == 3 and "EXT-READING" not in str(layout["animal_rows"])
    assert [item["code"] for item in layout["detail_specimens"]] == [target.display_code]
    members = frozen["pools"][0]["members"]
    assert [(m["reference"], m["tube"]) for m in members] == [
        ("T-5", True),
        ("003", True),
        ("AN-000901", False),
    ]
    text = " ".join(pdf_text(version.pdf))
    assert text.count("EXT-READING") == 1 and "Tube 003" in text
    assert "31.0" not in json.dumps(frozen["pools"])


def test_receipt_reference_belongs_only_to_exact_specimen_and_animal(
    received,  # noqa: F811
    cs,
    serum,
):
    first, second, third = received.orders.order_by("specimen__sequence")
    a, b, c = (order.specimen for order in [first, second, third])
    target = store(cs, [a, b])
    original = target.subject.pool.revisions.get().members.get(specimen=a)
    amend(cs, target, [b, c])
    cancel_order(
        actor=cs, order_id=first.pk, expected_revision=first.revision, reason="Wrong subject"
    )
    moved = correct_specimen(
        actor=cs,
        specimen_id=a.pk,
        subject=c.subject_id,
        expected_revision=a.revision,
        reason="Updated external register",
    )
    child = add_derived_specimen(
        actor=cs,
        parent_id=b.pk,
        expected_revision=b.revision,
        kind="slide",
        made_on=received.collected_on,
        specimen_type=serum,
        type_shown=serum.name,
    )
    options = choice(cs, received)
    assert "T-5" not in options.labels[moved.pk]
    assert "AN-000901" not in options.labels[child.pk].split(" · ")[2:]
    amend(cs, target, [child, moved])
    original.refresh_from_db()
    assert original.receipt_row.reference == "003" and original.subject_id == a.subject_id
    members = read_accession(received.pk).content["pools"][0]["members"]
    assert [m["specimen"] for m in members] == [child.display_code, moved.display_code]
    assert all("reference" not in m and "tube" not in m for m in members)


def test_organization_site_authorization_and_unordered_roster_freezes_on_release(
    receive, rex, rex2, site, clinic, serum, titre, cs, tech, sup, releaser, client, make_user
):
    accession = receive(animals=[rex, rex2], submitter_site=site)
    records = source_records(cs, accession, serum)
    target = store(cs, records)
    other = store(cs, records, reference="EXT-B")
    finish(place(cs, target, set_limit(sup, titre, records))[0], tech, releaser, VALUE)
    prior = claim_now(accession)
    amend(cs, other, records[::-1])
    with pytest.raises(ValidationError):
        release(releaser, accession, shown=prior)
    version = release(releaser, accession).version
    with pytest.raises(ValidationError, match=RELEASED):
        amend(cs, other, records)
    url = reverse("portal_reports:pdf", args=[version.pk])
    account = portal_account(make_user, "authorized", clinic, sites=[site])
    client.force_login(account)
    assert client.get(url).content == bytes(version.pdf)
    for page, pk in [("accessions:pool-add", accession.pk), ("accessions:pool-correct", target.pk)]:
        path = reverse(page, args=[pk])
        assert client.get(path).status_code == client.post(path).status_code == 403
    client.force_login(portal_account(make_user, "unassigned", clinic))
    denied = client.get(url)
    assert denied.status_code == 404 and b"EXT-A" not in denied.content


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first_result", [False, True])
def test_correction_and_first_entry_serialize(first_result, sources, cs, sup, tech, titre):
    a, b, c = sources
    target = store(cs, [a, b])
    (order,) = place(cs, target, set_limit(sup, titre, [a, b]))

    def correct():
        return amend(cs, target, [a, c])

    def record():
        return enter(tech, order, VALUE, expected_revision=order.revision)

    first, second = race(record, correct) if first_result else race(correct, record)
    assert not isinstance(first, ValidationError)
    assert isinstance(second, ValidationError)
    assert Result.objects.filter(order=order).exists() == first_result
    assert target.subject.pool.revisions.count() == (1 if first_result else 2)


def test_long_adjacent_rosters_repeat_full_identifiers(accession, reviewed_order, releaser):
    """Drive the renderer with synthetic text tall enough to span several sheets."""
    version = release(releaser, accession).version
    content = json.loads(version.content)
    content["format"] = 4
    content["pools"] = [
        {
            "number": letter * 60,
            "species": "Synthetic",
            "revision": 1,
            "place": place,
            "members": [
                {"specimen": f"MEMBER-{letter}-{n:04d}", "number": f"ANIMAL-{letter}-{n:04d}"}
                for n in range(120)
            ],
        }
        for letter, place in [("W", 2), ("M", 3)]
    ]
    pages = pdf_text(pdf.render(content, json.loads(version.release)))
    for letter in ["W", "M"]:
        references = [text for text in pages if f"MEMBER-{letter}-" in text]
        assert len(references) > 1
        for text in references:
            plain = "".join(text.split())
            assert letter * 60 in plain and "Member specimen" in text
        joined = " ".join(references)
        for n in range(120):
            assert joined.count(f"MEMBER-{letter}-{n:04d}") == 1
            assert joined.count(f"ANIMAL-{letter}-{n:04d}") == 1


def test_pool_labels_do_not_query_per_row_on_staff_pages(
    sources, cs, sup, tech, titre, releaser, client
):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    a, b, _ = sources
    test = set_limit(sup, titre, [a, b])
    client.force_login(releaser)
    for number in range(3):
        for state in ["OPEN", "REVIEW", "RETURNED"]:
            target = store(cs, [a, b], reference=f"EXT-{state}-{number}")
            (order,) = place(cs, target, test)
            if state != "OPEN":
                enter(tech, order, VALUE)
                complete(tech, order)
            if state == "RETURNED":
                review(releaser, order, "returned", "Check source identifier")

    for page_name, args, state in [
        ("accessions:detail", [a.accession_id], "OPEN"),
        ("accessions:worklist", [test.section_id], "OPEN"),
        ("results:worklist", [test.section_id], "OPEN"),
        ("results:review-queue", [], "REVIEW"),
        ("results:returned", [], "RETURNED"),
    ]:
        with CaptureQueriesContext(connection) as queries:
            page = client.get(reverse(page_name, args=args))
            assert page.status_code == 200
            for number in range(3):
                assert f"EXT-{state}-{number}" in page.content.decode()
        # A join contributes none. The accession can prefetch all pool subjects once.
        pool_reads = [q["sql"] for q in queries if 'FROM "accessions_pool"' in q["sql"]]
        assert len(pool_reads) == (1 if page_name == "accessions:detail" else 0), page_name
