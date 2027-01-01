"""The specimen and rejection-reason pages: who reaches each address, the forms' claims and stale
checks, what a refused save keeps, and malformed input answered without a server error."""

import re

import pytest
from django.db import OperationalError
from django.urls import reverse

from accessions.services import cancel_accession
from accessions.specimen_models import Decision, RejectionReason, Specimen
from accessions.specimens import (
    CANCELLED,
    CONFLICT,
    SPECIMEN_CHANGED,
    correct_specimen,
    update_rejection_reason,
)
from accessions.tests.conftest import READERS
from catalog.services import update_specimen_type

from .conftest import CORRECTORS, RECORDERS


def shown(client, url):
    page = client.get(url).content.decode()
    return re.search(r'name="shown" value="([^"]+)"', page).group(1)


def add_data(subject, specimen_type, token, **extra):
    data = {
        "subject": subject.pk,
        "specimen_type": specimen_type.pk,
        "containers": "1",
        "collected_on": subject.accession.collected_on.isoformat(),
        "coolant_state": "cold",
        "decision": "accepted",
        "shown": token,
    }
    data.update(extra)
    return data


@pytest.fixture
def specimen(add):
    return add()


@pytest.fixture
def urls(accession, specimen, leaked):
    return {
        "add": reverse("accessions:specimen-add", args=[accession.pk]),
        "detail": reverse("accessions:specimen-detail", args=[specimen.pk]),
        "decide": reverse("accessions:specimen-decide", args=[specimen.pk]),
        "correct": reverse("accessions:specimen-correct", args=[specimen.pk]),
        "reasons": reverse("accessions:rejection-reason-list"),
        "reason": reverse("accessions:rejection-reason-detail", args=[leaked.pk]),
        "reason-new": reverse("accessions:rejection-reason-create"),
        "reason-edit": reverse("accessions:rejection-reason-edit", args=[leaked.pk]),
    }


READ = ("detail", "reasons", "reason")
ALLOWED = {
    "add": RECORDERS,
    "decide": RECORDERS,
    "correct": CORRECTORS,
    "reason-new": ("admin", "supervisor"),
    "reason-edit": ("admin", "supervisor"),
}


@pytest.mark.django_db
@pytest.mark.parametrize("role", READERS)
def test_each_staff_role_reaches_what_its_role_allows(client, make_user, urls, role):
    client.force_login(make_user(f"u-{role}", role))
    for name in READ:
        assert client.get(urls[name]).status_code == 200, name
    for name, roles in ALLOWED.items():
        expected = 200 if role in roles else 403
        assert client.get(urls[name]).status_code == expected, name
        if expected == 403:
            assert client.post(urls[name], {}).status_code == 403, name


@pytest.mark.django_db
def test_staff_without_a_role_and_portal_accounts_get_nothing(
    client, make_user, urls, clinic, other
):
    for user in (
        make_user("norole"),
        make_user("portal-own", client=clinic),
        make_user("portal-other", client=other),
    ):
        client.force_login(user)
        for name, url in urls.items():
            assert client.get(url).status_code in (403, 404), (user.username, name)
            assert client.post(url, {}).status_code in (403, 404), (user.username, name)
    client.logout()
    for url in urls.values():
        response = client.get(url)
        assert response.status_code == 302 and "login" in response["Location"]
    assert Specimen.objects.count() == 1


@pytest.mark.django_db
def test_the_accession_page_lists_specimens_and_offers_add_to_recorders(
    client, make_user, accession, specimen, django_assert_max_num_queries
):
    client.force_login(make_user("tech1", "technologist"))
    url = reverse("accessions:detail", args=[accession.pk])
    add_url = reverse("accessions:specimen-add", args=[accession.pk])
    page = client.get(url).content.decode()
    assert specimen.code in page and f'href="{add_url}"' in page
    client.force_login(make_user("path1", "pathologist"))
    page = client.get(url).content.decode()
    assert specimen.code in page and f'href="{add_url}"' not in page


@pytest.mark.django_db
def test_the_panel_reads_a_fixed_number_of_queries(
    client, make_user, accession, add, django_assert_max_num_queries
):
    client.force_login(make_user("reader", "billing"))
    url = reverse("accessions:detail", args=[accession.pk])
    add()
    client.get(url)
    with django_assert_max_num_queries(40) as one:
        client.get(url)
    for _ in range(12):
        add()
    with django_assert_max_num_queries(len(one.captured_queries)):
        client.get(url)


@pytest.mark.django_db
def test_a_cancelled_accession_offers_no_change(client, cs, accession, specimen, urls):
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    client.force_login(cs)
    for name in ("add", "decide", "correct"):
        response = client.get(urls[name], follow=True)
        assert CANCELLED in response.content.decode(), name
    page = client.get(urls["detail"]).content.decode()
    assert f'href="{urls["correct"]}"' not in page and f'href="{urls["decide"]}"' not in page
    page = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
    assert f'href="{urls["add"]}"' not in page


@pytest.mark.django_db
def test_a_reason_reworded_while_the_form_is_open_keeps_the_typing(
    client, cs, sup, subject, serum, leaked, urls
):
    client.force_login(cs)
    token = shown(client, urls["add"])
    update_rejection_reason(
        actor=sup, reason_id=leaked.pk, expected_revision=1, reason="Clearer", label="Leaked"
    )
    data = add_data(
        subject,
        serum,
        token,
        decision="rejected",
        rejection_reason=leaked.pk,
        rejection_note="Typed note kept",
    )
    response = client.post(urls["add"], data)
    page = response.content.decode()
    assert response.status_code == 200
    assert "now reads: Leaked" in page
    assert "Typed note kept" in page
    assert Specimen.objects.count() == 1
    # The page drawn again carries what it shows now: saving again goes ahead.
    data["shown"] = re.search(r'name="shown" value="([^"]+)"', page).group(1)
    assert client.post(urls["add"], data).status_code == 302
    assert Specimen.objects.filter(decision=Decision.REJECTED).count() == 1


@pytest.mark.django_db
def test_a_type_retired_while_the_form_is_open_is_refused_with_the_typing_kept(
    client, cs, sup, subject, serum, urls
):
    client.force_login(cs)
    token = shown(client, urls["add"])
    update_specimen_type(
        actor=sup, specimen_type_id=serum.pk, expected_revision=1, reason="Gone", is_active=False
    )
    response = client.post(urls["add"], add_data(subject, serum, token, containers="7"))
    page = response.content.decode()
    assert response.status_code == 200
    assert "Choose an active specimen type." in page
    assert 'value="7"' in page
    assert Specimen.objects.count() == 1


@pytest.mark.django_db
def test_a_type_renamed_while_the_form_is_open_is_named_as_written(
    client, cs, sup, subject, serum, urls
):
    client.force_login(cs)
    token = shown(client, urls["add"])
    update_specimen_type(
        actor=sup,
        specimen_type_id=serum.pk,
        expected_revision=serum.revision,
        reason="Use the revised name.",
        name="Serum 50% (2 mL)",
    )
    response = client.post(urls["add"], add_data(subject, serum, token))
    assert response.status_code == 200
    assert (
        "This specimen type is now called Serum 50% (2 mL). "
        "Check the choice and save again; nothing was saved."
    ) in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("token", ["", "forged", "e30:1abc:def"])
def test_a_missing_or_forged_claim_saves_nothing(client, cs, subject, serum, urls, token):
    client.force_login(cs)
    response = client.post(urls["add"], add_data(subject, serum, token))
    assert response.status_code == 200
    assert "This page is out of date" in response.content.decode()
    assert Specimen.objects.count() == 1


@pytest.mark.django_db
def test_a_claim_of_another_accession_saves_nothing(client, cs, receive, rex, subject, serum, urls):
    client.force_login(cs)
    other = receive(animals=[rex])
    token = shown(client, reverse("accessions:specimen-add", args=[other.pk]))
    response = client.post(urls["add"], add_data(subject, serum, token))
    assert "This page is out of date" in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "change",
    [
        {"subject": "abc"},
        {"subject": "99999999999999999999"},
        {"specimen_type": "1.5"},
        {"containers": "1e3"},
        {"collected_on": "2026-02-30"},
        {"coolant_state": "frozen"},
        {"container_problems": ["cracked"]},
        {"decision": ["accepted", "rejected"]},
        {"rejection_reason": "x", "decision": "rejected"},
    ],
)
def test_malformed_input_is_a_form_error(client, cs, subject, serum, urls, change):
    client.force_login(cs)
    data = add_data(subject, serum, shown(client, urls["add"]))
    data.update(change)
    response = client.post(urls["add"], data)
    assert response.status_code == 200
    assert Specimen.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/accessions/abc/specimens/new/", "/accessions/specimens/0/"])
def test_unknown_addresses_are_not_found(client, cs, path):
    client.force_login(cs)
    assert client.get(path).status_code == 404


@pytest.mark.django_db
def test_a_stale_correction_says_so_and_keeps_the_typing(client, cs, specimen, urls):
    from accessions.specimens import decide_specimen

    client.force_login(cs)
    page = client.get(urls["correct"]).content.decode()
    token = re.search(r'name="shown" value="([^"]+)"', page).group(1)
    decide_specimen(actor=cs, specimen_id=specimen.pk, expected_revision=1, decision="accepted")
    response = client.post(
        urls["correct"],
        {
            **add_data(specimen.subject, specimen.specimen_type, token, containers="4"),
            "decision": "accepted",
            "expected_revision": "1",
            "reason": "Typed reason kept",
        },
    )
    page = response.content.decode()
    assert SPECIMEN_CHANGED in page and "Typed reason kept" in page
    assert Specimen.objects.get().containers == 1


@pytest.mark.django_db
def test_a_correction_through_the_page_records_the_reason(client, cs, add, urls):
    specimen = add(decision="accepted")
    url = reverse("accessions:specimen-correct", args=[specimen.pk])
    client.force_login(cs)
    token = shown(client, url)
    response = client.post(
        url,
        {
            **add_data(specimen.subject, specimen.specimen_type, token, containers="3"),
            "expected_revision": "1",
            "reason": "Three tubes in the bag",
        },
    )
    assert response.status_code == 302
    page = client.get(reverse("accessions:specimen-detail", args=[specimen.pk])).content.decode()
    assert "Three tubes in the bag" in page and "Specimen corrected" in page


@pytest.mark.django_db
def test_deciding_through_the_page(client, tech, specimen, leaked, urls):
    client.force_login(tech)
    token = shown(client, urls["decide"])
    response = client.post(
        urls["decide"],
        {
            "decision": "rejected",
            "rejection_reason": leaked.pk,
            "rejection_note": "Empty",
            "deviation": "ignored for a rejection",
            "expected_revision": "1",
            "shown": token,
        },
    )
    assert response.status_code == 302
    specimen.refresh_from_db()
    assert specimen.decision == Decision.REJECTED and specimen.deviation == ""
    response = client.get(urls["decide"], follow=True)
    assert "already decided" in response.content.decode()


@pytest.mark.django_db
def test_a_deadlock_is_a_stale_form_not_a_server_error(
    client, cs, subject, serum, urls, monkeypatch
):
    from accessions import specimen_views

    class Deadlock(Exception):
        sqlstate = "40P01"

    def deadlocked(**kwargs):
        error = OperationalError("deadlock detected")
        error.__cause__ = Deadlock()
        raise error

    monkeypatch.setattr(specimen_views, "add_specimen", deadlocked)
    client.force_login(cs)
    data = add_data(subject, serum, shown(client, urls["add"]), containers="5")
    response = client.post(urls["add"], data)
    assert response.status_code == 200
    page = response.content.decode()
    assert CONFLICT.split(".")[0] in page and 'value="5"' in page


@pytest.mark.django_db
def test_rejection_reason_pages(client, sup, leaked, urls):
    client.force_login(sup)
    response = client.post(urls["reason-new"], {"code": "broken", "label": "Container broken"})
    assert response.status_code == 302
    assert RejectionReason.objects.get(code="BROKEN").label == "Container broken"
    response = client.post(
        urls["reason-edit"],
        {"label": leaked.label, "is_active": "", "expected_revision": "1", "reason": "Unused"},
    )
    assert response.status_code == 302
    assert not RejectionReason.objects.get(pk=leaked.pk).is_active
    page = client.get(urls["reasons"]).content.decode()
    assert "Container broken" in page and "Retired" in page
    response = client.post(
        urls["reason-edit"],
        {"label": "x", "is_active": "on", "expected_revision": "1", "reason": "Stale"},
    )
    assert "This rejection reason changed" in response.content.decode()


@pytest.mark.django_db
def test_the_specimen_history_shows_first_and_corrected_values(client, cs, tech, add, leaked):
    specimen = add(actor=tech, decision="accepted", containers=2)
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=1,
        reason="Lid was open",
        decision="rejected",
        rejection_reason=leaked.pk,
        reason_shown=leaked.label,
        rejection_note="Empty",
    )
    client.force_login(cs)
    page = client.get(reverse("accessions:specimen-detail", args=[specimen.pk])).content.decode()
    assert "Lid was open" in page
    assert "Accepted" in page and leaked.label in page
