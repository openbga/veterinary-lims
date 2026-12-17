"""An amendment is private until it is released, including discovery through filters and mail."""

from datetime import datetime, timedelta
from urllib.parse import urlencode

import pytest
from django.db import transaction
from django.urls import reverse

from accessions.days import laboratory_zone
from accessions.services import REPORT_DETAILS, correct_accession
from accessions.specimen_list import search_specimens
from accessions.tests.test_views import correct_data, drawn_value
from clients.models import ClientSite, PortalAccess
from jobs.models import Notice
from reports import amendments, notices
from reports.models import Amendment
from reports.portal import home_figures
from reports.tests.conftest import LAB_NAME, release
from reports.tests.test_amendments import REASON, amend, line
from reports.tests.test_portal import portal_account

START = datetime(2024, 7, 10, 9, tzinfo=laboratory_zone())


@pytest.fixture
def accession(receive, rex, site):
    return receive(
        animals=[rex],
        submitter_site=site,
        client_reference="AA-original",
        collected_on=START.date(),
        received_at=START,
    )


@pytest.fixture
def original(reviewed_order, releaser, accession):
    return release(releaser, accession).version


def post_data(page, accession, **override):
    details = correct_data(accession)
    data = {key: details.get(key, "") for key in REPORT_DETAILS}
    for key in ("shown", "premises_claim"):
        data[key] = drawn_value(page, key)
    subject = accession.subjects.get()
    for field in amendments.SUBJECT_FIELDS:
        value = getattr(subject, subject._meta.get_field(field).attname)
        if field == "amended_name":
            value = subject.animal_name
        data[f"animal-{subject.pk}-{field}"] = "" if value is None else str(value)
    return {**data, "reason": REASON, **override}


def test_amendment_form_restricts_both_requests_and_rejects_a_tampered_copy(
    client, accession, original, reviewed_order, sup, releaser, tech, make_user, clinic
):
    detail = reverse("accessions:detail", args=[accession.pk])
    url = reverse("reports:amend", args=[accession.pk])
    portal = portal_account(make_user, "p-denied", clinic, whole=True)
    for actor in (releaser, tech, portal):
        client.force_login(actor)
        assert client.get(url).status_code == 403 and client.post(url).status_code == 403
        if actor != portal:
            assert url not in client.get(detail).content.decode()
    client.force_login(sup)
    assert url in client.get(detail).content.decode()
    page = client.get(url)
    assert page.status_code == 200
    data = post_data(page, accession, results=[line(reviewed_order).pk])
    assert data["shown"] and data["premises_claim"]
    for invalid in (
        {"reason": " "},
        {"shown": "wrong"},
        {"submitter_site": 123},
        {"results": [-1]},
        {"animal-333333-amended_name": "Other"},
    ):
        response = client.post(url, {**data, **invalid})
        assert response.status_code == 200 and response.context["form"].errors
        assert not Amendment.objects.exists()
    response = client.post(url, data)
    assert response.status_code == 302 and response.url == detail
    instruction = Amendment.objects.get()
    assert instruction.base == original and instruction.details == {}
    assert instruction.targets.get().original.result_id == line(reviewed_order).pk
    html = client.get(detail).content.decode()
    # Open amendment gives way to Withdraw amendment, whose address extends this one.
    assert f'href="{url}"' not in html and f'href="{url}withdraw/"' in html
    assert REASON in html
    assert reverse("results:order", args=[reviewed_order.pk]) in html
    assert reverse("accessions:correct", args=[accession.pk]) not in html
    assert client.post(url, data).status_code == 302 and Amendment.objects.count() == 1


def test_omitted_optional_controls_keep_the_premises_reference_and_animal(
    client, accession, original, reviewed_order, sup, cs, clinic
):
    site = ClientSite.objects.create(client=clinic, name="Example Yard", kind="premises")
    accession.refresh_from_db()
    corrected = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Record the premises.",
        collection_premises=site,
        premises_shown=(site.name, site.premises_number, site.location_identifier),
    )
    client.force_login(sup)
    url = reverse("reports:amend", args=[corrected.pk])
    subject = corrected.subjects.get()
    data = post_data(client.get(url), corrected, results=[line(reviewed_order).pk])
    for name in ("collection_premises", "client_reference", f"animal-{subject.pk}-amended_name"):
        del data[name]
    response = client.post(url, data)
    assert response.status_code == 302
    instruction = Amendment.objects.get()
    assert instruction.base == original and instruction.details == {}
    corrected.refresh_from_db()
    assert corrected.collection_premises_id == site.pk
    assert corrected.client_reference == "AA-original"
    assert corrected.subjects.get().animal_name == subject.animal_name


def test_an_earlier_cross_year_correction_keeps_numbering_and_allows_result_changes(
    client, accession, original, reviewed_order, sup, cs
):
    number = accession.number
    accession.refresh_from_db()
    corrected = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Correct the year of receipt.",
        received_at=START.replace(year=START.year + 1),
    )
    assert corrected.number == number and corrected.year == START.year
    client.force_login(sup)
    url = reverse("reports:amend", args=[corrected.pk])
    data = post_data(client.get(url), corrected, results=[line(reviewed_order).pk])
    response = client.post(url, data)
    assert response.status_code == 302
    instruction = Amendment.objects.get()
    assert instruction.base == original and instruction.details == {}
    corrected.refresh_from_db()
    assert corrected.number == number and corrected.received_at.year == START.year + 1


def test_portal_summary_search_sort_and_oldest_receipt_use_only_released_details(
    client,
    second,
    original,
    accession,
    make_user,
    clinic,
    site,
    other,
    sup,
    releaser,
    receive,
    rex2,
):
    reader = portal_account(make_user, "p-amend", clinic, sites=[site])
    denied = portal_account(make_user, "p-other", other, whole=True)
    later = START + timedelta(days=1)
    new = START + timedelta(days=2)
    control = receive(
        animals=[rex2],
        submitter_site=site,
        client_reference="MM-control",
        collected_on=later.date(),
        received_at=later,
    )
    detail = reverse("portal_reports:accession", args=[accession.pk])
    listing = reverse("portal_reports:accessions")
    client.force_login(reader)
    assert home_figures(reader).oldest == START

    def listed(**params):
        result = client.get(listing, params)
        assert result.status_code == 200
        return [item.pk for item in result.context["page_obj"]]

    def check(before, after, first, last, oldest):
        html = client.get(detail).content.decode()
        assert before in html and after not in html and REASON not in html
        assert listed(sort="reference") == listed(sort="received") == [first.pk, last.pk]
        assert listed(sort="-reference") == listed(sort="-received") == [last.pk, first.pk]
        assert listed(q=before) == [accession.pk] and listed(q=after) == []
        assert home_figures(reader).oldest == oldest

    subject = accession.subjects.get()
    amend(
        sup,
        accession,
        details={"client_reference": "ZZ-corrected", "received_at": new},
        animals={subject.pk: {"amended_name": "Tess"}},
    )
    check("AA-original", "ZZ-corrected", accession, control, START)
    check("Rex", "Tess", accession, control, START)
    assert search_specimens(accession.specimens.all(), "Tess").exists()
    assert "2024-07-12" not in client.get(listing).content.decode()
    current = release(releaser, accession).version
    check("ZZ-corrected", "AA-original", control, accession, later)
    check("Tess", "Rex", control, accession, later)
    response = client.get(detail)
    assert "Amended (preliminary)" in response.content.decode()
    assert [(v.pk, v.replaced_by) for v in response.context["versions"]] == [
        (current.pk, ""),
        (original.pk, current.code),
    ]
    for version in (original, current):
        answer = client.get(reverse("portal_reports:pdf", args=[version.pk]))
        assert answer.status_code == 200 and answer.content == bytes(version.pdf)

    client.force_login(denied)
    assert listed(q="Tess") == [] and client.get(detail).status_code == 404
    client.force_login(reader)
    PortalAccess.objects.get(user=reader).sites.clear()
    assert listed(q="Tess") == [] and client.get(detail).status_code == 404


def test_amended_notice_is_minimal_once_and_only_after_release(
    original,
    accession,
    sup,
    releaser,
    make_user,
    clinic,
    site,
    settings,
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.PUBLIC_URL = "https://laboratory.example.invalid/"
    reader = portal_account(make_user, "p-notice", clinic, sites=[site])
    amend(sup, accession, details={"client_reference": "ZZ-corrected"})
    assert not Notice.objects.filter(topic=notices.TOPIC).exists()
    with django_capture_on_commit_callbacks(execute=True):
        with transaction.atomic():
            current = release(releaser, accession).version
            assert not mailoutbox
    row = Notice.objects.get(topic=notices.TOPIC)
    assert row.object_id == current.pk and row.events == [notices.READY] and row.data == {}
    (message,) = mailoutbox
    assert message.subject == "Report amended" and message.to == [reader.email]
    assert not message.attachments and not message.bcc and not message.cc
    destination = reverse("portal_reports:accession", args=[accession.pk])
    assert message.body == (
        f"{LAB_NAME} has amended a report for accession {accession.number}.\n"
        "Your reference: ZZ-corrected\n\nSign in to the client portal to read the report.\n"
        f"https://laboratory.example.invalid{destination}\n"
    )


def test_only_an_authorized_open_form_takes_a_large_result_selection(
    client, settings, accession, original, reviewed_order, sup, tech
):
    url = reverse("reports:amend", args=[accession.pk])
    client.force_login(sup)
    selected = list(reviewed_order.results.values_list("pk", flat=True))
    data = post_data(client.get(url), accession, results=selected)
    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = 10

    def submit(**extra):
        return client.post(
            url,
            urlencode({**data, **extra}, doseq=True),
            content_type="application/x-www-form-urlencoded",
        )

    assert submit(extra=list(range(30))).status_code == 400
    assert not Amendment.objects.exists()
    client.force_login(tech)
    assert submit().status_code == 400
    assert not Amendment.objects.exists()
    client.force_login(sup)
    assert submit().status_code == 302
    assert Amendment.objects.get().target_count == len(selected)
    assert submit().status_code == 400
    assert Amendment.objects.count() == 1
