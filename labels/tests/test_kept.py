"""Typing given back after a session limit (accounts.kept) and what a form shows against what it
claims, on the label pages: the label size form keeps what was typed with the revision it was typed
against (kept_revision); the print form keeps the copies only, never the ticks (their claim is a
signed token the kept copy cannot hold), so the page given back ticks none and says why, and its
own post, claim included, is refused as changed after sign-in when the labels changed meanwhile.
The print page's claim is computed from the very objects it draws."""

import re
import threading
from datetime import timedelta

import pytest
from django.db import connections
from django.db.models.functions import Now
from django.test import Client as BrowserClient
from django.urls import reverse

from accounts.models import AccountSession
from animals.services import update_animal
from core.models import AuditEvent
from labels import views
from labels.models import LabelPrint, LabelSettings
from labels.services import SIZE_REVISION, TEXT_CHANGED, update_label_size
from labels.tests.conftest import *  # noqa: F403

pytestmark = pytest.mark.django_db
KEPT_FIELD = re.compile(rb'name="_vr_kept" value="([^"]+)"')


def browser_for(user):
    browser = BrowserClient()
    browser.force_login(user)
    return browser


def past_the_limit(user):
    """Move the account's open session past the staff inactivity limit (the starting 30 minutes),
    so its next request ends it as inactive."""
    changed = AccountSession.objects.filter(user=user, ended_at__isnull=True).update(
        last_active_at=Now() - timedelta(hours=2)
    )
    assert changed == 1


def to_sign_in(response):
    return response.status_code == 302 and response["Location"].startswith(reverse("account_login"))


def test_size_typing_kept_at_a_session_limit_is_refused_against_a_size_changed_since(
    make_user, sup
):
    other = make_user("sup-two", "supervisor")
    update_label_size(
        actor=sup, expected_revision=1, width_mm="57.2", height_mm="31.8", reason="First stock"
    )
    url = reverse("labels:size")
    browser = browser_for(sup)
    page = browser.get(url)
    token = KEPT_FIELD.search(page.content)
    assert token, "the size form keeps typing"
    typed = {
        "width_mm": "60",
        "height_mm": "30",
        "reason": "Wider stock arrived",
        "expected_revision": "2",  # the first save made 2 (labels.0001 made 1)
        "_vr_kept": token[1].decode(),
    }
    past_the_limit(sup)
    assert to_sign_in(browser.post(url, typed))  # the session ended: kept, nothing saved
    assert LabelSettings.objects.get().revision == 2
    update_label_size(
        actor=other, expected_revision=2, width_mm="70", height_mm="35", reason="Other stock"
    )
    browser.force_login(sup)
    given_back = browser.get(url)
    form = given_back.context["form"]
    assert form["width_mm"].value() == "60"
    assert form["height_mm"].value() == "30"
    assert form["reason"].value() == "Wider stock arrived"
    assert str(form["expected_revision"].value()) == "2"  # as typed against, not 3
    again = {name: str(form[name].value()) for name in typed if name != "_vr_kept"}
    refused = browser.post(url, again)
    assert refused.status_code == 200
    assert SIZE_REVISION in refused.context["form"].non_field_errors()
    assert refused.context["form"]["width_mm"].value() == "60"
    assert refused.context["form"]["reason"].value() == "Wider stock arrived"
    saved = LabelSettings.objects.get()
    assert (saved.width_mm, saved.revision) == (70, 3)
    assert AuditEvent.objects.filter(action="labels.size_set").count() == 2


def test_the_print_form_keeps_the_copies_never_the_ticks_and_its_own_post_is_refused_after_sign_in(
    add, accession, cs, rex, sup
):
    first, second = add(), add()
    url = reverse("labels:accession", args=[accession.pk])
    browser = browser_for(cs)
    page = browser.get(url)
    token = KEPT_FIELD.search(page.content)
    assert token, "the print form keeps typing (its copies)"
    posted = {
        "shown": page.context["form"]["shown"].value(),
        "specimens": [str(second.pk)],
        "copies": "3",
        "_vr_kept": token[1].decode(),
    }
    past_the_limit(cs)
    assert to_sign_in(browser.post(url, posted))
    update_animal(
        actor=sup,
        animal_id=rex.pk,
        expected_revision=rex.revision,
        reason="Corrected the synthetic record",
        name="Rexford",
    )
    browser.force_login(cs)
    given_back = browser.get(url)
    assert given_back.context["kept"]["restored"]  # the copies given back
    assert given_back.context["form"]["copies"].value() == "3"
    assert not any(row["checked"] for row in given_back.context["rows"])  # no tick given back
    assert b"tick the specimens again" in given_back.content
    assert given_back.context["rows"][1]["label"].animal.startswith("Rexford · ")
    again = browser.get(url)  # the copy is given back once
    assert not again.context["kept"].get("restored")
    assert [row["checked"] for row in again.context["rows"]] == [False, False]  # never by default
    refused = browser.post(url, posted)  # the page as it was, sent again after sign-in
    assert refused["Content-Type"].startswith("text/html")
    assert TEXT_CHANGED.format(codes=second.code).encode() in refused.content
    rows = {row["specimen"].pk: row for row in refused.context["rows"]}
    assert rows[second.pk]["checked"] and not rows[first.pk]["checked"]
    assert refused.context["form"]["copies"].value() == "3"
    assert not LabelPrint.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_a_rename_committed_while_the_print_page_renders_never_pairs_old_text_with_a_new_claim(
    add, accession, cs, rex, sup, monkeypatch
):
    specimen = add()
    real_claim = views.print_claim

    def rename():
        try:
            update_animal(
                actor=sup,
                animal_id=rex.pk,
                expected_revision=rex.revision,
                reason="Corrected the synthetic record",
                name="Rexford",
            )
        finally:
            connections.close_all()

    def claim_after_a_rename(*args, **kwargs):
        writer = threading.Thread(target=rename)
        writer.start()
        writer.join(30)
        return real_claim(*args, **kwargs)

    monkeypatch.setattr(views, "print_claim", claim_after_a_rename)
    browser = browser_for(cs)
    url = reverse("labels:accession", args=[accession.pk])
    page = browser.get(url)
    monkeypatch.setattr(views, "print_claim", real_claim)
    shown = page.context["rows"][0]["label"].animal
    assert shown.startswith("Rex · ")  # the page's one reading, from before the rename
    refused = browser.post(
        url,
        {"shown": page.context["form"]["shown"].value(), "specimens": [specimen.pk], "copies": 1},
    )
    assert refused["Content-Type"].startswith("text/html")
    assert b"What a label says changed since this page was drawn" in refused.content
    assert not LabelPrint.objects.exists()
