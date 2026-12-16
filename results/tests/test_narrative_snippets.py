"""Personal wording belongs only to its author and each change preserves the previous copy."""

from functools import partial

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.urls import reverse

from accessions.tests.test_order_concurrency import race
from core.models import AuditEvent
from results.narrative_models import NarrativeSnippet
from results.narrative_snippets import STALE, personal_snippets, save_snippet
from results.tests.test_narrative import pathology  # noqa: F401

pytestmark = pytest.mark.django_db
TITLE = "Private snippet heading"
BODY = "First reusable phrase.\nSecond line."
REASON = "Private revision reason."


@pytest.fixture
def snippet(pathologist):
    return save_snippet(actor=pathologist, title=TITLE, text=BODY)


def test_list_detail_edit_and_retirement_preserve_history(client, pathologist):
    client.force_login(pathologist)
    listing = reverse("results:snippets")
    assert "No snippets yet" in client.get(listing).content.decode()
    made = client.post(reverse("results:snippet-create"), {"title": TITLE, "text": BODY})
    original = personal_snippets(pathologist).get()
    assert made.url == reverse("results:snippet", args=[original.pk])
    assert TITLE in client.get(listing).content.decode()
    assert TITLE not in client.get(listing, {"q": "No match"}).content.decode()
    edit = reverse("results:snippet-edit", args=[original.pk])
    revised = {"title": TITLE, "text": "New phrase."}
    assert client.post(edit, revised).status_code == 200
    assert client.post(edit, {**revised, "reason": REASON}).status_code == 302
    latest = personal_snippets(pathologist).get()
    assert latest.text == revised["text"] and latest.number == 2
    assert (
        client.post(
            reverse("results:snippet-retire", args=[latest.pk]), {"reason": "No longer used."}
        ).status_code
        == 302
    )
    assert personal_snippets(pathologist).get().retired
    history = client.get(made.url).content.decode()
    assert all(
        marker in history
        for marker in ("Snippet retired", REASON, "New phrase.", "First reusable phrase.")
    )
    assert history.count("First reusable phrase.<br>Second line.") == 2
    assert NarrativeSnippet.objects.count() == 3
    audits = AuditEvent.objects.filter(object_type="results.narrativesnippet")
    assert len(audits) == 3 and {row.actor for row in audits} == {pathologist}
    for row in audits:
        assert all(
            marker not in str([row.before, row.after, row.reason])
            for marker in (TITLE, BODY, REASON)
        )


@pytest.mark.parametrize("role", ["admin", "pathologist", "technologist", "client"])
def test_even_other_pathologists_and_administrators_never_see_or_change_someones_text(
    role,
    snippet,
    make_user,
    clinic,
    client,
    pathology,  # noqa: F811
):
    actor = make_user("different", client=clinic) if role == "client" else make_user("user", role)
    client.force_login(actor)
    allowed = role in ("admin", "pathologist")
    listing = client.get(reverse("results:snippets"))
    assert listing.status_code == (200 if allowed else 403)
    assert TITLE not in listing.content.decode()
    for route in ("snippet", "snippet-edit", "snippet-retire"):
        url = reverse(f"results:{route}", args=[snippet.pk])
        assert client.get(url).status_code == (404 if allowed else 403)
        assert client.post(url, {"reason": REASON}).status_code == (404 if allowed else 403)
    with pytest.raises(PermissionDenied):
        save_snippet(actor=actor, previous_id=snippet.pk, retire=True, reason=REASON)
    assert TITLE not in client.get(reverse("results:enter", args=[pathology.pk])).content.decode()
    assert NarrativeSnippet.objects.count() == 1


def test_insertion_offers_only_current_active_versions(
    client,
    snippet,
    pathologist,
    pathology,  # noqa: F811
):
    client.force_login(pathologist)
    url = reverse("results:enter", args=[pathology.pk])
    assert TITLE in client.get(url).content.decode()
    next_version = save_snippet(
        actor=pathologist, previous_id=snippet.pk, title="Revised", text=BODY, reason=REASON
    )
    page = client.get(url).content.decode()
    assert TITLE not in page and "Revised" in page
    save_snippet(actor=pathologist, previous_id=next_version.pk, retire=True, reason=REASON)
    assert "data-insert-snippet" not in client.get(url).content.decode()
    with pytest.raises(ValidationError, match=STALE):
        save_snippet(actor=pathologist, previous_id=next_version.pk, retire=True, reason=REASON)


def test_snippet_versions_are_immutable_and_numbered_without_a_gap(snippet, make_user):
    other = make_user("other", "pathologist")
    for method in (
        partial(NarrativeSnippet.objects.filter(pk=snippet.pk).update, text="Changed"),
        NarrativeSnippet.objects.filter(pk=snippet.pk).delete,
        partial(
            NarrativeSnippet.objects.create,
            owner=other,
            series=snippet.series,
            number=2,
            title=TITLE,
            text=BODY,
            reason=REASON,
        ),
        partial(
            NarrativeSnippet.objects.create,
            owner=snippet.owner,
            series=snippet.series,
            number=3,
            title=TITLE,
            text=BODY,
            reason=REASON,
        ),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            method()


@pytest.mark.django_db(transaction=True)
def test_edit_and_retirement_cannot_both_replace_the_same_version(snippet, pathologist):
    values = {"actor": pathologist, "previous_id": snippet.pk, "reason": REASON}
    update, refusal = race(
        partial(save_snippet, **values, title="New heading", text=BODY),
        partial(save_snippet, **values, retire=True),
    )
    assert isinstance(refusal, ValidationError) and STALE in refusal.messages
    assert personal_snippets(pathologist).get() == update


@pytest.mark.parametrize("retire", [False, True])
def test_second_tab_keeps_its_unsaved_words_when_the_original_has_changed(
    client, snippet, pathologist, retire
):
    client.force_login(pathologist)
    url = reverse("results:snippet-edit", args=[snippet.pk])
    assert client.get(url).status_code == 200
    latest = save_snippet(
        actor=pathologist,
        previous_id=snippet.pk,
        title=TITLE,
        text="Earlier update.",
        reason=REASON,
        retire=retire,
    )
    entered = {"title": "New title", "text": "My typed words.", "reason": "Fix a word."}
    response = client.post(url, entered)
    detail = reverse("results:snippet", args=[latest.pk])
    copy = response.content.decode()
    assert response.status_code == 200 and STALE in copy and detail in copy
    assert all(value in copy for value in entered.values())
    assert personal_snippets(pathologist).get() == latest
    assert client.get(url).url == detail
