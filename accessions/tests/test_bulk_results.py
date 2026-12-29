"""Column entry is new value entry on the original specimen orders, never review."""

from dataclasses import replace
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from accessions.bulk import commit, preview
from accessions.order_models import OrderStatus
from accessions.tests.order_fixtures import shown
from accessions.tests.test_bulk_receipt import submission  # noqa: F401
from accessions.tests.test_views import drawn_value
from authorizations.tests.helpers import authorize
from catalog.lab_tests import add_component
from core.models import AuditEvent
from reports.tests.conftest import releaser  # noqa: F401
from results.bulk import save_column
from results.models import Result
from results.tests.conftest import (
    complete,
    enter,
    grams,  # noqa: F401
    grant_review,
    mmol,  # noqa: F401
    panel,  # noqa: F401
    posneg,  # noqa: F401
    review,
    value,  # noqa: F401
)

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db


# The accessions fixtures hold no personal grant. The people who enter this module's panel
# results hold one for its section, Clinical pathology.
@pytest.fixture
def sup(sup, clinpath):
    authorize(sup, sup, clinpath)
    return sup


@pytest.fixture
def tech(tech, sup, clinpath):
    authorize(sup, tech, clinpath)
    return tech


@pytest.fixture
def received(cs, submission, panel):  # noqa: F811
    data = replace(submission, tests=shown(panel))
    return commit(actor=cs, submission=data, token=preview(actor=cs, submission=data).token)


def route(accession, code):
    order = accession.orders.first()
    component = order.test.components.get(code=code)
    return reverse("results:bulk-entry", args=[accession.pk, order.test_revision_id, component.pk])


def filled(client, path, *values):
    response = client.get(path)
    assert response.status_code == 200
    names = response.context["form"].names
    return {**dict(zip(names, values, strict=True)), "shown": drawn_value(response, "shown")}


def test_each_column_exact_values_and_independent_review(received, client, tech, value, releaser):  # noqa: F811
    client.force_login(tech)
    body = client.get(reverse("accessions:detail", args=[received.pk])).content.decode()
    assert "Enter results by column" in body
    first, second, third = received.orders.order_by("specimen__sequence")
    for code, values in (
        ("ALB", ("12.0", "<9.1", "")),
        ("GLU", ("1.40", "", "")),
        ("RATIO", ("7", "", "")),
        ("HW", (value("NEG").pk, "", "")),
        ("NOTE", ("Checked", "", "")),
    ):
        path = route(received, code)
        assert path in body
        saved = client.post(path, filled(client, path, *values))
        assert saved.status_code == 302
    assert Result.objects.get(order=first, component__code="GLU").value_text == "1.40"
    assert Result.objects.get(order=first, component__code="ALB").value_decimal == Decimal("12.0")
    assert Result.objects.get(order=first, component__code="HW").choice == value("NEG")
    assert Result.objects.get(order=second, component__code="ALB").value_text == "<9.1"
    assert not Result.objects.filter(order=third).exists()
    first.refresh_from_db()
    assert first.status == OrderStatus.IN_PROGRESS
    complete(tech, first)
    with pytest.raises((ValidationError, PermissionDenied)):
        review(grant_review(tech), first)
    review(releaser, first)
    first.refresh_from_db()
    assert first.status == OrderStatus.REVIEWED
    path = route(received, "ALB")
    reopened = client.get(path)
    assert set(reopened.context["form"].names.values()) == {third.pk}
    forged = filled(client, path, "1.0")
    forged[f"result-{first.pk}-{first.test.components.get(code='ALB').pk}"] = "9.0"
    assert client.post(path, forged).context["form"].errors
    assert not Result.objects.filter(order=third).exists()
    assert Result.objects.get(order=first, component__code="ALB").value_text == "12.0"


def test_refusal_is_atomic_and_retains_typing(received, client, tech):
    client.force_login(tech)
    path = route(received, "ALB")
    data = filled(client, path, "1.2", "1.234", "1.3")
    count = AuditEvent.objects.count()
    refused = client.post(path, data)
    assert refused.status_code == 200
    assert "1.234" in refused.content.decode() and "1.2" in refused.content.decode()
    assert list(refused.context["form"].names)[1] in refused.context["form"].errors
    assert not Result.objects.exists() and AuditEvent.objects.count() == count
    assert set(received.orders.values_list("status", flat=True)) == {OrderStatus.ORDERED}


def test_column_claim_follows_account_unit_component_and_order(received, client, tech, sup, grams):  # noqa: F811
    path = route(received, "ALB")
    client.force_login(tech)
    data = filled(client, path, "1.2", "1.0", "")
    client.force_login(sup)
    assert client.post(path, data).context["form"].errors
    client.force_login(tech)
    assert client.post(route(received, "NOTE"), data).context["form"].errors
    repeated = data | {"shown": [data["shown"], data["shown"]]}
    assert client.post(path, repeated).context["form"].non_field_errors()
    grams.revision += 1
    grams.save()
    assert client.post(path, data).context["form"].errors
    assert not Result.objects.exists()
    current = filled(client, path, "1.2", "1.0", "")
    enter(sup, received.orders.first(), {"ALB": "9.0"})
    stale = client.post(path, current)
    assert stale.status_code == 200 and "changed" in stale.content.decode()
    assert Result.objects.get().value_text == "9.0"


def test_role_and_receipt_boundaries(received, cs, client, tech, receive, rex):
    path = route(received, "NOTE")
    client.force_login(cs)
    assert client.get(path).status_code == 403
    assert client.post(path, {}).status_code == 403
    detail = client.get(reverse("accessions:detail", args=[received.pk]))
    assert path not in detail.content.decode()
    with pytest.raises(PermissionDenied):
        save_column(
            actor=cs, accession_id=received.pk, revision_id=1, component_id=1, token="", values={}
        )
    client.force_login(tech)
    other = receive(animals=[rex])
    assert (
        client.get(path.replace(f"/{received.pk}/column/", f"/{other.pk}/column/")).status_code
        == 404
    )


def test_invalid_cell_does_not_silently_refresh_a_changed_column(
    received,
    client,
    tech,
    grams,  # noqa: F811
):
    client.force_login(tech)
    path = route(received, "ALB")
    data = filled(client, path, "1.2", "9" * 41, "")
    grams.revision += 1
    grams.save()
    response = client.post(path, data)
    form = response.context["form"]
    assert "This column changed" in str(form.non_field_errors())
    assert list(form.names)[1] in form.errors
    assert form[list(form.names)[0]].value() == "1.2"
    assert not Result.objects.exists()
    # The operator sees a fresh column together with the explicit warning.
    current = data | {"shown": drawn_value(response, "shown"), list(form.names)[1]: "1.3"}
    assert client.post(path, current).status_code == 302
    assert Result.objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_concurrent_column_saves_cannot_overwrite_a_result(received, client, tech):
    from accessions.tests.test_order_concurrency import race

    client.force_login(tech)
    token = filled(client, route(received, "NOTE"), "", "", "")["shown"]
    order = received.orders.first()
    component = order.test.components.get(code="NOTE")

    def write(text):
        return save_column(
            actor=tech,
            accession_id=received.pk,
            revision_id=order.test_revision_id,
            component_id=component.pk,
            token=token,
            values={order.pk: text},
        )

    saved, refused = race(lambda: write("First value"), lambda: write("Later value"))
    assert saved == 1 and isinstance(refused, ValidationError)
    assert "column changed" in str(refused) and Result.objects.get().value_text == "First value"


@pytest.mark.parametrize("state", ["cancelled", "reassigned", "all"])
def test_withdrawn_rows_keep_their_own_typing_without_edit_controls(
    received, client, tech, cs, state
):
    from accessions.orders import cancel_order
    from accessions.specimens import correct_specimen

    client.force_login(tech)
    path = route(received, "NOTE")
    data = filled(client, path, "Still open", "Original row <two>", "")
    first, middle, last = received.orders.order_by("specimen__sequence")
    original = middle.specimen.subject
    for order in [first, middle, last] if state == "all" else [middle]:
        cancel_order(
            actor=cs, order_id=order.pk, expected_revision=order.revision, reason="Replaced"
        )
    if state == "reassigned":
        correct_specimen(
            actor=cs,
            specimen_id=middle.specimen_id,
            expected_revision=middle.specimen.revision,
            subject=last.specimen.subject_id,
            reason="Animal corrected",
        )
    response = client.post(path, data)
    assert response.status_code == 200
    form = response.context["form"]
    assert "column changed" in str(form.non_field_errors()) and not Result.objects.exists()
    assert "Original row &lt;two&gt;" in response.content.decode()
    assert "Original row <two>" not in response.content.decode()
    assert all(item["field"] is None for item in form.rows if item["cell"].withdrawn)
    retained = next(item for item in form.rows if item["cell"].order == middle)
    assert retained["cell"].original.subject == original
    expected = "Specimen reassigned" if state == "reassigned" else "Cancelled"
    assert retained["saved"] == expected
    if state == "all":
        assert not form.names and response.context["not_editable"]
        assert "Save results</button>" not in response.content.decode()
        assert client.get(path).status_code == 404
    else:
        assert set(form.names.values()) == {first.pk, last.pk}
        retry = {k: v for k, v in data.items() if k in form.names}
        retry["shown"] = drawn_value(response, "shown")
        assert client.post(path, retry).status_code == 302
        assert Result.objects.get().order == first


def test_retired_choice_stays_selected_only_for_its_own_animal(received, client, tech, sup, value):  # noqa: F811
    from catalog.choice_lists import add_choice_value, create_choice_list, update_choice_value

    client.force_login(tech)
    path = route(received, "HW")
    selected = value("POS")
    data = filled(client, path, selected.pk, value("NEG").pk, "")
    foreign = create_choice_list(actor=sup, code="OTHER", name="Other choices")
    unrelated = add_choice_value(
        actor=sup, choice_list_id=foreign.pk, code="HIDDEN", label="Unrelated record"
    )
    for choice in (selected, unrelated):
        update_choice_value(
            actor=sup,
            choice_value_id=choice.pk,
            expected_revision=choice.revision,
            reason="Retire choice",
            is_active=False,
        )
    response = client.post(path, data)
    form = response.context["form"]
    assert "column changed" in str(form.non_field_errors())
    first, second, last = form.names
    assert "This choice was retired" in str(form.errors[first])
    field = str(form[first]).replace("\n", "")
    assert f'value="{selected.pk}" selected>Positive (retired)' in field
    assert "Positive" not in str(form[second]) + str(form[last])
    assert not Result.objects.exists()
    data["shown"] = drawn_value(response, "shown")
    assert first in client.post(path, data).context["form"].errors
    refused = client.post(path, data | {first: unrelated.pk})
    assert "Unrelated record" not in refused.content.decode() and not Result.objects.exists()
    assert client.post(path, data | {first: ""}).status_code == 302
    assert Result.objects.get().choice == value("NEG")


def test_saving_after_access_revocation_never_echoes_posted_values(received, client, tech):
    path = route(received, "NOTE")
    client.force_login(tech)
    data = filled(client, path, "Do not redraw this", "", "")
    tech.groups.clear()
    response = client.post(path, data)
    assert response.status_code == 403 and b"Do not redraw this" not in response.content
    assert not Result.objects.exists()


def test_signed_and_qualified_readings_have_a_text_keyboard(received, client, tech):
    client.force_login(tech)
    path = route(received, "ALB")
    page = client.get(path)
    form = page.context["form"]
    for name in form.names:
        widget = form.fields[name].widget
        assert widget.input_type == "text" and "inputmode" not in widget.attrs
    assert "Include a minus sign, &lt; or &gt;" in page.content.decode()
    values = ("<1.0", "-1.0", ">2.0")
    assert client.post(path, filled(client, path, *values)).status_code == 302
    orders = received.orders.order_by("specimen__sequence")
    assert tuple(order.results.get().value_text for order in orders) == values


def test_the_column_of_an_accession_stays_in_english(received, client, tech):
    """It shares its form with a run's column, which is in the person's language (core.language)."""
    from core.language import LANGUAGE_KEY
    from core.models import UserPreference
    from results.bulk import NOTHING_ENTERED

    UserPreference.objects.create(user=tech, key=LANGUAGE_KEY, value="ar")
    client.force_login(tech)
    path = route(received, "ALB")
    data = filled(client, path, "1,5", "<", "")
    form = client.post(path, data).context["form"]
    assert form.hint == (
        "g/L, up to 1 decimal place. Include a minus sign, < or > when shown on the reading."
    )
    assert [form.errors[name] for name in list(form.names)[:2]] == [
        ["Use a point for decimal places and no thousands separator: 1.5 or 1500."],
        ["Give the number after <."],
    ]
    empty = client.post(path, filled(client, path, "", "", "")).context["form"]
    assert empty.non_field_errors() == [NOTHING_ENTERED]
    choice = client.get(route(received, "HW")).context["form"]
    name = next(iter(choice.names))
    assert choice.fields[name].choices[0] == ("", "Not entered")
    code = received.orders.order_by("specimen__sequence").first().specimen.display_code
    spoken = choice.fields[name].widget.attrs["aria-label"]
    assert spoken.startswith("Hw line for ") and spoken.endswith(f", {code}")


def test_the_column_saves_the_input_of_a_calculated_line_with_another_unit(
    cs,
    submission,  # noqa: F811
    panel,  # noqa: F811
    grams,  # noqa: F811
    sup,
    tech,
    client,
):
    """The column claims the unit of the line calculated from it too, which saving also writes."""
    inputs = {line.code: line for line in panel.components.all()}
    add_component(
        actor=sup,
        test_id=panel.pk,
        name="Example product",
        code="PRODUCT",
        order=9,
        kind="numeric",
        decimals=1,
        operation="product",
        first_input=inputs["GLU"],
        second_input=inputs["RATIO"],
        rounding="half_up",
        unit=grams,
    )
    panel.refresh_from_db()
    data = replace(submission, tests=shown(panel))
    accession = commit(actor=cs, submission=data, token=preview(actor=cs, submission=data).token)
    client.force_login(tech)
    # A calculated line takes no typing: the accession offers no column for it, nor opens one.
    body = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
    assert route(accession, "GLU") in body and route(accession, "PRODUCT") not in body
    assert client.get(route(accession, "PRODUCT")).status_code == 404
    for code, typed in (("GLU", "1.50"), ("RATIO", "2")):
        path = route(accession, code)
        assert client.post(path, filled(client, path, typed, "", "")).status_code == 302
    order = accession.orders.order_by("specimen__sequence").first()
    assert order.results.get(component__code="PRODUCT").value_text == "3.0"
