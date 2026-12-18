"""Previously reported synthetic titres on the ordered revision, from entry to PDF."""

import json
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F
from django.urls import reverse

from accessions.tests.order_fixtures import place
from animals.models import Animal
from authorizations.tests.helpers import authorize
from catalog.lab_tests import add_component, update_component
from catalog.models import ResultKind
from core.models import AuditEvent
from reports.content import read_accession
from reports.tests.conftest import laboratory, pdf_text, release  # noqa: F401
from results.display import judgement_note
from results.models import Result, ResultRevision
from results.tests.conftest import complete, enter, grant_review, review
from results.tests.test_review_integrity import record_revision
from results.tests.test_views import post_data

pytestmark = pytest.mark.django_db


# The shared entry team holds Clinical pathology grants. This module's test belongs to serology,
# so the people who work on it here hold that section's grants as well.
@pytest.fixture
def sup(sup, serology):
    authorize(sup, sup, serology)
    return sup


@pytest.fixture
def tech(tech, sup, serology):
    authorize(sup, tech, serology)
    return tech


@pytest.fixture
def reviewer(reviewer, sup, serology):
    authorize(sup, reviewer, serology, action="review")
    return reviewer


@pytest.fixture
def endpoint(make_test, serology, serum, sup, dog, cattle):
    test = make_test("DEMO", "Invented test", serology, [], [serum], components=[])
    return add_component(
        actor=sup,
        test_id=test.pk,
        code="END",
        name="Reported titre",
        kind=ResultKind.TITRE,
        titre_series="1:11 1:37 1:83 1:141 1:999999999999",
        titre_cutoffs="DOG 1:11 1:83\nCATTLE 1:37 1:141",
    )


@pytest.fixture
def ordered(endpoint, tech, specimen):
    return place(tech, specimen, endpoint.test)[0]


def test_boundaries_and_qualifiers_are_recorded_exactly(ordered, tech):
    cases = [
        ("<1:11", "negative"),
        ("1:11", "negative"),
        ("1:37", "suspect"),
        ("1:83", "positive"),
        ("1:141", "positive"),
        ("> 1:999999999999", "positive"),
        ("< 1:37", "ambiguous"),
        (">1:37", "ambiguous"),
        ("<1:83", "ambiguous"),
        (">1:11", "ambiguous"),
    ]
    for index, (text, outcome) in enumerate(cases, 1):
        reason = "" if index == 1 else "Corrected from the invented report."
        enter(tech, ordered, {"END": text}, reason=reason)
        result = ordered.results.get()
        revision = result.revisions.get(number=index)
        assert revision.reason == reason
        for row in (result, revision):
            assert row.value_text == text
            assert row.qualifier == (text[0] if text[0] in "<>" else "")
            assert row.titre_reciprocal == Decimal(text.split(":")[1])
            assert row.titre_interpretation == outcome
            assert row.titre_species == "DOG" and not row.titre_is_demo
            assert row.value_decimal is None and not row.has_interval and not row.flag
        if outcome == "ambiguous":
            assert "No interpretation" in judgement_note(result)
        event = AuditEvent.objects.get(
            object_type="results.result",
            object_id=str(result.pk),
            after__revision=index,
        )
        assert event.actor_id == tech.pk and event.reason == reason
        assert event.action == ("result.entered" if index == 1 else "result.changed")
        assert "value_text" not in event.after and "titre_interpretation" not in event.after


def test_same_reported_value_uses_each_orders_species(
    ordered, endpoint, tech, add, receive, farm, cow
):
    second = receive(submitter=farm, animals=[cow])
    specimen = add(accession_id=second.pk, subject=second.subjects.get().pk, decision="accepted")
    other = place(tech, specimen, endpoint.test)[0]
    assert ordered.test_revision_id == other.test_revision_id
    dog_value = enter(tech, ordered, {"END": "1:37"}).results[0]
    cow_value = enter(tech, other, {"END": "1:37"}).results[0]
    assert (dog_value.titre_species, dog_value.titre_interpretation) == ("DOG", "suspect")
    assert (cow_value.titre_species, cow_value.titre_interpretation) == ("CATTLE", "negative")


def test_invalid_inputs_are_not_saved_or_rounded(ordered, tech):
    for value in (
        "1:37.0",
        "37",
        "2:37",
        "1:037",
        "1:-37",
        "1:0",
        "1:38",
        "<1:38",
        ">1:38",
        "1:３７",
        "1:3e1",
        "<=1:37",
        "<  1:37",
        ">\t1:37",
        "1:9999999999999",
        "1:37\0",
        37,
        37.0,
        Decimal("37"),
    ):
        with pytest.raises(ValidationError):
            enter(tech, ordered, {"END": value})
    assert not ordered.results.exists()
    assert not AuditEvent.objects.filter(action="result.entered").exists()


def test_uses_copied_species_and_frozen_settings_including_no_rule(
    ordered, endpoint, sup, tech, add, cattle, rex
):
    # A corrected source record has no effect on the copied subject or its order.
    Animal.objects.filter(pk=rex.pk).update(species=cattle, breed=None)
    update_component(
        actor=sup,
        component_id=endpoint.pk,
        expected_revision=endpoint.revision,
        reason="Later rules",
        titre_series="1:37 1:83",
        titre_cutoffs="CATTLE 1:37 1:83",
    )
    old = enter(tech, ordered, {"END": "1:37"}).results[0]
    assert (old.titre_species, old.titre_interpretation) == ("DOG", "suspect")
    answer = enter(tech, ordered, {"END": "1:141"}, reason="Changed dilution").results[0]
    assert answer.titre_interpretation == "positive"
    later = place(tech, add(decision="accepted"), endpoint.test)[0]
    with pytest.raises(ValidationError, match="order's series"):
        enter(tech, later, {"END": "1:141"})
    value = enter(tech, later, {"END": "1:37"}).results[0]
    assert (value.titre_species, value.titre_interpretation) == ("DOG", "no_rule")
    assert "No cutoffs for this species" in judgement_note(value)


def test_correction_stale_entry_and_not_done(ordered, tech, sup):
    enter(tech, ordered, {"END": "> 1:141"})
    with pytest.raises(ValidationError, match="Nothing changed"):
        enter(tech, ordered, {"END": ">1:141"})
    with pytest.raises(ValidationError, match="why"):
        enter(tech, ordered, {"END": "1:11"})
    with pytest.raises(ValidationError, match="changed since"):
        enter(sup, ordered, {"END": "1:11"}, expected_revision=1, reason="Stale page.")
    enter(sup, ordered, {"END": ("not done", "No value supplied.")}, reason="Wrong record.")
    saved = ordered.results.get()
    assert saved.revision == 2 and saved.is_not_done
    for row in (saved, saved.revisions.get(number=2)):
        assert row.titre_reciprocal is None and not row.titre_interpretation
        assert not row.titre_species and not row.titre_is_demo and not row.qualifier
    first = saved.revisions.get(number=1)
    assert first.value_text == "> 1:141" and first.titre_interpretation == "positive"
    assert first.changed_by == tech and saved.changed_by == sup
    with pytest.raises(IntegrityError, match="never changed"), transaction.atomic():
        ResultRevision.objects.filter(pk=first.pk).update(titre_interpretation="negative")


def test_database_checks_titre_details_and_each_revision(ordered, tech):
    result = enter(tech, ordered, {"END": "1:37"}).results[0]
    for change in (
        {"titre_reciprocal": Decimal("83")},
        {"titre_reciprocal": Decimal("37.0")},
        {"titre_interpretation": "positive"},
        {"titre_species": "CATTLE"},
        {"titre_is_demo": True},
        {"qualifier": ">"},
        {"value_text": "1:037"},
        {"value_text": "1:38", "titre_reciprocal": Decimal("38")},
    ):
        with pytest.raises(IntegrityError, match="titre"), transaction.atomic():
            Result.objects.filter(pk=result.pk).update(revision=F("revision") + 1, **change)
    for change in (
        {"titre_reciprocal": Decimal("83")},
        {"titre_interpretation": "negative"},
        {"titre_species": "CATTLE"},
        {"titre_is_demo": True},
    ):
        with pytest.raises(IntegrityError, match="records its result"), transaction.atomic():
            result.refresh_from_db()
            result.revision += 1
            result.save()
            record_revision(result, actor=tech, reason="Test revision agreement.", **change)


def _numeric_note(page):
    """The note under numeric results; the help drawer's culture fields also say "Each number"."""
    return any(f"Each number {verb}" in page for verb in ("is judged", "was judged", "shows"))


def test_access_reviewed_lock_and_release_keep_reported_text(
    ordered, tech, sup, serology, reviewer, make_user, other, client
):
    entry = reverse("results:enter", args=[ordered.pk])
    data = post_data(ordered, {"END": "< 1:11"})
    for refused in (make_user("reader", "billing"), make_user("portal", client=other)):
        with pytest.raises(PermissionDenied):
            enter(refused, ordered, {"END": "1:37"})
        client.force_login(refused)
        assert client.post(entry, data).status_code == 403
    client.force_login(tech)
    assert client.post(entry, data).status_code == 302
    order_page = client.get(reverse("accessions:order-detail", args=[ordered.pk]))
    assert "<td>Titre</td>" in order_page.content.decode()
    for route in ("results:enter", "results:order", "results:complete", "accessions:order-detail"):
        page = client.get(reverse(route, args=[ordered.pk])).content.decode()
        assert "&lt; 1:11" in page and "Negative (DOG)" in page
        if route.startswith("results:"):
            assert "cutoffs saved with the order" in page and not _numeric_note(page)
    complete(tech, ordered)
    # The entrant holds a review grant too, so only independence refuses the review.
    authorize(sup, grant_review(tech), serology, action="review")
    with pytest.raises(ValidationError, match="entered or changed"):
        review(tech, ordered)
    client.force_login(reviewer)
    preview = client.get(reverse("results:review", args=[ordered.pk])).content.decode()
    assert "&lt; 1:11" in preview and "Negative (DOG)" in preview
    assert "cutoffs saved with the order" in preview and not _numeric_note(preview)
    pending = read_accession(ordered.accession_id).content
    assert "Negative (DOG)" not in json.dumps(pending)
    review(reviewer, ordered)
    with pytest.raises(ValidationError, match="reviewed"):
        enter(tech, ordered, {"END": "1:37"}, reason="No longer editable.")
    with pytest.raises(IntegrityError, match="reviewed"), transaction.atomic():
        ordered.results.update(revision=F("revision") + 1)
    version = release(reviewer, ordered.accession).version
    line = json.loads(version.content)["specimens"][0]["tests"][0]["lines"][0]
    assert line["value"] == "< 1:11" and line["note"] == "Negative (DOG)"
    text = " ".join(" ".join(pdf_text(version.pdf)).split())
    assert "< 1:11" in text and "Negative (DOG)" in text


def test_mixed_order_keeps_numeric_guidance_and_each_kind_label(
    endpoint, tech, sup, specimen, client
):
    add_component(
        actor=sup,
        test_id=endpoint.test_id,
        code="NUMBER",
        name="Example number",
        kind=ResultKind.NUMERIC,
        decimals=1,
    )
    (order,) = place(tech, specimen, endpoint.test)
    client.force_login(tech)
    entry = client.get(reverse("results:enter", args=[order.pk])).content.decode()
    assert "Each number is judged" in entry and "cutoffs saved with the order" in entry
    detail = client.get(reverse("accessions:order-detail", args=[order.pk])).content.decode()
    assert "<td>Titre</td>" in detail and "<td>Numeric, 1 decimal place</td>" in detail
    enter(tech, order, {"END": "1:83", "NUMBER": "12.0"})
    number = order.results.get(kind="numeric")
    assert number.value_decimal == Decimal("12.0") and number.titre_reciprocal is None
    assert order.results.get(kind="titre").titre_interpretation == "positive"


def test_demo_requires_a_new_test_catalog(accession, tech, sup, django_assert_num_queries):
    from core.seeding import SeedContext
    from results.titre_seed import seed_titre

    # Reference lists and an accession can be new even when the tests are the lab's own.
    ctx = SeedContext(
        password="Unused fixture password",
        created={"catalog": {"new": True}, "accessions": {"first": accession}},
    )
    with django_assert_num_queries(0):
        seed_titre(ctx, supervisor=sup, entrant=tech)
