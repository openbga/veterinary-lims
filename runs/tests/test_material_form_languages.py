"""The forms that add and change a control material in the person's language (core.language): their
title, fields, help, buttons and every refusal a supervisor can meet are translated, while names,
codes, values, units and the reason stay as entered. The form that records control values shares two
of the refusals and stays in English."""

import re
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator
from django.db import OperationalError
from django.urls import reverse
from django.utils import translation

from accessions.specimens import CONFLICT
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from catalog.models import Unit
from core.forms import REASON_HELP
from runs import materials
from runs.forms import MaterialForm, MaterialTestForm
from runs.materials import change_material, create_material
from runs.models import ControlMaterial

from .conftest import add_material, line_id, new_run

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
KEPT = "control material"  # the catalogues' context for a material's name, status and ranges
NEW = reverse("runs:material-create")
DIALOG = {"X-VR-Form": "1", "HX-Request": "true"}
SAME = {("Material", "es"), ("Material", "pt")}  # written the same in these languages
REASON = "Insert of the new lot (July)."
RANGES_HELP = (
    "A value from the lowest to the highest, both included, is within range. Leave both blank for "
    "a line without a range: its values are recorded and not judged."
)
NO_LINES = (
    "This test has no active numeric line, so the material takes no values or ranges. It can "
    "still be named on a run."
)
BOTH = (
    ("Runs", None),
    ("Control materials", None),
    ("Test", None),
    ("Material", KEPT),
    ("Name", KEPT),
    ("As staff name it on the bench, such as Chemistry control level 1.", None),
    ("Ranges", KEPT),
    (RANGES_HELP, None),
)
CHANGING = (
    ("Active", KEPT),
    ("Only active materials can be added to a run.", None),
    ("Why", KEPT),
    ("Reason", None),
    (REASON_HELP, None),
    ("Save changes", None),
)
CHOOSING = (
    ("New control material", None),
    ("Runs", None),
    ("Control materials", None),
    ("Test", None),
    ("Choose a test", None),
    ("The material's ranges are for this test's numeric lines.", None),
    ("Continue", None),
)


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def add_url(test):
    return f"{NEW}?test={test.pk}"


def edit_url(material):
    return reverse("runs:material-edit", args=[material.pk])


def changes(material, **given):
    """What the form of `material` (conftest) posts as it is drawn, with a reason and `given`."""
    alb, glu = (line_id(material.test, line) for line in ("ALB", "GLU"))
    return {
        "expected_revision": material.revision,
        "name": material.name,
        "is_active": "on",
        f"low_{alb}": "30",
        f"high_{alb}": "34",
        f"low_{glu}": "4.5",
        "reason": REASON,
        **given,
    }


def errors_of(page, field, code):
    """The messages for `field`, or those above the form for None, which the page shows."""
    form = page.context["form"]
    with translation.override(code):  # the form is read again here, after the answer
        errors = [
            shown(str(error))
            for error in (form.errors[field] if field else form.non_field_errors())
        ]
    body = shown(main_part(page)[1])
    assert page.status_code == 200 and errors and all(error in body for error in errors), errors
    return errors


def markup(page):
    """The page's markup with plain spaces: French has a non-breaking one before some signs."""
    return re.sub(r"\s+", " ", main_part(page)[1])


def says_its_language(page, code):
    tag = main_part(page)[0]
    return (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag


@pytest.mark.parametrize("code", EVERY)
def test_choosing_the_test_of_a_new_material(sup, panel, read_in, code):
    client = read_in(code, sup)
    page = client.get(NEW)
    body = main_part(page)[1]
    assert says_its_language(page, code)
    title = own_words(code, "New control material")
    assert f"<title>{title} · " in page.content.decode()
    assert f'<h1 class="vr-page-title">{title}</h1>' in body
    wanted = {own_words(code, *each) for each in CHOOSING}
    assert wanted <= texts(body), wanted - texts(body)
    # A test that cannot be chosen, and one retired while the form of its material was open.
    refusal = "Select a valid choice. That choice is not one of the available choices."
    assert errors_of(client.get(NEW, {"test": "999999"}), "test", code) == [
        own_words(code, refusal)
    ]
    panel.is_active = False
    panel.save()
    page = client.post(add_url(panel), {"name": "Level 1"})
    assert errors_of(page, "test", code) == [own_words(code, refusal)]
    assert not ControlMaterial.objects.exists()


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_adds_a_material(sup, panel, read_in, code):
    line = panel.components.get(code="ALB")
    line.unit = Unit.objects.get_or_create(symbol="g/L")[0]
    line.save()
    page = read_in(code, sup).get(add_url(panel))
    body = main_part(page)[1]
    assert says_its_language(page, code)
    title = own_words(code, "New control material")
    assert f"<title>{title} · " in page.content.decode()
    assert f'<h1 class="vr-page-title">{title}</h1>' in body
    wanted = {own_words(code, *each) for each in (*BOTH, ("Add material", None))}
    assert wanted <= texts(body), wanted - texts(body)
    # A material that is being added is active, and its history starts with it.
    assert not {own_words(code, *each) for each in CHANGING[:4]} & texts(body)
    # The line and its unit are recorded names, set apart together in each field's label.
    for end, text in (("low", "Lowest {line}"), ("high", "Highest {line}")):
        name = f"id_{end}_{line.pk}"
        label = own_words(code, text).replace("{line}", f"<bdi>{line.name} (g/L)</bdi>")
        assert f'<label class="form-label" for="{name}">{label}</label>' in markup(page)
    apart = f'<bdi>{panel.name}</bdi> (<span class="vr-id">{panel.code}</span>)'
    assert f"<p>{own_words(code, 'Test')} {apart}</p>" in body


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_changes_a_material(sup, panel, read_in, code):
    name = "<b>Level</b> {2} (C)"
    line = panel.components.get(code="ALB")
    line.name = "<i>Albumin</i> {A}"
    line.save()
    row = create_material(actor=sup, test_id=panel.pk, name=name, ranges={line.pk: ("30", "34")})
    page = read_in(code, sup).get(edit_url(row))
    body = main_part(page)[1]
    assert says_its_language(page, code)
    safe = "&lt;b&gt;Level&lt;/b&gt; {2} (C)"
    text = own_words(code, "Change {material}")
    assert f"<title>{text.replace('{material}', safe)} · " in page.content.decode()
    # Records stay as entered and are set apart, so that they keep their order right to left.
    heading = text.replace("{material}", f'<span class="vr-id-text">{safe}</span>')
    assert f'<h1 class="vr-page-title">{heading}</h1>' in body
    assert f'aria-current="page">{heading}</li>' in body
    unit = f" ({line.unit.symbol})" if line.unit else ""
    lowest = own_words(code, "Lowest {line}")
    named = f"<bdi>&lt;i&gt;Albumin&lt;/i&gt; {{A}}{unit}</bdi>"
    assert lowest.replace("{line}", named) in markup(page)
    assert "<b>Level" not in body and "<i>Albumin" not in body
    revision = own_words(code, "Revision %(number)s") % {"number": 1}
    assert f"</span>) · {revision}</p>" in markup(page)
    wanted = {own_words(code, *each) for each in (*BOTH, *CHANGING)}
    assert wanted <= texts(body), wanted - texts(body)


def test_no_english_is_left_on_the_forms(sup, panel, material, read_in):
    lines = materials.numeric_lines(panel.pk).select_related("unit")
    records = {panel.name, panel.code, str(panel), material.name, "*", "(", ")"} | {
        f"{line.name} ({line.unit.symbol})" if line.unit else line.name for line in lines
    }
    urls = (NEW, add_url(panel), edit_url(material))
    english = {url: main_part(read_in("en", sup).get(url))[1] for url in urls}
    for code in CHOSEN:
        client = read_in(code, sup)
        for url in urls:
            left = left_in_english(english[url], main_part(client.get(url))[1], records)
            assert left <= {text for text, same in SAME if same == code}, (code, url)


@pytest.mark.parametrize("code", EVERY)
def test_a_test_without_a_numeric_line(sup, panel, read_in, code):
    panel.components.update(is_active=False)
    body = main_part(read_in(code, sup).get(add_url(panel)))[1]
    assert {own_words(code, "No numeric lines"), own_words(code, NO_LINES)} <= texts(body)
    assert own_words(code, "Ranges", KEPT) not in texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_what_a_new_material_is_refused_for(sup, panel, material, read_in, code):
    client, alb = read_in(code, sup), line_id(panel, "ALB")
    low, high = f"low_{alb}", f"high_{alb}"
    typed = {"name": "Level 2", low: "30", high: "34"}
    for given, field, message, values in (
        ({"name": " "}, "name", "This field is required.", {}),
        ({"name": material.name.upper()}, "name", materials.NAME_TAKEN, {}),
        ({low: "4,2"}, low, materials.NOT_A_NUMBER, {}),
        ({low: "1e3"}, low, materials.NOT_A_NUMBER, {}),
        ({high: "NaN"}, high, materials.NOT_A_NUMBER, {}),
        ({high: "1" * 13}, high, materials.TOO_MANY_DIGITS, {"whole": 12, "places": 6}),
        ({high: "34.1234567"}, high, materials.TOO_MANY_DIGITS, {"whole": 12, "places": 6}),
        ({high: "29.9"}, high, materials.HIGHEST_BELOW, {}),
    ):
        page = client.post(add_url(panel), {**typed, **given})
        words = own_words(code, message)
        assert errors_of(page, field, code) == [shown(words % values if values else words)]
        for value in {**typed, **given}.values():  # what was typed is still there
            assert not value.strip() or f'value="{value}"' in main_part(page)[1]
    # Every line that is refused says so, each at its own field.
    glu = f"high_{line_id(panel, 'GLU')}"
    page = client.post(add_url(panel), {**typed, low: "low", glu: "1" * 13})
    assert errors_of(page, low, code) == [own_words(code, materials.NOT_A_NUMBER)]
    assert len(errors_of(page, glu, code)) == 1
    assert ControlMaterial.objects.get() == material


@pytest.mark.parametrize("code", EVERY)
def test_a_text_that_is_too_long(sup, material, read_in, code):
    alb = f"low_{line_id(material.test, 'ALB')}"
    given = {"name": "x" * 81, "reason": "y" * 2001, alb: "1" * 41}
    page = read_in(code, sup).post(edit_url(material), changes(material, **given))
    for field, limit in (("name", 80), ("reason", 2000), (alb, 40)):
        assert page.context["form"].fields[field].max_length == limit
        [error] = errors_of(page, field, code)
        assert str(limit) in error and str(limit + 1) in error
        assert ("Ensure this value" in error) is (code == "en")


@pytest.mark.parametrize("code", EVERY)
def test_what_a_change_is_refused_for(sup, panel, material, read_in, code):
    client, url = read_in(code, sup), edit_url(material)
    page = client.post(url, changes(material))
    assert errors_of(page, None, code) == [own_words(code, materials.NOTHING_CHANGED)]
    page = client.post(url, changes(material, name="Level 9", reason=" "))
    assert errors_of(page, "reason", code) == [own_words(code, "This field is required.")]
    create_material(actor=sup, test_id=panel.pk, name="Level 2", ranges={})
    page = client.post(url, changes(material, name="LEVEL 2"))
    assert errors_of(page, "name", code) == [own_words(code, materials.NAME_TAKEN)]

    seen = material.revision
    change_material(
        actor=sup,
        material_id=material.pk,
        expected_revision=seen,
        name=material.name,
        is_active=False,
        ranges={},
        reason="The lot ran out.",
    )
    for revision in (seen, 0, ""):
        page = client.post(url, changes(material, expected_revision=revision, name="Level 9"))
        assert errors_of(page, None, code) == [own_words(code, materials.STALE)]
        assert 'value="Level 9"' in main_part(page)[1] and REASON in main_part(page)[1]
    material.refresh_from_db()
    assert (material.name, material.is_active) == ("Chemistry control level 1", False)


@pytest.mark.parametrize("code", EVERY)
def test_a_save_at_the_same_moment_is_refused_in_the_persons_language(
    sup, panel, material, read_in, code
):
    """Another person's change comes between this one's checks and its write."""
    client = read_in(code, sup)
    for error, message in (
        (ValidationError({"test": materials.TEST_RETIRED}), materials.TEST_RETIRED),
        (OperationalError(), CONFLICT),
    ):
        with (
            patch.object(materials, "create_material", side_effect=error),
            patch("runs.views.is_conflict", return_value=True),
        ):
            page = client.post(add_url(panel), {"name": "Level 2"})
        assert errors_of(page, None, code) == [own_words(code, message)]
    with (
        patch.object(materials, "change_material", side_effect=OperationalError),
        patch("runs.views.is_conflict", return_value=True),
    ):
        page = client.post(edit_url(material), changes(material))
    assert errors_of(page, None, code) == [own_words(code, CONFLICT)]


@pytest.mark.parametrize("code", EVERY)
def test_a_refusal_of_djangos_own_keeps_its_number(sup, panel, read_in, code):
    """A plural message has no words until its number is filled in."""
    try:
        MaxLengthValidator(80)("x" * 81)
    except ValidationError as error:
        refusal = ValidationError({"name": error})
    with patch.object(materials, "create_material", side_effect=refusal):
        page = read_in(code, sup).post(add_url(panel), {"name": "Level 2"})
    [text] = errors_of(page, "name", code)
    assert "80" in text and "81" in text


def test_the_dialog_says_the_forms_language(sup, material, read_in):
    """The form that changes a material opens in the dialog; adding one, in two steps, is a page."""
    body = read_in("ar", sup).get(edit_url(material), headers=DIALOG).content.decode()
    assert "<html" not in body and re.search(r'<section lang="ar"[^>]* data-vr-form-page', body)


def test_a_label_reads_in_the_language_active_when_the_form_is_drawn(sup, material, read_in):
    """The labels are declared once for the process: one person's language never stays in them."""
    for code in ("ar", "en", "fr"):
        body = main_part(read_in(code, sup).get(edit_url(material)))[1]
        assert own_words(code, "Name", KEPT) in texts(body)
    assert MaterialForm.base_fields["name"].label == "Name"
    assert MaterialTestForm.base_fields["test"].empty_label == "Choose a test"


def test_control_values_are_refused_in_english(sup, tech, panel, material, read_in):
    """That form is not translated yet: it says so and shows the shared refusals as they are."""
    run = new_run(tech, panel, gather=False)
    control = add_material(tech, run, material)
    run.refresh_from_db()
    url = reverse("runs:record-controls", args=[run.pk])
    field = f"value_{control.pk}_{line_id(panel, 'ALB')}"
    client = read_in("fr", tech)
    for typed, message in (
        ("high", "Enter a number, such as 4.2."),
        ("1" * 13, "Use at most 12 digits before the point and 6 after it."),
    ):
        page = client.post(url, {"expected_revision": run.revision, field: typed})
        assert 'lang="en"' in main_part(page)[0]
        assert errors_of(page, field, "fr") == [message]
