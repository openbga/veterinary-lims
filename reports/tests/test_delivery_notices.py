"""A report email needs a route eligible both at release and at the attempt."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from accessions.tests.test_order_concurrency import in_thread
from accounts.models import User
from clients.models import ClientSite, PortalAccess
from jobs import outbox
from jobs.models import Notice
from reports.models import ReportDelivery, ReportNoticeRoute, ReportVersion
from reports.portal import portal_versions
from reports.tests.delivery_examples import grant, publish, revoke
from reports.tests.test_notices import contact, toggle
from reports.tests.test_portal import portal_account


@pytest.fixture(autouse=True)
def local_mail(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.PUBLIC_URL = "https://laboratory.example.invalid/"


@pytest.fixture
def accession(receive, rex, site):
    return receive(animals=[rex], submitter_site=site, client_reference="EX-42")


@pytest.fixture
def local(other):
    return ClientSite.objects.create(client=other, name="Central", code="CENTRAL")


@pytest.fixture
def linked(other, local, make_user):
    account = portal_account(make_user, "linked", other, sites=[local])
    person = contact(other, "other-contact@example.invalid", local)
    PortalAccess.objects.filter(user=account).update(contact=person)
    return account, person


def test_one_address_across_routes_and_separate_results_contacts_on_the_submitting_side(
    accession,
    reviewed_order,
    cs,
    releaser,
    clinic,
    other,
    site,
    local,
    linked,
    make_user,
    mailoutbox,
):
    account, named = linked
    grant(cs, accession, other)
    site_route = grant(cs, accession, other, site_id=local.pk)
    named_route = grant(cs, accession, other, site_id=local.pk, contact_id=named.pk)
    grant(cs, accession, other, "fax", destination="555-0136")
    remote = ClientSite.objects.create(client=other, name="Hills")
    remote_reader = portal_account(make_user, "hills", other, sites=[remote])
    PortalAccess.objects.filter(user=remote_reader).update(contact=named)
    whole = portal_account(make_user, "whole", other, whole=True)
    off = portal_account(make_user, "off", other, whole=True)
    toggle(off, False)
    collision = contact(clinic, "  " + account.email.upper() + "  ", site)
    main = contact(clinic, "main@example.invalid")
    branch = contact(clinic, "local@example.invalid", site)
    contact(clinic, "other@example.invalid", ClientSite.objects.create(client=clinic, name="East"))
    contact(other, "office@example.invalid")
    version = publish(releaser, accession)
    assert Notice.objects.count() == 4
    notice = Notice.objects.get(recipient=account)
    routes = ReportNoticeRoute.objects.filter(notice=notice)
    assert set(routes.values_list("account_id", "delivery__recipient_id", "contact_id")) == {
        (account.pk, named_route.pk, None),
        (account.pk, site_route.pk, None),
        (None, None, collision.pk),
    }
    assert ReportNoticeRoute.objects.filter(account=whole).count() == 2
    assert not portal_versions(remote_reader).exists()
    assert list(portal_versions(account)) == [version]
    assert list(portal_versions(off)) == [version]
    toggle(account, False)
    for pk in Notice.objects.values_list("pk", flat=True):
        assert outbox.attempt(pk) == "sent"
    assert {message.to[0].casefold() for message in mailoutbox} == {
        account.email,
        whole.email,
        main.email,
        branch.email,
    }
    assert len(mailoutbox) == 4
    for message in mailoutbox:
        assert ("EX-42" in message.body) is (message.to[0] in {main.email, branch.email})


@pytest.mark.parametrize("survivor", ["whole", "named", "new_link", "re_added"])
def test_only_an_original_account_and_delivery_pair_can_still_send(
    survivor, accession, reviewed_order, cs, releaser, other, make_user, local, mailoutbox
):
    account = portal_account(make_user, "overlap", other, whole=True)
    person = contact(other, "unrelated@example.invalid", local)
    if survivor != "new_link":
        PortalAccess.objects.filter(user=account).update(contact=person)
    broad = grant(cs, accession, other)
    narrow = grant(cs, accession, other, site_id=local.pk, contact_id=person.pk)
    version = publish(releaser, accession)
    notice = Notice.objects.get()
    assert ReportNoticeRoute.objects.filter(notice=notice).count() == (
        1 if survivor == "new_link" else 2
    )
    if survivor != "whole":
        revoke(cs, accession, broad)
    if survivor == "new_link":
        PortalAccess.objects.filter(user=account).update(contact=person)
    elif survivor != "named":
        revoke(cs, accession, narrow)
    if survivor == "re_added":
        grant(cs, accession, other)
    assert portal_versions(account).filter(pk=version.pk).exists() is (survivor != "re_added")
    if survivor in ("new_link", "re_added"):
        assert outbox.attempt(notice.pk) == "not_sent" and not mailoutbox
    else:
        assert outbox.attempt(notice.pk) == "sent"
        assert len(mailoutbox) == 1 and mailoutbox[0].to == [account.email]
        assert "EX-42" not in mailoutbox[0].body


@pytest.mark.parametrize("changed", ["contact", "expired", "site", "preference", "address"])
def test_contact_and_site_grant_are_checked_again_at_delivery(
    changed, accession, reviewed_order, cs, releaser, other, local, linked, mailoutbox
):
    account, person = linked
    grant(cs, accession, other, site_id=local.pk, contact_id=person.pk)
    publish(releaser, accession)
    notice = Notice.objects.get()
    access = PortalAccess.objects.get(user=account)
    if changed == "contact":
        person.is_active = False
        person.save(update_fields=["is_active"])
    elif changed == "expired":
        access.ends_at = timezone.now() - timedelta(days=1)
        access.save(update_fields=["ends_at"])
    elif changed == "site":
        access.sites.set([ClientSite.objects.create(client=other, name="Hilltop")])
    elif changed == "preference":
        toggle(account, False)
    else:
        account.email = "changed@example.invalid"
        account.save(update_fields=["email"])
    assert outbox.attempt(notice.pk) == "not_sent"
    assert not mailoutbox
    assert portal_versions(account).exists() is (changed in {"preference", "address"})


def test_shared_address_keeps_the_minimal_message_when_only_external_access_survives(
    accession, reviewed_order, cs, releaser, other, clinic, local, linked, mailoutbox
):
    account, person = linked
    submitter = contact(clinic, account.email)
    grant(cs, accession, other, site_id=local.pk, contact_id=person.pk)
    publish(releaser, accession)
    notice = Notice.objects.get()
    assert not notice.data and notice.reference == accession.number
    assert ReportNoticeRoute.objects.filter(notice=notice).count() == 2
    submitter.is_active = False
    submitter.save(update_fields=["is_active"])
    assert outbox.attempt(notice.pk) == "sent"
    (message,) = mailoutbox
    assert message.to == [account.email] and not message.attachments
    assert accession.number in message.body and "Sign in" in message.body
    for value in (accession.client_reference, person.name, person.email, "Your reference", "Rex"):
        assert value not in message.body and value not in message.subject


@pytest.mark.django_db(transaction=True)
def test_account_move_while_recording_notices_refuses_release_and_keeps_the_preview(
    client, accession, reviewed_order, cs, releaser, other, clinic, linked, mailoutbox
):
    account, _contact = linked
    grant(cs, accession, other, site_id=account.portal_access.sites.get().pk)
    url = reverse("reports:release", args=[accession.pk])
    client.force_login(releaser)
    shown = client.get(url).context["form"]["shown"].value()
    original = outbox.record_many

    def move_then_record(**kwargs):
        with ThreadPoolExecutor(max_workers=1) as pool:
            moved = in_thread(
                pool, lambda: User.objects.filter(pk=account.pk).update(client=clinic)
            )
            assert moved.result(timeout=10) == 1
        return original(**kwargs)

    with patch("reports.notices.outbox.record_many", side_effect=move_then_record):
        response = client.post(url, {"shown": shown})
    assert response.status_code == 200
    assert "portal account changed" in str(response.context["form"].non_field_errors())
    assert not ReportVersion.objects.exists() and not ReportDelivery.objects.exists()
    assert not Notice.objects.exists() and not ReportNoticeRoute.objects.exists()
    assert not mailoutbox


def test_an_unrelated_database_error_is_never_translated_to_an_account_move(
    accession, reviewed_order, cs, releaser, other, linked, local
):
    grant(cs, accession, other, site_id=local.pk)
    with patch.object(
        ReportNoticeRoute.objects, "bulk_create", side_effect=IntegrityError("other")
    ):
        with pytest.raises(IntegrityError, match="other"):
            publish(releaser, accession)
    assert not Notice.objects.exists() and not ReportDelivery.objects.exists()
