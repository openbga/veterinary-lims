import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from conditions.models import Condition, Match, Notification, Rule
from conditions.services import document, retire
from results.tests.conftest import review

pytestmark = pytest.mark.django_db


def test_multiple_current_rules_keep_each_review_fact(
    policy, order, value, complete_order_of, reviewer
):
    numeric = policy(values=("5.2", "<5.2"))
    policy(code="OTHER", values=(">5.2",))
    policy("HW", (value("NEG").pk,), code="CHOICE")
    policy("NOTE", ("Clear.",), code="TEXT")
    policy("NOTE", ("clear.",), code="CASE")
    accepted = review(reviewer, complete_order_of(order))
    found = Match.objects.filter(review=accepted.review)
    assert set(found.values_list("code", flat=True)) == {"LOCAL", "CHOICE", "TEXT"}
    match = found.get(code="LOCAL")
    assert match.rule.condition == numeric and match.rule.value == "5.2"
    assert match.result_revision.value_text == "5.20"


def test_correction_withdrawal_and_recording(sup, match, details):
    def act(action, previous=0, **data):
        return document(
            actor=sup, match_id=match.pk, expected_entry=previous, action=action, **data
        )

    first = act("record", **details)
    update = act(
        "correct",
        first.pk,
        reason="Corrected recipient.",
        **{**details, "person": "Other recipient"},
    )
    with pytest.raises(ValidationError):
        act("withdraw", first.pk, reason="Stale entry")
    withdrawn = act("withdraw", update.pk, reason="Recorded against the wrong match.")
    current = act("record", withdrawn.pk, **details)
    assert current.previous == withdrawn and update.previous == first
    for model in (Condition, Rule, Match, Notification):
        with pytest.raises(IntegrityError, match="cannot be updated"):
            with transaction.atomic():
                model.objects.all().update(id=model.objects.first().pk)
        with pytest.raises(IntegrityError, match="cannot be updated"):
            with transaction.atomic():
                model.objects.all()._raw_delete("default")


def test_a_correction_or_revision_that_changes_nothing_is_refused(sup, match, policy, details):
    first = document(actor=sup, action="record", match_id=match.pk, expected_entry=0, **details)
    with pytest.raises(ValidationError, match="Change at least one detail"):
        document(
            actor=sup,
            action="correct",
            match_id=match.pk,
            expected_entry=first.pk,
            reason="Nothing changed",
            **details,
        )
    assert match.entries.get() == first
    current = match.condition
    with pytest.raises(ValidationError, match="Change at least one detail"):
        policy(expected_revision=current.revision, reason="Nothing changed")
    assert Condition.objects.filter(code=current.code).count() == 1
    revised = policy(expected_revision=current.revision, reason="New edition", list_version="2")
    assert revised.revision == current.revision + 1


def test_retire(sup, policy, reviewer, complete_order_of, order):
    first = policy()
    retire(actor=sup, code=first.code, expected_revision=1, reason="Replaced by another policy.")
    review(reviewer, complete_order_of(order))
    assert not Match.objects.exists()


def test_hooks_only_belong_to_the_installed_application(policy, order, reviewer, complete_order_of):
    from django.conf import settings
    from django.test import override_settings

    from conditions.seed import demonstration
    from conditions.services import hold_policy, record_matches
    from results.review_seed import REVIEW_EXAMPLES
    from results.reviews import ACCEPTED, BEFORE_ACCEPTANCE

    def registrations(count):
        for registry, callback in (
            (BEFORE_ACCEPTANCE, hold_policy),
            (ACCEPTED, record_matches),
            (REVIEW_EXAMPLES, demonstration),
        ):
            assert registry.values().count(callback) == count
            assert registry.keys().count("conditions") == count

    registrations(1)
    policy()
    done = complete_order_of(order)
    with override_settings(
        INSTALLED_APPS=[a for a in settings.INSTALLED_APPS if a != "conditions"]
    ):
        registrations(0)
        assert review(reviewer, done).review.is_accepted
    registrations(1)
    assert not Match.objects.exists()


@pytest.mark.parametrize("ending", ["\n", "\r\n", "\r"])
def test_text_compares_breaks_across_transports_and_keeps_the_originals(
    ending, policy, order, tech, value, reviewer
):
    from results.tests.conftest import FULL_PANEL, complete, enter

    exact = "One" + ending + "Two"
    endings = ("\n", "\r\n", "\r")
    for index, stored in enumerate(endings):
        policy("NOTE", (" One" + stored + "Two ",), code=f"SAME-{index}")
    for index, other in enumerate(
        ("One\n\nTwo", "One \nTwo", "One\n Two", "One Two", "one\nTwo", "On\neTwo")
    ):
        policy("NOTE", (other,), code=f"OTHER-{index}")
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk, NOTE=exact))
    complete(tech, order)
    review(reviewer, order)
    found = Match.objects.order_by("code").select_related("rule", "result_revision")
    assert [(m.code, m.rule.value, m.result_revision.value_text) for m in found] == [
        (f"SAME-{index}", "One" + stored + "Two", exact) for index, stored in enumerate(endings)
    ]


def test_numeric_equality_uses_the_unit_qualifier_and_exact_decimal(
    policy, order, tech, value, reviewer
):
    from decimal import Decimal

    from results.tests.conftest import FULL_PANEL, complete, enter

    policy(values=("< 999999999999.99", ">5.20"))
    policy(values=("999999999999.99", "<999999999999.98", ">999999999999.99"), code="OTHER")
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk, GLU="<999999999999.99"))
    complete(tech, order)
    review(reviewer, order)
    match = Match.objects.get()
    assert match.code == "LOCAL"
    assert match.rule.number == match.result_revision.value_decimal == Decimal("999999999999.99")
    assert match.rule.qualifier == match.result_revision.qualifier == "<"


def test_returns_and_unavailable_values_create_nothing(policy, order, tech, value, reviewer):
    from results.tests.conftest import FULL_PANEL, complete, enter

    policy()
    policy("NOTE", ("Example missing",), code="TEXT")
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk, NOTE=("not done", "Example missing")))
    complete(tech, order)
    review(reviewer, order, decision="returned", reason="Check the entry.")
    assert not Match.objects.exists()
    enter(tech, order, {"GLU": "5.21"}, reason="Revised value")
    complete(tech, order)
    review(reviewer, order)
    assert not Match.objects.exists()


def test_identity_survives_renamed_choice_but_excludes_another_unit(
    sup, policy, order, grams, value, reviewer, complete_order_of
):
    from catalog.choice_lists import update_choice_value
    from catalog.lab_tests import update_component
    from conditions.services import catalog_line

    done = complete_order_of(order)
    component = order.test.components.get(code="GLU")
    chosen = value("NEG")
    before = catalog_line(sup, order.test.components.get(code="HW").pk)
    old = policy("HW", (chosen.pk,), code="CHOICE")
    update_choice_value(
        actor=sup,
        choice_value_id=chosen.pk,
        expected_revision=chosen.revision,
        reason="Administrative change",
        label="Another label",
    )
    with pytest.raises(ValidationError, match="catalog line"):
        policy("HW", (chosen.pk,), code="STALE", shown=before.claim)
    new = policy("HW", (chosen.pk,), code="RENAMED")
    assert old.rules.get().value == chosen.label and new.rules.get().value == "Another label"
    prior = policy(code="ORIGINAL")
    update_component(
        actor=sup,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Different unit",
        unit=grams.pk,
    )
    policy(code="CHANGED")
    review(reviewer, done)
    assert set(Match.objects.values_list("code", flat=True)) == {"CHOICE", "RENAMED", "ORIGINAL"}
    assert Match.objects.get(code="ORIGINAL").condition == prior


def test_audit_failure_rolls_back_acceptance_publication_and_notification(
    monkeypatch, sup, policy, order, complete_order_of, reviewer, details
):
    from accessions.order_models import OrderStatus
    from core.models import AuditEvent
    from results.models import Review

    def failed(**kwargs):
        raise RuntimeError("Test failure")

    done = complete_order_of(order)
    with monkeypatch.context() as patch:
        patch.setattr("conditions.services.record_event", failed)
        with pytest.raises(RuntimeError, match="Test failure"):
            policy()
        assert not Rule.objects.exists() and not Condition.objects.exists()
    policy()
    before = AuditEvent.objects.count()
    with monkeypatch.context() as patch:
        patch.setattr("conditions.services.record_event", failed)
        with pytest.raises(RuntimeError, match="Test failure"):
            review(reviewer, done)
        done.refresh_from_db()
        assert done.status == OrderStatus.COMPLETE and not Review.objects.exists()
        assert not Match.objects.exists() and AuditEvent.objects.count() == before
    review(reviewer, done)
    match = Match.objects.get()
    monkeypatch.setattr("conditions.services.record_event", failed)
    with pytest.raises(RuntimeError, match="Test failure"):
        document(actor=sup, match_id=match.pk, action="record", expected_entry=0, **details)
    assert not Notification.objects.exists()


def test_closed_sets_match_clock_and_existing_entries_are_protected_by_postgres(
    sup, match, details
):
    from datetime import timedelta

    from django.utils import timezone

    with pytest.raises(IntegrityError, match="closed"), transaction.atomic():
        Rule.objects.create(condition=match.condition, value="1", number=1)
    with pytest.raises(IntegrityError, match="accepted review"), transaction.atomic():
        Match.objects.create(
            code=match.code,
            review=match.review,
            rule=match.rule,
            result_revision=match.result_revision,
            due_at=match.due_at + timedelta(seconds=1),
        )
    first = document(actor=sup, action="record", match_id=match.pk, expected_entry=0, **details)
    latest = document(
        actor=sup,
        action="correct",
        match_id=match.pk,
        expected_entry=first.pk,
        reason="Correct details",
        **{**details, "person": "Other recipient"},
    )
    with pytest.raises(IntegrityError, match="latest entry"), transaction.atomic():
        Notification.objects.create(
            match=match,
            previous=first,
            action="withdraw",
            reason="Stale entry",
            recorded_by=sup,
            recorded_at=timezone.now(),
        )
    assert match.entries.get(successor__isnull=True) == latest


def test_an_existing_match_keeps_the_original_policy_clock_and_notification(
    sup, match, policy, details
):
    from conditions.services import hold_policy, record_matches

    first = document(actor=sup, action="record", match_id=match.pk, expected_entry=0, **details)
    new = policy(expected_revision=1, reason="Replaced", target_minutes=1)
    with transaction.atomic():
        hold_policy()
        record_matches(match.review)
    retire(actor=sup, code=new.code, expected_revision=new.revision, reason="No longer used")
    persisted = Match.objects.get()
    assert persisted.rule == match.rule and persisted.review == match.review
    assert persisted.due_at == match.due_at and persisted.entries.get() == first


def test_ahead_worker_cannot_make_a_published_condition_disappear(
    monkeypatch, policy, order, complete_order_of, reviewer
):
    from datetime import timedelta

    from django.utils import timezone

    done = complete_order_of(order)
    now = timezone.now()
    with monkeypatch.context() as other_worker:
        other_worker.setattr(timezone, "now", lambda: now + timedelta(seconds=1))
        published = policy()
    monkeypatch.setattr(timezone, "now", lambda: now)
    accepted = review(reviewer, done)
    match = Match.objects.get()
    assert match.review == accepted.review and match.condition == published
    assert match.review.reviewed_at >= published.published_at
    assert match.due_at == match.review.reviewed_at + timedelta(minutes=published.target_minutes)


def test_notification_times_use_the_same_clock_after_each_lock(monkeypatch, sup, match, details):
    from datetime import timedelta

    from django.utils import timezone

    from results.reviews import database_time

    now = database_time()
    monkeypatch.setattr(timezone, "now", lambda: now + timedelta(seconds=1))

    def record(when):
        return document(
            actor=sup,
            match_id=match.pk,
            action="record",
            expected_entry=0,
            **{**details, "notified_at": when},
        )

    with monkeypatch.context() as clock:
        clock.setattr("conditions.services.database_time", lambda: now)
        with pytest.raises(ValidationError, match="already made"):
            record(now + timedelta(microseconds=1))
        first = record(now)
    assert first.notified_at == first.recorded_at == now
    monkeypatch.setattr(timezone, "now", lambda: now - timedelta(seconds=1))
    last = document(
        actor=sup,
        match_id=match.pk,
        action="withdraw",
        expected_entry=first.pk,
        reason="Recorded on wrong match.",
    )
    assert last.recorded_at >= first.recorded_at


@pytest.mark.usefixtures("without_review_rules")
def test_reacceptance_of_an_unchanged_and_then_replaced_result(
    policy, sup, order, tech, reviewer, complete_order_of, details
):
    """Simulate a reopened order in the rollback-only fixture. All condition guards stay on."""
    from accessions.order_models import OrderedTest, OrderStatus
    from conditions.selectors import MATCHES
    from results.tests.conftest import complete, enter

    def reopen():
        OrderedTest.objects.filter(pk=order.pk).update(status=OrderStatus.IN_PROGRESS)

    def queue(status):
        return MATCHES.filtered(sup, {"status": status})

    policy()
    review(reviewer, complete_order_of(order))
    original = queue("pending").get()
    entry = document(actor=sup, action="record", match_id=original.pk, expected_entry=0, **details)
    reopen()
    assert queue("earlier").get() == original and not queue("recorded").exists()
    with pytest.raises(ValidationError, match="changed"):
        document(
            actor=sup,
            action="withdraw",
            match_id=original.pk,
            expected_entry=entry.pk,
            reason="Stale form",
        )
    complete(tech, order)
    review(reviewer, order)
    existing = queue("recorded").get()
    assert (
        existing == original
        and existing.entries.get() == entry
        and existing.due_at == original.due_at
    )
    reopen()
    enter(tech, order, {"GLU": "5.21"}, reason="First change")
    enter(tech, order, {"GLU": "5.20"}, reason="Corrected back to the previous value")
    complete(tech, order)
    final = review(reviewer, order)
    assert queue("earlier").get() == original and not queue("recorded").exists()
    replacement = queue("pending").get()
    assert replacement.review == final.review and replacement.result_revision.number == 3
    assert replacement.result_revision != original.result_revision
    assert not replacement.entries.exists() and original.entries.get() == entry
