"""Previously supplied, entirely invented codes. A reference is an existing record only."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import F
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.derived import correct_derived_specimen
from accessions.order_models import OrderedTest
from accessions.specimen_models import DerivedKind, Specimen
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_concurrency import race
from catalog.choice_lists import add_choice_value, update_choice_value
from catalog.lab_tests import add_component, update_component
from catalog.models import ChoiceValue
from catalog.tests.test_culture_lists import lists
from core.models import AuditEvent
from results import findings, services
from results.findings import GROWTH, NO_GROWTH, Reference
from results.forms import claim_text
from results.models import ResultRevision
from results.services import Line, ShownClaim, save_results
from results.tests.conftest import complete, review
from results.tests.test_derived_specimens import derive  # noqa: F401
from results.tests.test_review_integrity import record_revision

pytestmark = pytest.mark.django_db


@pytest.fixture
def example(sup, tech, make_test, clinpath, serum, specimen, derive):  # noqa: F811
    amount, identification = lists(sup)

    def code(vocabulary, key):
        return add_choice_value(
            actor=sup, choice_list_id=vocabulary.pk, code=key, label=f"Example {key}"
        )

    test = make_test("EX-TEST", "Supplied findings", clinpath, [], [serum], components=[])
    component = add_component(
        actor=sup,
        test_id=test.pk,
        code="EX-R",
        name="Supplied finding",
        kind="culture",
        amount_list=amount,
        identification_list=identification,
    )
    order = place(tech, specimen, test)[0]
    return SimpleNamespace(
        component=component,
        order=order,
        first=derive(specimen, DerivedKind.ISOLATE),
        second=derive(specimen, DerivedKind.ISOLATE),
        amount=code(amount, "AX7"),
        initial=code(identification, "IX3"),
        replacement=code(identification, "IX4"),
    )


def save(actor, example, *rows, outcome=GROWTH, reason="", **kwargs):
    args = {
        "order_id": example.order.pk,
        "expected_revision": OrderedTest.objects.get(pk=example.order.pk).revision,
        "shown": ShownClaim(
            units={}, values=dict(ChoiceValue.objects.values_list("pk", "revision"))
        ),
        "lines": {example.component.pk: Line(value=outcome, findings=rows)},
        "reason": reason,
    }
    return save_results(actor=actor, **(args | kwargs)).results[0]


def posting(example):
    pk = example.component.pk
    return {
        "shown": claim_text([], ChoiceValue.objects.all()),
        "expected_revision": OrderedTest.objects.get(pk=example.order.pk).revision,
        f"line-{pk}": GROWTH,
        f"line-{pk}-{example.first.pk}-amount": str(example.amount.pk),
        f"line-{pk}-{example.first.pk}-identification": str(example.initial.pk),
        f"line-{pk}-{example.second.pk}-amount": "",
        f"line-{pk}-{example.second.pk}-identification": "",
    }


def test_stable_references_and_reasoned_history_use_ordered_lists(
    example, tech, sup, reviewer, client, authorize_review
):
    x = example
    first = Reference(x.first.pk, x.amount.pk)
    second = Reference(x.second.pk, x.amount.pk, x.initial.pk)
    original = save(tech, x, second, first)
    assert [row["reference"] for row in original.findings] == [x.first.code, x.second.code]
    assert original.findings[0]["identification"] is None
    assert original.findings[1]["identification"]["code"] == x.initial.code
    with pytest.raises(ValidationError, match="Nothing changed"):
        save(tech, x, first, second)
    # Moving the component off the current test and retiring an amount must not
    # change a prior order or relabel an already copied amount on another edit.
    update_component(
        actor=sup,
        component_id=x.component.pk,
        expected_revision=1,
        reason="Retire this line.",
        is_active=False,
    )
    update_choice_value(
        actor=sup,
        choice_value_id=x.amount.pk,
        expected_revision=1,
        reason="Update wording.",
        label="Later label",
        is_active=False,
    )
    supplied = Reference(x.first.pk, x.amount.pk, x.initial.pk)
    replacement = Reference(x.first.pk, x.amount.pk, x.replacement.pk)
    with pytest.raises(ValidationError, match="why"):
        save(tech, x, supplied, second)
    save(tech, x, supplied, second, reason="Additional supplied entry.")
    with pytest.raises(ValidationError, match="why"):
        save(sup, x, replacement, second, reason="   ")
    changed = save(sup, x, replacement, second, reason="Corrected the external record.")
    assert original.pk == changed.pk
    assert changed.findings[0]["amount"]["label"] == x.amount.label
    assert changed.findings[1] == original.findings[1]
    assert changed.findings[0]["identification"]["code"] == x.replacement.code
    history = list(changed.revisions.all())
    assert [r.changed_by for r in history] == [tech, tech, sup]
    assert [r.number for r in history] == [1, 2, 3]
    assert history[0].findings == original.findings
    assert history[1].findings[0]["identification"]["code"] == x.initial.code
    assert history[2].reason == "Corrected the external record."
    assert history[2].changed_at == changed.changed_at
    events = AuditEvent.objects.filter(object_type="results.result", object_id=str(changed.pk))
    assert events.count() == 3
    for event in events:
        assert not event.reason and not event.before
        assert x.amount.code not in str(event.after)
        assert x.initial.code not in str(event.after)
        assert x.replacement.code not in str(event.after)
        assert x.first.code not in str(event.after)
    client.force_login(tech)
    for name in ("results:order", "results:complete", "accessions:order-detail"):
        text = client.get(reverse(name, args=[x.order.pk])).content.decode()
        assert x.first.code in text and x.replacement.label in text
        assert x.amount.label in text and "Later label" not in text
        if name == "results:order":
            assert findings.PENDING in text and history[2].reason in text
    complete(tech, x.order)
    # Each author holds a review grant too, so only independence refuses the review.
    for author in (tech, sup):
        with pytest.raises(ValidationError, match="entered or changed"):
            review(authorize_review(author), x.order)
    client.force_login(reviewer)
    preview = client.get(reverse("results:review", args=[x.order.pk])).content.decode()
    assert x.replacement.label in preview and history[2].reason in preview
    review(reviewer, x.order)
    with pytest.raises(ValidationError, match="reviewed"):
        save(sup, x, supplied, second, reason="Requires an amendment.")
    with pytest.raises(IntegrityError, match="reviewed"), transaction.atomic():
        x.order.results.update(revision=F("revision") + 1)
    with pytest.raises(IntegrityError, match="never changed"), transaction.atomic():
        changed.revisions.update(findings=[])


def test_only_existing_children_and_the_ordered_lists_are_admitted(
    example,
    tech,
    sup,
    add,
    derive,  # noqa: F811
    receive,
    cow,
    farm,
    client,
):
    x = example
    wrong_parent = derive(add(decision="accepted"), DerivedKind.ISOLATE)
    other = receive(submitter=farm, animals=[cow])
    foreign = derive(
        add(accession_id=other.pk, subject=other.subjects.get().pk, decision="accepted"),
        DerivedKind.ISOLATE,
    )
    unrelated = derive(x.order.specimen)
    nested = derive(x.first, DerivedKind.ISOLATE)
    valid = Reference(x.first.pk, x.amount.pk)
    initial_count = Specimen.objects.count()
    for invalid in (
        x.order.specimen.pk,
        wrong_parent.pk,
        foreign.pk,
        unrelated.pk,
        nested.pk,
        0,
        True,
        2**80,
    ):
        with pytest.raises(ValidationError, match="existing reference"):
            save(tech, x, Reference(invalid, x.amount.pk))
    for rows in (
        (),
        (valid, valid),
        (valid, {}),
        (Reference(x.first.pk, None),),
        (Reference(x.first.pk, True),),
        (Reference(x.first.pk, x.initial.pk),),
        (Reference(x.first.pk, x.amount.pk, x.amount.pk),),
        (Reference(x.first.pk, x.amount.pk, 2**80),),
    ):
        with pytest.raises(ValidationError):
            save(tech, x, *rows)
    for state in ("", "Other", NO_GROWTH):
        with pytest.raises(ValidationError):
            save(tech, x, valid, outcome=state)
    with pytest.raises(ValidationError, match="code changed"):
        save(tech, x, valid, shown=ShownClaim({}, {}))
    client.force_login(tech)
    entry = reverse("results:enter", args=[x.order.pk])
    text = client.get(entry).content.decode()
    assert x.first.code in text and x.second.code in text
    for row in (foreign, wrong_parent, unrelated, nested):
        assert row.code not in text
    forged = posting(x) | {f"line-{x.component.pk}-{foreign.pk}-amount": x.amount.pk}
    assert client.post(entry, forged).status_code == 200
    assert not x.order.results.exists()
    assert Specimen.objects.count() == initial_count
    plain = save(tech, x, outcome=NO_GROWTH)
    assert plain.value_text == NO_GROWTH and plain.findings is None
    save(tech, x, valid, reason="Additional report.")
    declined = save(
        sup, x, lines={x.component.pk: Line(not_done="No value supplied.")}, reason="Correction."
    )
    assert declined.is_not_done and declined.findings is None and not declined.value_text
    assert declined.revisions.get(number=2).findings[0]["reference"] == x.first.code


def test_role_gate_stale_catalog_and_validation_keep_input(
    example, tech, sup, make_user, clinic, other, client
):
    x = example
    entry = reverse("results:enter", args=[x.order.pk])
    page = reverse("results:order", args=[x.order.pk])
    data = posting(x)
    for actor in (
        make_user("inactive", "technologist", is_active=False),
        make_user("none"),
        make_user("billing", "billing"),
        make_user("own", client=clinic),
        make_user("outside", client=other),
    ):
        with pytest.raises(PermissionDenied):
            save(actor, x, Reference(x.first.pk, x.amount.pk))
        client.force_login(actor)
        assert client.get(entry).status_code in (302, 403)
        assert client.post(entry, data).status_code in (302, 403)
        if actor.client_id:
            assert client.get(page).status_code in (403, 404)
    client.force_login(tech)
    amount = f"line-{x.component.pk}-{x.first.pk}-amount"
    code = f"line-{x.component.pk}-{x.first.pk}-identification"
    missing = client.post(entry, data | {amount: ""}).context["form"]
    assert findings.AMOUNT_NEEDED in missing.errors[amount]
    assert missing[code].value() == str(x.initial.pk)
    update_choice_value(
        actor=sup,
        choice_value_id=x.initial.pk,
        expected_revision=1,
        reason="Correction.",
        label="Updated label",
    )
    stale = client.post(entry, data).context["form"]
    assert findings.CHANGED in stale.errors[code] and stale[amount].value() == str(x.amount.pk)
    assert not ResultRevision.objects.exists()
    assert client.post(entry, posting(x)).status_code == 302
    assert x.order.results.get().findings[0]["identification"]["label"] == "Updated label"
    moved = client.post(entry, data | {code: "", "reason": "Prior form."})
    assert services.ORDER_CHANGED in moved.context["form"].non_field_errors()
    assert x.order.results.get().revision == 1
    update_choice_value(
        actor=sup,
        choice_value_id=x.replacement.pk,
        expected_revision=1,
        reason="Retire code.",
        is_active=False,
    )
    with pytest.raises(ValidationError, match="active value"):
        save(sup, x, Reference(x.first.pk, x.amount.pk, x.replacement.pk), reason="Later.")


def test_reclassified_reference_refuses_entire_submission_even_with_another_valid_row(
    example, tech, sup, client
):
    x = example
    client.force_login(tech)
    url = reverse("results:enter", args=[x.order.pk])
    initial = client.get(url)
    valid = f"line-{x.component.pk}-{x.first.pk}-amount"
    removed = f"line-{x.component.pk}-{x.second.pk}-amount"
    fields = initial.context["form"].fields
    assert valid in fields and removed in fields
    data = posting(x) | {removed: str(x.amount.pk)}
    old = x.second
    correct_derived_specimen(
        actor=sup,
        specimen_id=old.pk,
        expected_revision=old.revision,
        parent_revision=old.parent.revision,
        kind=DerivedKind.ALIQUOT,
        specimen_type=old.specimen_type,
        type_shown=old.specimen_type.name,
        made_on=old.made_on,
        reason="Record reclassified.",
    )
    refused = client.post(url, data)
    assert refused.status_code == 200
    form = refused.context["form"]
    assert services.UNKNOWN_LINE in form.non_field_errors()
    assert form[valid].value() == str(x.amount.pk) and removed not in form.fields
    # If the form was valid just before the correction committed, the service
    # still checks the whole submitted set under the accession lock.
    with pytest.raises(ValidationError, match="existing reference"):
        save(tech, x, Reference(x.first.pk, x.amount.pk), Reference(old.pk, x.amount.pk))
    assert not x.order.results.exists()
    assert not AuditEvent.objects.filter(action="result.entered").exists()


def test_missing_amount_keeps_other_claims_locked_and_refreshed_once(
    example, tech, sup, client, monkeypatch
):
    from results import views

    x = example
    client.force_login(tech)
    url = reverse("results:enter", args=[x.order.pk])
    amount = f"line-{x.component.pk}-{x.first.pk}-amount"
    identification = f"line-{x.component.pk}-{x.first.pk}-identification"
    data = posting(x) | {amount: ""}
    update_choice_value(
        actor=sup,
        choice_value_id=x.initial.pk,
        expected_revision=1,
        reason="Correct local entry.",
        label="Updated IX3",
    )
    with CaptureQueriesContext(connection) as queries:
        page = client.post(url, data)
    assert any(
        '"catalog_choicevalue"' in q["sql"] and "FOR SHARE" in q["sql"].upper()
        for q in queries.captured_queries
    )
    form = page.context["form"]
    assert dict(form.errors) == {
        amount: [findings.AMOUNT_NEEDED],
        identification: [findings.CHANGED],
    }
    assert form[identification].value() == str(x.initial.pk)
    assert "Updated IX3" in page.content.decode()
    assert not x.order.results.exists()

    # Retire the term between comparing the claims and drawing the response.
    # The final reading must show the new refusal, even though it was active
    # when the partial submission was checked under lock.
    compare = views.compare_claims

    def retire_after_comparison(**kwargs):
        errors = compare(**kwargs)
        update_choice_value(
            actor=sup,
            choice_value_id=x.initial.pk,
            expected_revision=2,
            reason="Retire local entry.",
            is_active=False,
        )
        return errors

    monkeypatch.setattr(views, "compare_claims", retire_after_comparison)
    again = client.post(url, posting(x) | {amount: ""}).context["form"]
    assert dict(again.errors) == {
        amount: [findings.AMOUNT_NEEDED],
        identification: [findings.NOT_OFFERED, findings.CHANGED],
    }
    assert not x.order.results.exists()


def test_failure_recording_audit_rolls_back_each_change(example, tech, monkeypatch):
    x = example
    row = Reference(x.first.pk, x.amount.pk)
    before = OrderedTest.objects.get(pk=x.order.pk)
    original = services.record_event

    def refuse(**event):
        original(**event)
        if event["action"].startswith("result."):
            raise RuntimeError("Simulated audit failure.")

    with monkeypatch.context() as patch:
        patch.setattr(services, "record_event", refuse)
        with pytest.raises(RuntimeError, match="audit failure"):
            save(tech, x, row)
    assert not ResultRevision.objects.exists()
    assert not AuditEvent.objects.filter(action="result.entered").exists()
    x.order.refresh_from_db()
    assert (x.order.revision, x.order.status) == (before.revision, before.status)
    original_result = save(tech, x, row)
    monkeypatch.setattr(services, "record_event", refuse)
    with pytest.raises(RuntimeError, match="audit failure"):
        save(tech, x, outcome=NO_GROWTH, reason="Change.")
    assert x.order.results.get().findings == original_result.findings
    assert original_result.revisions.count() == 1


def test_database_rejects_bad_copies_links_and_reclassification(
    example,
    tech,
    sup,
    derive,  # noqa: F811
    add,
):
    x = example
    row = Reference(x.first.pk, x.amount.pk, x.initial.pk)
    result = save(tech, x, row)
    specimen = x.first
    foreign = derive(add(decision="accepted"), DerivedKind.ISOLATE)
    original = result.findings[0]
    for broken in (
        [],
        [original, original],
        [{}],
        [original | {"reference": "Other"}],
        [original | {"specimen": foreign.pk, "reference": foreign.code}],
        [original | {"amount": original["identification"]}],
        [original | {"identification": original["amount"]}],
        [original | {"amount": original["amount"] | {"label": "Changed"}}],
        [original | {"identification": original["identification"] | {"revision": 2}}],
        [original | {"amount": None}],
        [original | {"extra": "Other"}],
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            x.order.results.update(revision=2, findings=broken)
    with pytest.raises(IntegrityError, match="records its result"), transaction.atomic():
        copy = deepcopy(result.findings)
        copy[0]["identification"] = None
        result.revision += 1
        result.save()
        record_revision(result, actor=tech, reason="Mismatch.", findings=copy)
    with pytest.raises(IntegrityError, match="current finding"), transaction.atomic():
        Specimen.objects.filter(pk=specimen.pk).update(kind=DerivedKind.ALIQUOT)
    with pytest.raises(ValidationError, match="current result"):
        correct_derived_specimen(
            actor=sup,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            parent_revision=specimen.parent.revision,
            kind=DerivedKind.ALIQUOT,
            specimen_type=specimen.specimen_type,
            type_shown=specimen.specimen_type.name,
            made_on=specimen.made_on,
            reason="Change of classification.",
        )


@pytest.mark.django_db(transaction=True)
def test_simultaneous_replacements_and_changed_term_do_not_overwrite(example, tech, sup):
    x = example
    row = Reference(x.first.pk, x.amount.pk)
    save(tech, x, row)
    one = Reference(x.first.pk, x.amount.pk, x.initial.pk)
    two = Reference(x.first.pk, x.amount.pk, x.replacement.pk)
    shown = ShownClaim({}, dict(ChoiceValue.objects.values_list("pk", "revision")))
    revision = OrderedTest.objects.get(pk=x.order.pk).revision
    _, stale = race(
        lambda: save(tech, x, one, expected_revision=revision, reason="First correction."),
        lambda: save(sup, x, two, expected_revision=revision, reason="Other correction."),
    )
    assert isinstance(stale, ValidationError) and services.ORDER_CHANGED in stale.messages
    _, changed = race(
        lambda: update_choice_value(
            actor=sup,
            choice_value_id=x.replacement.pk,
            expected_revision=1,
            reason="Rename.",
            label="New local wording",
        ),
        lambda: save(tech, x, two, shown=shown, reason="A later correction."),
    )
    assert isinstance(changed, ValidationError) and findings.CHANGED in changed.messages
    assert x.order.results.get().findings[0]["identification"]["code"] == x.initial.code
    assert ResultRevision.objects.count() == 2
