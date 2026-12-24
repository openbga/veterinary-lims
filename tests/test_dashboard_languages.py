"""The staff dashboard in the person's language (core.language, core.dashboards): every role's page
is translated, with its figures, panels and Queue definitions, while the names of sections and
organizations stay as recorded and the role names and announcements say they are in English."""

import html
import re

import pytest
from django.conf import settings
from django.core.management import call_command
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation

from accounts.models import User
from core import dashboards
from core.language import LANGUAGE_KEY, SESSION_KEY
from core.models import UserPreference
from core.templatetags.ui import COUNTED_NOUNS, counted_noun

CHOSEN = [code for code, _name in settings.LANGUAGES if code != "en"]
# Written the same in these languages: the laboratory's own mark.
SAME = {"STAT": set(CHOSEN)}


def shown(text):
    """A page's words as a reader gets them: without markup, one space between them."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))


def main_part(page):
    body = page.content.decode()
    tag = re.search(r'<main [^>]*id="main"[^>]*>', body)
    return tag.group(0), body[tag.start() : body.index("</main>")]


def read_in(code, user):
    UserPreference.objects.filter(user=user, key=LANGUAGE_KEY).delete()
    if code != "en":
        UserPreference.objects.create(user=user, key=LANGUAGE_KEY, value=code)


def declared_words(figure):
    """Every word a declaration shows, as it was marked."""
    words = [figure.label, figure.definition]
    words += [getattr(figure, name, "") for name in ("status", "oldest_label")]
    words += [part.label for part in getattr(figure, "parts", ())]
    return [word for word in words if word]


@pytest.mark.parametrize("code", CHOSEN)
def test_every_declared_figure_is_worded_in_every_language(code):
    """A figure added without marking its words would stay in English on a translated page."""
    marked = [word for figure in dashboards.figures() for word in declared_words(figure)]
    marked += [word for group in dashboards.GROUPS for word in (group.title, group.empty)]
    marked += list(dashboards.STATUS.values())
    assert len(marked) > 100
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        assert own != english or code in SAME.get(english, ()), f"{code}: {english!r}"


def test_every_unit_has_its_plural_and_an_unknown_one_says_it_is_english():
    units = {getattr(figure, "unit", "") for figure in dashboards.figures()} - {""}
    assert units <= set(COUNTED_NOUNS), "add the unit to COUNTED_NOUNS (core/templatetags/ui.py)"
    assert [counted_noun("match", number) for number in (0, 1, 2)] == [
        "matches",
        "match",
        "matches",
    ]
    assert counted_noun("widget", 2) == "widgets" and counted_noun("widget", 1) == "widget"
    with translation.override("ar"):
        nouns = [counted_noun("specimen", number) for number in (1, 2, 3, 11, 100)]
        assert nouns == ["عينة", "عينتان", "عينات", "عينة", "عينة"]
        assert counted_noun("widget", 2) == '<span lang="en">widgets</span>'


@pytest.mark.parametrize("code", ["hi", "bn", "ur"])
def test_how_long_a_record_waited_is_worded_where_django_has_no_words(code):
    from datetime import timedelta

    from django.utils.timesince import timesince

    now = timezone.now()
    with translation.override(code):
        waited = timesince(now - timedelta(days=3, hours=4), now)
    assert "3" in waited and "4" in waited and not re.search(r"[A-Za-z]", waited)


@pytest.mark.django_db
def test_the_narrowed_deviations_figure_is_translated_whole():
    figure = next(
        item for item in dashboards.figures() if item.key == "accessions.deviation_unconsulted"
    )
    with translation.override("en"):
        assert "and have no final report" in str(figure.definition)
    with translation.override("es"):
        definition = str(figure.definition)
    assert "sin informe final" in definition and "Specimens" not in definition


@pytest.fixture
def seeded(db, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    call_command("seed_demo", verbosity=0)


# Codes, numbers, times and amounts, the same in every language, and months Spanish shortens alike.
AS_RECORDED = re.compile(
    r"^(?:[A-Z]{2,}[A-Z0-9-]*|[\d.,:%/ -]+(?: [A-Z]{3,4})?|·|—"
    r"|[A-Z]{3} -?[\d.,]+|[A-Z][a-z]{2} \d{1,2}(?:, \d{4})?)$"
)


@pytest.mark.django_db
def test_each_roles_dashboard_is_in_the_persons_language_with_records_as_entered(
    client, staff, seeded
):
    """Every text of the English page either changes or is a record, on every role's dashboard.
    Nothing it counts changes with the language."""
    from catalog.models import Section
    from clients.models import Client
    from core.models import Announcement

    reader = staff("dash-words", "admin")  # an administrator may open every role's dashboard
    client.force_login(reader)
    roles = {dashboard.title for dashboard in dashboards.DASHBOARDS}
    records = {
        *roles,
        *Section.objects.values_list("name", flat=True),
        *Section.objects.values_list("code", flat=True),
        *Client.objects.values_list("name", flat=True),
        *Client.objects.values_list("account_number", flat=True),
        *Announcement.objects.values_list("title", flat=True),
        "OpenBGA Veterinary LIMS",  # the foot of the page: the product and its licence
        "AGPL-3.0-only",
    }
    sections = re.compile(  # a section's part: its name, its code and STAT
        "|".join(
            re.escape(f"{name} ({code})") + r", STAT: \d+"
            for name, code in Section.objects.values_list("name", "code")
        )
        + "|"
        + "|".join(
            re.escape(f"({code})") for code in Section.objects.values_list("code", flat=True)
        )
    )
    places = {part for row in Client.objects.values_list("city", "state") for part in row if part}

    def texts(body):
        body = re.sub(r"<svg.*?</svg>|<script.*?</script>", "", body, flags=re.S)
        body = re.sub(r'<section class="vr-announcements.*?</section>', "", body, flags=re.S)
        found = [html.unescape(text).strip() for text in re.findall(r">([^<]+)<", body)]
        found += [
            html.unescape(text) for text in re.findall(r'(?:aria-label|title)="([^"]+)"', body)
        ]
        return {re.sub(r"\s+", " ", text) for text in found if text.strip()}

    for dashboard in dashboards.DASHBOARDS:
        address = {"view": dashboard.key}
        read_in("en", reader)
        english = client.get(reverse("dashboard"), address)
        tag, body = main_part(english)
        assert "lang=" not in tag and 'lang="' not in body
        read_in("es", reader)
        spanish = client.get(reverse("dashboard"), address)
        tag, own = main_part(spanish)
        assert 'lang="es"' in tag
        assert re.search(r"<title>Panel · ", spanish.content.decode())
        kept = {
            text
            for text in texts(body) & texts(own)
            if text not in records
            and not AS_RECORDED.match(text)
            and not sections.fullmatch(text)
            and not any(place in text for place in places)
        }
        assert not kept, f"{dashboard.key}: still in English {sorted(kept)}"
        # Each other dashboard is named by its role, in English like the account menu, and says so.
        tabs = re.search(r'<nav class="vr-section-tabs".*?</nav>', own, re.S).group(0)
        assert len(re.findall(r'<a [^>]*lang="en">', tabs)) == len(dashboards.DASHBOARDS)
        assert [(row["key"], row["count"]) for row in spanish.context["figures"]] == [
            (row["key"], row["count"]) for row in english.context["figures"]
        ]


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["ar", "ur"])
def test_right_to_left_keeps_dates_readable_and_panels_named(client, seeded, code):
    reader = User.objects.get(username="demo_client_services")
    read_in(code, reader)
    client.force_login(reader)
    _tag, body = main_part(client.get(reverse("dashboard")))
    # The day beside a weekday's name is set apart, and a date with its time reads left to right.
    assert re.search(r"<time datetime=\"[\d-]+\">[^<\d]+ <bdi>\d{4}-\d\d-\d\d</bdi></time>", body)
    moments = re.findall(r"<time ([^>]*)>\d{4}-\d\d-\d\d \d\d:\d\d[^<]*</time>", body)
    assert moments and all('dir="ltr"' in moment for moment in moments)
    # So does the exact time a tooltip gives, which can hold no markup.
    exact = re.findall(r'<time datetime="[^"]*" title="([^"]*)">', body)
    assert exact and all(
        re.fullmatch("\u2066[\\d-]+ [\\d:]+ [A-Z]+\u2069", html.unescape(title)) for title in exact
    )
    # Each panel's heading keeps an id of its own, whatever its title's script.
    ids = re.findall(r'<h2 class="card-title" id="([^"]*)"', body)
    assert "turnaround-by-section-heading" in ids and len(ids) == len(set(ids)) and all(ids)
    for heading in ids:
        assert f'aria-labelledby="{heading}"' in body


@pytest.mark.parametrize("code", CHOSEN)
def test_a_figure_that_could_not_be_counted_says_so_in_the_persons_language(code):
    failed = {"key": "synthetic", "label": "Synthetic", "failed": True, "url": "/", "count": None}
    with translation.override(code):
        drawn = shown(render_to_string("core/_figure_row.html", {"figure": failed}))
        assert translation.gettext("Could not be counted") in drawn
    assert "Could not" not in drawn


@pytest.mark.django_db
def test_a_section_row_words_its_age_and_a_retired_section():
    from accessions.dashboard.sections import _days, _folded

    assert _days(0) == "oldest received today"
    assert _days(1) == "oldest 1 day since receipt" and _days(4) == "oldest 4 days since receipt"
    assert _days(None) == "" and _folded(0) is None
    assert _folded(1)["label"] == "1 section with no open orders"
    assert _folded(2)["label"] == "2 sections with no open orders"
    with translation.override("ar"):
        assert _folded(2)["label"] == "قسمان بلا أوامر مفتوحة"
        assert "3" in _days(3) and "أيام" in _days(3) and "يومًا" in _days(12)


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_a_refusal_shown_on_the_dashboard_is_in_the_persons_language(
    client, staff, monkeypatch, code
):
    """Account settings refused by accounts.middleware answer on the dashboard."""
    from accounts import middleware

    reader = staff("dash-refused", "client_services")

    def answer(route):
        page = client.get(reverse(route), follow=True)
        assert page.redirect_chain == [(reverse("dashboard"), 302)]
        return shown(main_part(page)[1])

    def in_own_words(message):
        with translation.override(code):
            own = translation.gettext(message)
        assert own != message
        return own

    # A shared demonstration account keeps its language in the browser's session.
    User.objects.filter(pk=reader.pk).update(credentials_locked=True)
    client.force_login(reader)
    session = client.session
    session[SESSION_KEY] = code
    session.save()
    assert in_own_words(middleware.REFUSAL) in answer("account_email")

    reader.set_unusable_password()
    reader.credentials_locked = False
    reader.save()
    client.logout()
    client.force_login(reader)
    read_in(code, reader)
    monkeypatch.setattr(middleware, "started_by_single_sign_on", lambda request: True)
    assert in_own_words(middleware.NO_LOCAL_PROOF) in answer("account_set_password")
