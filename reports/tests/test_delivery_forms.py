"""A staff draft follows its original recipient and survives a conflict or session limit."""

import pytest
from django.urls import reverse
from django.utils import timezone

from accessions.services import cancel_accession
from accessions.tests.test_premises_kept_typing import kept_token
from accessions.tests.test_views import drawn_value
from accounts.models import KeptDraft
from clients.models import ClientContact, ClientSite
from reports import recipients
from reports.models import RecipientRevocation, ReportDispatch, ReportRecipient
from reports.tests.delivery_examples import grant, publish, revoke
from results.tests.test_review_kept_typing import end_session_and_keep

MAIL = "72 Example Avenue"
REASON = "The clinic requested another copy."


@pytest.fixture
def route(cs, accession, other):
    return grant(cs, accession, other, "mail", destination="44 Example Boulevard")


@pytest.fixture
def delivery(route, accession, reviewed_order, releaser):
    return publish(releaser, accession).deliveries.get()


def recover(client, actor, url, page, data, change, *, invalidated=False):
    end_session_and_keep(client, actor, kept_token(page), data)
    assert "confirmed" not in KeptDraft.objects.get(user=actor).values
    change()
    client.force_login(actor)
    restored = client.get(url)
    assert restored.status_code == 200 and restored.context["kept"]["restored"]
    assert drawn_value(restored, "shown") == ("" if invalidated else data["shown"])
    return restored


def blocked(page, message):
    assert page.status_code == 200
    assert message in page.context["blocked"]
    assert message in page.content.decode()
    assert page.context["form"].is_bound or page.context["kept"]["restored"]


@pytest.mark.parametrize("after_expiry", [False, True])
@pytest.mark.parametrize("operation", ["add", "replace", "revoke"])
def test_cancelled_or_revoked_drafts_keep_the_text_without_allowing_save(
    client, cs, sup, accession, route, other, operation, after_expiry
):
    client.force_login(cs)
    url = reverse(
        f"reports:recipient-{operation}",
        args=[accession.pk] if operation == "add" else [accession.pk, route.pk],
    )
    page = client.get(url)
    data = {"shown": drawn_value(page, "shown")}
    if operation != "revoke":
        data.update(organization=str(other.pk), destination=MAIL, method="mail")
    if operation != "add":
        data["reason"] = REASON

    def change():
        if operation == "add":
            cancel_accession(
                actor=sup,
                accession_id=accession.pk,
                expected_revision=accession.revision,
                reason="Duplicate accession.",
            )
        else:
            revoke(sup, accession, route)

    message = "cancelled" if operation == "add" else "revoked"
    text = MAIL if operation == "add" else REASON
    if after_expiry:
        restored = recover(client, cs, url, page, data, change)
        blocked(restored, message)
        assert text in restored.content.decode()
    else:
        change()
    response = client.post(url, data)
    blocked(response, message)
    assert text in response.content.decode()
    assert list(ReportRecipient.objects.all()) == [route]
    assert RecipientRevocation.objects.count() == (operation != "add")


@pytest.mark.parametrize("change", ["recorded", "revoked"])
def test_manual_delivery_cannot_be_confirmed_again_after_expiry(
    client, cs, sup, delivery, accession, route, change
):
    client.force_login(cs)
    url = reverse("reports:delivery-record", args=[delivery.pk])
    page = client.get(url)
    sent = timezone.localtime().strftime("%Y-%m-%dT%H:%M")
    data = {"shown": drawn_value(page, "shown"), "sent_at": sent, "confirmed": "on"}

    def changed():
        if change == "recorded":
            recipients.record_dispatch(
                actor=sup, delivery_id=delivery.pk, shown=recipients.dispatch_token(sup, delivery)
            )
        else:
            revoke(sup, accession, route)

    restored = recover(client, cs, url, page, data, changed)
    if change == "recorded":
        for response in (restored, client.post(url, data)):
            blocked(response, change)
            assert sent in response.content.decode()
            assert not response.context["form"]["confirmed"].value()
    else:
        # A copy sent before the revocation can still be recorded, so the restored draft stays
        # open and shows the revocation. Recording at the current time is refused.
        assert restored.context["blocked"] == "" and "revoked" in restored.context["revoked"]
        assert sent in restored.content.decode()
        assert not restored.context["form"]["confirmed"].value()
        response = client.post(url, data | {"sent_at": ""})
        assert response.status_code == 200
        assert "revoked" in " ".join(response.context["form"].errors["sent_at"])
    assert not ReportDispatch.objects.filter(sent_by=cs).exists()


def test_expired_selection_keeps_the_original_recipient_claim(client, cs, sup, accession, other):
    client.force_login(cs)
    selected = ClientSite.objects.create(client=other, name="Valley")
    url = reverse("reports:recipient-add", args=[accession.pk])
    page = client.get(url)
    data = {
        "shown": drawn_value(page, "shown"),
        "organization": str(other.pk),
        "site": str(selected.pk),
        "method": "mail",
        "destination": MAIL,
    }
    restored = recover(client, cs, url, page, data, lambda: grant(sup, accession, other))
    blocked(restored, recipients.STALE)
    assert MAIL in restored.content.decode()
    assert str(restored.context["form"]["site"].value()) == str(selected.pk)
    blocked(client.post(url, data), recipients.STALE)
    assert ReportRecipient.objects.get().method == "portal"


def test_expired_draft_no_longer_offering_a_named_contact_cannot_broaden_access(
    client, cs, accession, other, route
):
    client.force_login(cs)
    person = ClientContact.objects.create(client=other, name="Ashley North", phone="555-0132")
    url = reverse("reports:recipient-replace", args=[accession.pk, route.pk])
    page = client.get(url)
    data = {
        "shown": drawn_value(page, "shown"),
        "organization": str(other.pk),
        "contact": str(person.pk),
        "method": "portal",
        "reason": REASON,
    }
    restored = recover(
        client,
        cs,
        url,
        page,
        data,
        lambda: ClientContact.objects.filter(pk=person.pk).update(is_active=False),
        invalidated=True,
    )
    blocked(restored, recipients.STALE)
    assert not drawn_value(restored, "shown")
    blocked(client.post(url, dict(data, shown="", contact="")), recipients.STALE)
    assert list(ReportRecipient.objects.all()) == [route]


def test_confirm_one_delivery_deliberately(client, cs, delivery):
    client.force_login(cs)
    url = reverse("reports:delivery-record", args=[delivery.pk])
    token = drawn_value(client.get(url), "shown")
    for value in ("off", "1", "true", ["on", "on"], ["off", "on"]):
        page = client.post(url, {"shown": token, "confirmed": value})
        assert "confirmed" in page.context["form"].errors
        assert not page.context["form"]["confirmed"].value()
    assert not ReportDispatch.objects.exists()


def test_inactive_selected_party_stays_visible_on_replace_and_after_invalid_submission(
    client, cs, accession, other
):
    local = ClientSite.objects.create(client=other, name="East office")
    contact = ClientContact.objects.create(client=other, name="Lee Green", phone="555-0111")
    selected = grant(cs, accession, other, site_id=local.pk, contact_id=contact.pk)
    ClientSite.objects.filter(pk=local.pk).update(is_active=False)
    ClientContact.objects.filter(pk=contact.pk).update(is_active=False)
    client.force_login(cs)
    url = reverse("reports:recipient-replace", args=[accession.pk, selected.pk])
    page = client.get(url)
    data = {
        "shown": drawn_value(page, "shown"),
        "organization": str(other.pk),
        "site": str(local.pk),
        "contact": str(contact.pk),
        "method": "portal",
        "reason": REASON,
    }
    for response in (page, client.post(url, data)):
        form = response.context["form"]
        for key, row in (("contact", contact), ("site", local)):
            assert f'value="{row.pk}" selected' in str(form[key])
            assert f"{row.name} (#{row.pk})" in str(form[key])
            assert "Unavailable" in str(form[key])
    for key in ("contact", "site"):
        del data[key]
    invalid = client.post(url, data)
    assert "contact" in invalid.context["form"].errors and "site" in invalid.context["form"].errors
    assert list(ReportRecipient.objects.all()) == [selected]
    assert not RecipientRevocation.objects.exists()


def test_replaying_an_add_form_cannot_restore_a_recipient_after_revocation(
    client, cs, sup, accession, other
):
    client.force_login(cs)
    url = reverse("reports:recipient-add", args=[accession.pk])
    data = {
        "shown": drawn_value(client.get(url), "shown"),
        "organization": str(other.pk),
        "method": "portal",
    }
    assert client.post(url, data).status_code == 302
    old = ReportRecipient.objects.get()
    revoke(sup, accession, old)
    blocked(client.post(url, data), recipients.STALE)
    assert not recipients.eligible_recipients().exists()
    fresh = drawn_value(client.get(url), "shown")
    assert fresh != data["shown"]
    assert client.post(url, dict(data, shown=fresh)).status_code == 302
    assert recipients.eligible_recipients().get().pk != old.pk


def test_active_only_lookups_distinguish_namesakes_and_require_the_current_manager(
    client, cs, tech, other, make_user, accession, reviewed_order, releaser
):
    from clients.models import Client
    from reports.tests.test_portal import portal_account

    manager_only = {
        kind: reverse("lookup", args=[f"report-recipient-{kind}"])
        for kind in ("organization", "site", "contact")
    }
    reader = portal_account(make_user, "recipient-reader", other, whole=True)
    for account in (reader, tech, releaser):
        client.force_login(account)
        for url in manager_only.values():
            assert client.get(url).status_code == 403

    same = Client.objects.create(name=other.name, account_number="COPY")
    offices = [ClientSite.objects.create(client=other, name="Example office") for _ in range(2)]
    contacts = [
        ClientContact.objects.create(client=other, name="Example North", phone="555-0150")
        for _ in range(2)
    ]
    ClientContact.objects.create(
        client=other, name="Example North", phone="555-0151", is_active=False
    )
    client.force_login(cs)
    for kind, parties in (
        ("organization", [other, same]),
        ("site", offices),
        ("contact", contacts),
    ):
        rows = client.get(manager_only[kind], {"q": parties[0].name}).json()["results"]
        assert {row["value"] for row in rows} == {str(party.pk) for party in parties}
        assert len({row["text"] for row in rows}) == 2
    for office, contact in zip(offices, contacts, strict=True):
        grant(cs, accession, other, site_id=office.pk, contact_id=contact.pk)
    version = publish(releaser, accession)
    assert len({copy.label for copy in version.deliveries.all()}) == 2
    client.force_login(releaser)
    release = client.get(reverse("reports:release", args=[accession.pk]))
    for person in contacts:
        assert f"{person.name} (#{person.pk})" in release.content.decode()
