"""The form that adds or changes a referral laboratory in the person's language (core.language): its
title, fields, help, buttons and every refusal a supervisor can meet are translated, while the name,
the code and the reason stay as entered. The forms of a referral share some of its words and stay in
English."""

import re
from unittest.mock import Mock, patch

import pytest
from django.core.exceptions import ValidationError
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
from animals.models import code_format
from core.forms import REASON_HELP, TOO_LONG
from referrals import services
from referrals.forms import LaboratoryForm
from referrals.models import CODE_TAKEN, Laboratory
from referrals.views import ACTIONS

from .conftest import NAME, shown_now
from .test_referrals import edit

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
KEPT = "referral laboratory"  # the catalogues' context for a laboratory's name, code and status
NEW = reverse("referrals:laboratory-create")
DIALOG = {"X-VR-Form": "1", "HX-Request": "true"}
SAME = {("Code", "fr")}  # written the same in French
REASON = "Contract renewed (July)."
NAME_TAKEN = "An active referral laboratory already has that name."
DEADLINES = (
    "A new deadline applies to outstanding referrals. "
    "Earlier referrals keep the name recorded with them."
)
BOTH = (
    ("Name", KEPT),
    ("Calendar days after shipment", None),
    ("Use the name to print on reports for this laboratory.", None),
    ("Leave blank for no deadline. Zero means due on the shipping day.", None),
    ("Referral laboratories", None),
)
ADDING = (
    ("New referral laboratory", None),
    ("Code", KEPT),
    ("Letters, numbers, hyphens or underscores. The code stays fixed.", None),
    ("Create laboratory", None),
)
CHANGING = (
    ("Code", KEPT),
    ("Active", KEPT),
    ("Clear this to retire the laboratory. Earlier referrals keep their deadlines.", None),
    ("Reason for change", None),
    (REASON_HELP, None),
    (DEADLINES, None),
    ("Save changes", None),
)


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def edit_url(laboratory):
    return reverse("referrals:laboratory-edit", args=[laboratory.pk])


def changes(laboratory, **given):
    return {
        "expected_revision": laboratory.revision,
        "name": laboratory.name,
        "is_active": "on",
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


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_adds_a_laboratory(sup, read_in, code):
    page = read_in(code, sup).get(NEW)
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag
    title = own_words(code, "New referral laboratory")
    assert f"<title>{title} · " in page.content.decode()
    assert re.search(rf"<h1[^>]*>\s*{re.escape(title)}\s*</h1>", body)
    wanted = {own_words(code, *each) for each in (*BOTH, *ADDING)}
    assert wanted <= texts(body), wanted - texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_changes_a_laboratory(sup, read_in, code):
    name = "<b>Example</b> North {2} (3)"
    row = services.save_laboratory(actor=sup, code="n-2", name=name, deadline_days=3)
    page = read_in(code, sup).get(edit_url(row))
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag
    safe = "&lt;b&gt;Example&lt;/b&gt; North {2} (3)"
    text = own_words(code, "Edit {laboratory}")
    assert f"<title>{text.replace('{laboratory}', safe)} · " in page.content.decode()
    # Records stay as entered and are set apart, so that they keep their order right to left.
    apart = f'<span class="vr-id-text">{safe}</span>'
    heading = text.replace("{laboratory}", apart)
    assert f'<h1 class="vr-page-title">{heading}</h1>' in body
    assert f'aria-current="page">{heading}</li>' in body
    laboratory = reverse("referrals:laboratory-detail", args=[row.pk])
    assert f'<a href="{laboratory}">{apart}</a>' in body
    assert '<span class="vr-id">N-2</span>' in body and "<b>Example" not in body
    wanted = {own_words(code, *each) for each in (*BOTH, *CHANGING)}
    assert wanted <= texts(body), wanted - texts(body)


def test_no_english_is_left_on_either_form(sup, outside, read_in):
    records = {NAME, outside.code, "*"}
    urls = (NEW, edit_url(outside))
    english = {url: main_part(read_in("en", sup).get(url))[1] for url in urls}
    for code in CHOSEN:
        client = read_in(code, sup)
        for url in urls:
            left = left_in_english(english[url], main_part(client.get(url))[1], records)
            assert left <= {text for text, same in SAME if same == code}, (code, url)


@pytest.mark.parametrize("code", EVERY)
def test_what_a_new_laboratory_is_refused_for(sup, outside, read_in, code):
    client = read_in(code, sup)
    typed = {"code": "n_2", "name": "Example North", "deadline_days": "4"}
    for given, field, message in (
        ({"code": "n.2"}, "code", code_format.message),
        ({"code": outside.code.lower()}, "code", CODE_TAKEN),
        ({"name": NAME.upper()}, None, NAME_TAKEN),
    ):
        page = client.post(NEW, {**typed, **given})
        assert errors_of(page, field, code) == [own_words(code, message)]
        # What was typed is still there.
        for value in {**typed, **given}.values():
            assert f'value="{value}"' in main_part(page)[1]
    for given, field, message, values in (
        ({"name": " "}, "name", "This field is required.", {}),
        ({"deadline_days": "2.5"}, "deadline_days", "Enter a whole number.", {}),
        (
            {"deadline_days": "-1"},
            "deadline_days",
            "Ensure this value is greater than or equal to %(limit_value)s.",
            {"limit_value": 0},
        ),
        (
            {"deadline_days": "32768"},
            "deadline_days",
            "Ensure this value is less than or equal to %(limit_value)s.",
            {"limit_value": 32767},
        ),
    ):
        page = client.post(NEW, {**typed, **given})
        assert errors_of(page, field, code) == [shown(own_words(code, message) % values)]
    assert Laboratory.objects.get() == outside


@pytest.mark.parametrize("code", EVERY)
def test_what_a_change_is_refused_for(sup, outside, read_in, code):
    client, url = read_in(code, sup), edit_url(outside)
    page = client.post(url, changes(outside))
    assert errors_of(page, None, code) == [own_words(code, services.LAB_UNCHANGED)]
    page = client.post(url, changes(outside, name="Example North", reason=" "))
    assert errors_of(page, "reason", code) == [own_words(code, "This field is required.")]
    other = services.save_laboratory(actor=sup, code="N2", name="Example North", deadline_days=1)
    page = client.post(url, changes(outside, name=other.name.lower()))
    assert errors_of(page, None, code) == [own_words(code, NAME_TAKEN)]

    seen = outside.revision
    edit(sup, outside, deadline_days=8)
    for revision in (seen, 0):  # 0 stands for a revision that typing given back came without
        page = client.post(url, changes(outside, expected_revision=revision, name="Example South"))
        assert errors_of(page, None, code) == [own_words(code, services.LAB_CHANGED)]
        assert 'value="Example South"' in main_part(page)[1] and REASON in main_part(page)[1]
    outside.refresh_from_db()
    assert (outside.name, outside.deadline_days) == (NAME, 8)


@pytest.mark.parametrize("code", EVERY)
def test_a_text_that_is_too_long_is_refused(sup, outside, read_in, code):
    """A browser counts a line break as one character and sends two, and a code can grow in
    capitals, so what it lets through can still be too long."""
    client = read_in(code, sup)
    reason = "\r\n".join(["x" * 199] * 10)
    for url, given, field, limit, length in (
        (NEW, {"code": "ß" * 11, "name": "Example North"}, "code", 20, 22),
        (edit_url(outside), changes(outside, name="N", reason=reason), "reason", 2000, 2008),
    ):
        with translation.override(code):
            wanted = shown(str(TOO_LONG % {"limit_value": limit, "show_value": length}))
        assert ("Ensure" in wanted) is (code == "en")
        assert wanted in errors_of(client.post(url, given), field, code)
    outside.refresh_from_db()
    assert Laboratory.objects.get() == outside and outside.name == NAME


@pytest.mark.parametrize("code", EVERY)
def test_a_save_at_the_same_moment_is_refused_in_the_persons_language(sup, outside, read_in, code):
    """Another person's save comes between this one's checks and its write."""
    client = read_in(code, sup)
    given = {"code": outside.code, "name": "Example North"}
    with patch.object(Laboratory, "full_clean"):
        page = client.post(NEW, given)
    assert errors_of(page, None, code) == [own_words(code, services.LAB_TAKEN)]
    with (
        patch.object(services, "save_laboratory", side_effect=OperationalError),
        patch("referrals.views.is_conflict", return_value=True),
    ):
        page = client.post(NEW, given)
    assert errors_of(page, None, code) == [own_words(code, CONFLICT)]


def test_the_dialog_says_the_forms_language(sup, outside, read_in):
    client = read_in("ar", sup)
    for url in (NEW, edit_url(outside)):
        body = client.get(url, headers=DIALOG).content.decode()
        assert "<html" not in body and re.search(r'<section lang="ar"[^>]* data-vr-form-page', body)


def test_a_label_reads_in_the_language_active_when_the_form_is_drawn(sup, outside, read_in):
    """The labels are declared once for the process: one person's language never stays in them."""
    for code in ("ar", "en", "fr"):
        body = main_part(read_in(code, sup).get(edit_url(outside)))[1]
        assert own_words(code, "Reason for change") in texts(body)
    assert LaboratoryForm.base_fields["reason"].label == "Reason for change"


def test_a_referrals_forms_stay_in_english_and_say_so(cs, second, outside, read_in):
    """They share the help under a reason and two refusals with the form of a laboratory."""
    client, url = read_in("fr", cs), reverse("referrals:refer", args=[second.pk])
    given = {"shown": shown_now(second), "laboratory": f"{outside.pk}.{outside.revision}"}
    form, _service, *titles = ACTIONS["refer"]
    for error, message in (
        (ValidationError(services.LAB_CHANGED), services.LAB_CHANGED),
        (OperationalError(), CONFLICT),
    ):
        with (
            patch.dict(ACTIONS, refer=(form, Mock(side_effect=error), *titles)),
            patch("referrals.views.is_conflict", return_value=True),
        ):
            page = client.post(url, given)
        assert 'lang="en"' in main_part(page)[0] and errors_of(page, None, "en") == [message]
    assert client.post(url, given).status_code == 302
    tag, body = main_part(client.get(url))
    assert 'lang="en"' in tag and {"Reason for correction", REASON_HELP} <= texts(body)
