from dataclasses import replace
from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession
from accessions.tests.test_premises_kept_typing import end_session_and_keep, kept_token
from animals.models import Animal
from clients.models import ClientSite, PortalAccess
from clients.services import reset_portal_access
from core.models import AccessKind, AccessRecord
from submissions.choices import Choices
from submissions.models import Receipt, Submission

pytestmark = pytest.mark.django_db


def _rows(client, path):
    response = client.get(path)
    assert response.status_code == 200
    return {row.pk for row in response.context["page_obj"]}


def _links(record):
    return (
        reverse("portal_submissions:detail", args=[record.pk]),
        reverse("portal_submissions:pdf", args=[record.pk]),
    )


def _sent_without_site(submit, draft, sender):
    """Only whole-organization access sends a request without a site. The author still reads it
    once the access is narrowed to listed sites again."""
    grant = PortalAccess.objects.get(user=sender)
    grant.whole_organization = True
    grant.save()
    record = submit(replace(draft, site=""))
    grant.whole_organization = False
    grant.save()
    return record


def test_peer_scope_uses_active_site_and_expiry(
    client, make_user, submit, clinic, site, draft, other, sender
):
    record = submit()
    no_site = _sent_without_site(submit, draft, sender)
    detail, pdf = _links(record)
    listing = reverse("portal_submissions:list")
    peer = make_user("peer", client=clinic)
    grant = PortalAccess.objects.create(user=peer, client=clinic)
    client.force_login(peer)
    for url in (detail, pdf):
        assert client.get(url).status_code == 404
    assert not _rows(client, listing)
    grant.sites.add(site)
    assert _rows(client, listing) == {record.pk}
    assert client.get(detail).status_code == 200
    assert client.get(pdf).status_code == 200
    site.is_active = False
    site.save()
    assert client.get(detail).status_code == 404
    assert client.get(pdf).status_code == 404
    grant.whole_organization = True
    grant.save()
    assert _rows(client, listing) == {record.pk, no_site.pk}
    grant.ends_at = timezone.now() - timedelta(hours=1)
    grant.save()
    assert not _rows(client, listing)
    assert client.get(detail).status_code == client.get(pdf).status_code == 404
    stranger = make_user("away", client=other)
    PortalAccess.objects.create(user=stranger, client=other, whole_organization=True)
    client.force_login(stranger)
    assert not _rows(client, listing)
    assert client.get(detail).status_code == client.get(pdf).status_code == 404
    assert AccessRecord.objects.filter(kind=AccessKind.FILE).count() == 1


def test_author_loses_accession_on_expiry_and_request_on_move(
    sender, client, submit, receive, other, clinic, site, cs
):
    record = submit()
    detail, pdf = _links(record)
    receipt = receive(record)
    link = reverse("portal_reports:accession", args=[receipt.accession_id])
    client.force_login(sender)
    assert link in client.get(detail).content.decode()
    portal = PortalAccess.objects.get(user=sender)
    portal.ends_at = timezone.now() - timedelta(days=1)
    portal.save()
    sender.first_name = "Later"
    sender.save()
    clinic.name = "New name"
    clinic.save()
    site.name = "New site"
    site.save()
    page = client.get(detail)
    assert page.status_code == 200
    html = page.content.decode()
    assert "Morgan Example" in html and "Example Clinic" in html and "Main clinic" in html
    assert receipt.accession.number not in html and link not in html
    assert client.get(link).status_code == 404
    assert client.get(pdf).content == record.requisition
    sender.changed_by = cs
    sender.client = other
    sender.save()
    assert not _rows(client, reverse("portal_submissions:list"))
    assert client.get(detail).status_code == client.get(pdf).status_code == 404


def test_requisition_is_a_private_recorded_download(submit, client, sender, cs):
    record = submit()
    for user, route in ((sender, "portal_submissions:pdf"), (cs, "submissions:pdf")):
        client.force_login(user)
        url = reverse(route, args=[record.pk])
        assert client.head(url).status_code == 405
        assert client.post(url).status_code == 405
        answer = client.get(url)
        assert answer["Content-Type"] == "application/pdf"
        assert "no-store" in answer["Cache-Control"]
        assert "attachment" in answer["Content-Disposition"]
        assert answer.content == record.requisition
        event = AccessRecord.objects.get(kind=AccessKind.FILE, account=user)
        assert event.object_type == "submissions.submission" and event.object_id == str(record.pk)


def test_pages_and_mutations_refuse_other_roles(submit, client, make_user, sender, cs):
    record = submit()
    for user in (sender, make_user("tech", "technologist"), make_user("root", is_superuser=True)):
        client.force_login(user)
        for route in ("list", "detail", "pdf", "receive"):
            url = reverse("submissions:" + route, args=[] if route == "list" else [record.pk])
            assert client.get(url).status_code == 403
            if route == "receive":
                assert client.post(url).status_code == 403
    client.force_login(cs)
    for url in (
        *_links(record),
        reverse("portal_submissions:new"),
        reverse("portal_submissions:list"),
    ):
        assert client.get(url).status_code == 403
    assert client.post(reverse("portal_submissions:new")).status_code == 403
    assert not Accession.objects.exists()


def test_waiting_figures_open_matching_lists_and_show_oldest(
    client,
    submit,
    draft,
    sender,
    receive,
    cs,
    make_user,
    clinic,
    site,
):
    first = submit()
    no_site = _sent_without_site(submit, draft, sender)
    second = submit()
    receive(first)
    client.force_login(cs)
    dashboard = client.get("/")
    queue = next(row for row in dashboard.context["figures"] if row["key"] == "submissions.waiting")
    assert queue["count"] == 2 and queue["oldest_at"] == no_site.submitted_at
    assert _rows(client, queue["url"]) == {second.pk, no_site.pk}
    peer = make_user("another", client=clinic)
    PortalAccess.objects.create(client=clinic, user=peer).sites.add(site)
    unassigned = make_user("no-access", client=clinic)
    for user, expected, oldest in (
        (unassigned, set(), None),
        (sender, {second.pk, no_site.pk}, no_site.submitted_at),
        (peer, {second.pk}, second.submitted_at),
    ):
        client.force_login(user)
        page = client.get("/portal/")
        assert page.context["waiting_requests"] == len(expected)
        assert page.context["oldest_request"] == oldest
        assert ("Oldest submission <time" in page.content.decode()) == bool(expected)
        plural = "s" if len(expected) != 1 else ""
        assert (
            f"<strong>{len(expected)}</strong> request{plural} not yet received"
            in page.content.decode()
        )
        assert _rows(client, page.context["waiting_requests_url"]) == expected
        assert "Hazel" not in page.content.decode()
    assert _rows(client, "/portal/requests/?status=received") == {first.pk}
    assert not _rows(client, "/portal/requests/?status=invalid")


def _post(page, draft):
    animal = draft.animals[0]
    item = animal.specimens[0]
    return {
        "claim": page.context["form"]["claim"].value(),
        "reference": draft.reference,
        "collected_on": draft.collected_on.isoformat(),
        "site": draft.site,
        "a1_name": animal.name,
        "a1_species": animal.species,
        "a1_scheme": animal.scheme,
        "a1_identifier": animal.identifier,
        "s1_type": item.specimen_type,
        "s1_containers": "1",
        "s1_requested": list(item.requested),
    }


def test_no_script_rows_private_input_and_receipt(client, draft, sender, cs, clinic, dog):
    Animal.objects.create(client=clinic, number="AN-000908", species=dog, name="Staff eyes only")
    client.force_login(sender)
    new = reverse("portal_submissions:new")
    start = client.get(new)
    data = _post(start, draft)
    extra = client.post(new, {**data, "change": "animal"})
    assert "a2_name" in extra.context["form"].fields
    assert "Staff eyes only" not in extra.content.decode()
    data = _post(extra, draft)
    more = client.post(new, {**data, "a2_name": "Birch", "change": "specimen:a1"})
    assert more.context["form"]["a2_name"].value() == "Birch"
    assert more.context["form"]["a1_name"].value() == "Hazel"
    assert more.context["form"]["s1_requested"].value() == data["s1_requested"]
    assert "s3_type" in more.context["form"].fields
    fewer = client.post(new, {**_post(more, draft), "change": "remove:a2"})
    final = client.post(new, {**_post(fewer, draft), "change": "remove:s3"})
    assert "a2_name" not in final.context["form"].fields
    assert not Submission.objects.exists()
    posted = _post(final, draft)
    assert (
        client.post(new, {**posted, "s1_containers": "0"})
        .context["form"]
        .has_error("s1_containers")
    )
    saved = client.post(new, posted)
    record = Submission.objects.get()
    assert saved.url == _links(record)[0]
    assert client.post(new, posted).url == saved.url
    assert not Accession.objects.exists()
    client.force_login(cs)
    path = reverse("submissions:receive", args=[record.pk])
    start = client.get(path)
    values = {
        **_post(start, draft),
        "route": "courier",
        "purpose": "other",
        "s1_coolant": "none",
        "a1_match": "new",
        "s1_containers": "3",
    }
    refused = client.post(path, values)
    assert refused.context["form"].has_error("reason")
    assert refused.context["form"]["s1_containers"].value() == "3"
    assert not Accession.objects.exists()
    done = client.post(path, {**values, "reason": "Count at intake."})
    receipt = Receipt.objects.get()
    assert done.url == reverse("accessions:detail", args=[receipt.accession_id])
    assert client.post(path, values).url == reverse("submissions:detail", args=[record.pk])
    assert (
        "Count at intake."
        in client.get(reverse("submissions:detail", args=[record.pk])).content.decode()
    )
    assert record.number in client.get(done.url).content.decode()
    client.force_login(sender)
    assert "Count at intake." not in client.get(_links(record)[0]).content.decode()


@pytest.mark.parametrize("loss", ["ended", "reset", "never set"])
def test_access_ended_reset_or_never_set_sends_no_request(
    client, make_user, sender, draft, submit, clinic, cs, loss
):
    record = submit()
    new = reverse("portal_submissions:new")
    client.force_login(sender)
    drawn = _post(client.get(new), draft)
    account = sender
    if loss == "ended":
        grant = PortalAccess.objects.get(user=sender)
        grant.ends_at = timezone.now() - timedelta(hours=1)
        grant.save()
    elif loss == "reset":
        reset_portal_access(
            actor=cs, user_id=sender.pk, expected_client_id=clinic.pk, reason="Access withdrawn."
        )
    else:
        account = make_user("unassigned", client=clinic)
        client.force_login(account)
    with pytest.raises(PermissionDenied, match="not given this account access"):
        submit(actor=account)
    # The page drawn while access was in force is refused too, and nothing is saved.
    assert client.post(new, drawn).status_code == 403
    assert client.get(new).status_code == 403
    listing = reverse("portal_submissions:list")
    for path in (reverse("portal:home"), listing):
        html = client.get(path).content.decode()
        assert "not given this account access to send requests" in html
        assert f'href="{new}"' not in html
    # What the account sent itself stays readable.
    assert _rows(client, listing) == ({record.pk} if account == sender else set())
    assert Submission.objects.get() == record


def test_only_whole_organization_access_sends_without_a_site(
    client, make_user, submit, draft, sender, clinic
):
    with pytest.raises(ValidationError, match="your sites") as refused:
        submit(replace(draft, site=""))
    assert list(refused.value.message_dict) == ["site"]
    new = reverse("portal_submissions:new")
    listing = reverse("portal_submissions:list")
    client.force_login(sender)
    assert f'href="{new}"' in client.get(listing).content.decode()
    start = client.get(new)
    site_field = start.context["form"].fields["site"]
    assert site_field.required and ("", "No site") not in site_field.choices
    reply = client.post(new, {**_post(start, draft), "site": ""})
    assert reply.status_code == 200 and reply.context["form"].has_error("site")
    assert not Submission.objects.exists()
    assert submit().site_id is not None
    writer = make_user("writer", client=clinic)
    PortalAccess.objects.create(user=writer, client=clinic, whole_organization=True)
    assert submit(replace(draft, site=""), actor=writer).site is None
    client.force_login(writer)
    start = client.get(new)
    site_field = start.context["form"].fields["site"]
    assert not site_field.required and ("", "No site") in site_field.choices
    saved = client.post(new, {**_post(start, draft), "site": ""})
    record = Submission.objects.filter(submitted_by=writer).latest("pk")
    assert saved.url == _links(record)[0] and record.site is None
    assert Submission.objects.count() == 3


def test_recovered_form_never_restores_an_unavailable_site(
    sender, client, draft, clinic, site, submit
):
    client.force_login(sender)
    url = reverse("portal_submissions:new")
    start = client.get(url)
    page = client.post(url, {**_post(start, draft), "change": "animal"})
    data = {**_post(page, draft), "a2_name": "Keep this name"}
    end_session_and_keep(client, sender, kept_token(page), data)
    # The access stays in force through another site; the chosen one is no longer covered.
    grant = PortalAccess.objects.get(user=sender)
    grant.sites.add(ClientSite.objects.create(client=clinic, name="Branch clinic"))
    grant.sites.remove(site)
    with pytest.raises(ValidationError, match="choice changed"):
        submit()
    client.force_login(sender)
    recovered = client.get(url)
    form = recovered.context["form"]
    assert form["a2_name"].value() == "Keep this name"
    assert form["s1_requested"].value() == data["s1_requested"]
    assert form["site"].value() in (None, "")
    assert site.name not in recovered.content.decode()
    assert not Submission.objects.exists()


def test_forged_foreign_site_and_stale_page_owner(
    client,
    sender,
    draft,
    clinic,
    other,
    make_user,
    cs,
):
    url = reverse("portal_submissions:new")
    client.force_login(sender)
    data = _post(client.get(url), draft)
    peer = make_user("peer", client=clinic)
    hidden = ClientSite.objects.create(client=clinic, name="Closed location")
    PortalAccess.objects.create(client=clinic, user=peer).sites.add(hidden)
    foreign = next(iter(Choices(peer).sites))
    invalid = client.post(url, {**data, "site": foreign})
    assert invalid.context["form"].has_error("site")
    assert hidden.name not in invalid.content.decode()
    sender.changed_by = cs
    sender.client = other
    sender.save()
    assert client.post(url, data).status_code == 403
    assert not Submission.objects.exists()


@pytest.mark.parametrize("blocked", ["organization", "catalog"])
def test_input_survives_a_blocking_change(client, sender, draft, clinic, dog, blocked):
    client.force_login(sender)
    path = reverse("portal_submissions:new")
    data = _post(client.get(path), draft)
    source = clinic if blocked == "organization" else dog
    source.is_active = False
    source.save()
    reply = client.post(path, data)
    html = reply.content.decode()
    assert reply.status_code == 200 and reply.context["blocked"]
    assert 'value="Hazel"' in html and 'value="RX-121"' in html
    assert "Submit request</button>" not in html
    assert "Cancel</a>" in html
    assert not Submission.objects.exists()


def test_request_breadcrumb_keeps_filters_without_overwriting_a_newer_preference(
    client, submit, sender, cs
):
    record = submit()
    for user, prefix in ((sender, "portal_submissions"), (cs, "submissions")):
        client.force_login(user)
        listing = reverse(f"{prefix}:list")
        detail = reverse(f"{prefix}:detail", args=[record.pk])
        client.get(listing, {"per_page": 50, "sort": "number"})
        waiting = client.get(listing, {"status": "waiting"})
        assert waiting.context["page_obj"].paginator.per_page == 50
        target = f"{detail}?list=status%3Dwaiting"
        assert f'href="{target}"' in waiting.content.decode()
        client.get(listing, {"per_page": 100, "sort": "-number"})
        back = client.get(target).context["list_url"]
        assert back == f"{listing}?status=waiting"
        returned = client.get(back)
        assert returned.context["page_obj"].paginator.per_page == 100
        assert returned.context["sort"] == "-number"


def test_typing_given_back_on_a_translated_page_says_so_in_its_language(sender, client, draft):
    from django.utils import translation

    from core.models import UserPreference

    UserPreference.objects.create(user=sender, key="language", value="ur")
    client.force_login(sender)
    url = reverse("portal_submissions:new")
    start = client.get(url)
    data = {**_post(start, draft), "a1_name": "Synthetic kept name"}
    end_session_and_keep(client, sender, kept_token(start), data)
    client.force_login(sender)
    recovered = client.get(url)
    assert recovered.context["form"]["a1_name"].value() == "Synthetic kept name"
    body = recovered.content.decode()
    notice = body[body.index("data-vr-kept-notice") :]
    notice = notice[: notice.index("data-vr-kept-discard")]
    with translation.override("ur"):
        assert translation.gettext("Put back") in notice
        assert translation.gettext("Check it before you send it.") in notice
    assert "Put back" not in notice and "What you were typing here" not in notice
