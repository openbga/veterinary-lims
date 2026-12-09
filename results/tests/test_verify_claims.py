"""Second-round result-entry checks on synthetic orders, through the service and rendered form."""

from datetime import timedelta

import pytest
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import strip_tags

from accessions.tests.order_fixtures import place
from catalog.choice_lists import update_choice_value
from results import services
from results.models import TEXT_MAX, OrderComment, Result
from results.tests.conftest import as_lines, claim_now, enter
from results.tests.test_review_forms import Controls, change_unit, field
from results.tests.test_views import lines_of

pytestmark = pytest.mark.django_db


def relabel(sup, choice, label):
    update_choice_value(
        actor=sup,
        choice_value_id=choice.pk,
        expected_revision=choice.revision,
        reason="Clarify the synthetic choice.",
        label=label,
    )


@pytest.mark.parametrize("invalid", ["other-number", "same-choice", "reason"])
def test_service_compares_each_claim_when_another_input_is_invalid(
    tech, sup, order, value, grams, invalid
):
    """All inputs use the API's declared types, including the invalid value or reason."""
    enter(tech, order, {"ALB": "3.0"}, comment="Sample A.")
    order.refresh_from_db()
    revision, shown = order.revision, claim_now(order)
    pos = value("POS")
    change_unit(sup, grams)
    relabel(sup, pos, "Reactive")
    enter(sup, order, {}, comment="Sample B.", reason="Correct the sample description.")
    codes = lines_of(order)
    other_input = as_lines(order, {"ALB": "3", "HW": pos.pk})
    reason = "Rechecked the panel."
    if invalid == "other-number":
        other_input[codes["RATIO"]] = services.Line("1.5")
    elif invalid == "same-choice":
        # A choice and a reason for not doing it are mutually exclusive. The selected
        # choice still carries the original label's claim.
        other_input[codes["HW"]] = services.Line(pos.pk, "Synthetic quantity insufficient.")
    else:
        reason = "r" * (TEXT_MAX + 1)
    with pytest.raises(ValidationError) as refusal:
        services.save_results(
            actor=tech,
            order_id=order.pk,
            lines=other_input,
            expected_revision=revision,
            shown=shown,
            comment="Sample A.",
            reason=reason,
        )
    assert OrderComment.objects.get(order=order).text == "Sample B."
    assert list(Result.objects.filter(order=order).values_list("value_text", flat=True)) == ["3.0"]
    errors = refusal.value.message_dict
    required = {
        NON_FIELD_ERRORS: services.ORDER_CHANGED,
        "comment": services.COMMENT_CHANGED,
        field(order, "ALB"): services.UNIT_CHANGED.format(symbol="g/dL"),
        field(order, "HW"): services.CHOICE_CHANGED.format(label="Reactive"),
    }
    missing = {
        key: message for key, message in required.items() if message not in errors.get(key, [])
    }
    assert not missing, {"missing_changed_claims": missing, "reported_errors": errors}


def test_stale_claims_on_a_form_field_error_are_checked_under_lock(
    client, tech, sup, order, value, grams
):
    enter(tech, order, {}, comment="Sample A.")
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    before = Controls(client.get(url)).claim()
    pos = value("POS")
    change_unit(sup, grams)
    relabel(sup, pos, "Reactive")
    enter(sup, order, {}, comment="Sample B.", reason="Correct the sample description.")
    alb, hw, note = (field(order, code) for code in ("ALB", "HW", "NOTE"))
    # The user filled every dependent field. A different form field exceeds its length.
    with CaptureQueriesContext(connection) as queries:
        response = client.post(
            url,
            {
                **before,
                alb: "3.1",
                hw: str(pos.pk),
                note: "x" * (TEXT_MAX + 1),
                "comment": "Sample A.",
                "reason": "Synthetic recheck.",
            },
        )
    assert response.status_code == 200 and not Result.objects.filter(order=order).exists()
    form = response.context["form"]
    assert note in form.errors
    assert services.COMMENT_CHANGED in form.errors["comment"]
    assert services.UNIT_CHANGED.format(symbol="g/dL") in form.errors[alb]
    assert services.CHOICE_CHANGED.format(label="Reactive") in form.errors[hw]
    assert "Sample B." in strip_tags(response.content.decode())
    expected = {
        "catalog_unit": "FOR SHARE",
        "catalog_choicevalue": "FOR SHARE",
        "results_ordercomment": "FOR UPDATE",
    }
    sql = [q["sql"] for q in queries.captured_queries]
    missing = [
        table
        for table, lock in expected.items()
        if not any(f'"{table}"' in query and lock in query.upper() for query in sql)
    ]
    assert not missing, f"Required claims lacked their database row locks: {missing}"


def test_ordinary_retry_does_not_restore_an_untouched_superseded_comment(tech, sup, order):
    def submitted(response):
        controls = Controls(response)
        form = response.context["form"]
        return {
            **{name: form[name].value() or "" for name in form.fields},
            **controls.claim(),
            "csrfmiddlewaretoken": controls.inputs["csrfmiddlewaretoken"],
        }

    enter(tech, order, {"ALB": "4.0"}, comment="First synthetic aliquot.")
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    given = submitted(client.get(url))
    given[field(order, "ALB")] = "4.5"
    given["reason"] = "Correct the numeric transcription."
    newer = "Second synthetic aliquot."
    enter(sup, order, {}, comment=newer, reason="Correct the sample identification.")
    refused = client.post(url, given)
    assert refused.status_code == 200
    assert newer in strip_tags(refused.content.decode())
    assert OrderComment.objects.get(order=order).text == newer
    # Resubmit the entire redrawn form without editing any field.
    retry = client.post(url, submitted(refused))
    assert retry.status_code in (200, 302)
    assert OrderComment.objects.get(order=order).text == newer


@pytest.mark.parametrize("field_name", ["value", "not_done", "comment", "reason"])
def test_unencodable_narrative_is_an_ordinary_service_refusal(tech, order, field_name):
    """An unpaired UTF-16 surrogate is a Python str which PostgreSQL UTF-8 cannot store."""
    enter(tech, order, {"NOTE": "First synthetic reading."}, comment="First sample.")
    unencodable = "Sample " + chr(0xD800)
    values = {"NOTE": "Corrected synthetic reading."}
    extras = {"reason": "Synthetic correction."}
    if field_name == "value":
        values["NOTE"] = unencodable
    elif field_name == "not_done":
        values["NOTE"] = ("not done", unencodable)
    else:
        extras[field_name] = unencodable
    with pytest.raises(ValidationError):
        enter(tech, order, values, **extras)
    assert Result.objects.get(order=order).revision == 1
    assert OrderComment.objects.get(order=order).revision == 1


def test_completion_page_shows_the_age_used_for_its_numeric_results(
    client, tech, panel, add, subject
):
    collection_day = subject.birth_date + timedelta(days=10)
    specimen = add(decision="accepted", collected_on=collection_day)
    order = place(tech, specimen, panel)[0]
    enter(tech, order, {"ALB": "11.0"})
    result = Result.objects.get(order=order)
    assert result.age_days == 10 and result.collected_on == collection_day

    client.force_login(tech)
    response = client.get(reverse("results:complete", args=[order.pk]))
    assert response.status_code == 200
    assert response.context["age_days"] == 10
    assert "10 days" in " ".join(strip_tags(response.content.decode()).split())
