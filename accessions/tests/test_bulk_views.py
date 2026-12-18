"""The two-step receipt, CSV upload, stale input, site scope and roles."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from accessions.bulk_rows import MAX_BYTES
from accessions.models import Accession
from accessions.tests.test_views import drawn_value, receive_data, receive_url
from clients.models import ClientSite

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db


def hidden(response):
    return {name: drawn_value(response, name) for name in ("catalog", "preview", "premises_claim")}


@pytest.fixture
def page(client, cs, dog, clinic, chem, serum):
    client.force_login(cs)
    path = reverse("accessions:bulk-receive", query={"submitter": clinic.pk})
    form = client.get(path)
    assert form.status_code == 200
    data = receive_data(
        cs,
        clinic,
        timezone.now(),
        species=dog.pk,
        specimen_type=serum.pk,
        tests=[chem.pk],
        requested_by="submitter",
        decision="accepted",
        coolant_state="cold",
    )
    return path, data | hidden(form)


def test_test_choices_flag_only_missing_approvals(page, client, make_test, clinpath, serum, chem):
    waiting = make_test("WAIT", "Pending", clinpath, [], [serum], approved=False)
    path, _ = page
    choices = dict(client.get(path).context["form"].fields["tests"].choices)
    assert "Needs an approved method" in choices[waiting.pk]
    assert "Needs an approved method" not in choices[chem.pk]


def test_upload_preview_confirm_and_history(page, client, clinic, rex):
    path, data = page
    assert path in client.get(receive_url(clinic)).content.decode()
    source = "identifier,tube,name\r\n,0004,Éclair\r\nAN-000901,,Rex\r\n"
    upload = SimpleUploadedFile("animals.csv", source.encode("utf-8-sig"))
    trial = client.post(path, data | {"upload": upload})
    assert trial.status_code == 200 and not trial.context["form"].errors
    assert not Accession.objects.exists() and hidden(trial)["preview"]
    assert "Ready for receipt" in trial.content.decode()
    assert "Éclair" in trial.context["form"]["rows"].value()
    assert "Preview again" in trial.content.decode()
    submit = trial.context["action"]
    values = data | hidden(trial) | {"rows": source.replace("\r\n", "\n")}
    saved = client.post(submit, values)
    assert saved.status_code == 302
    accession = Accession.objects.get()
    assert saved.url == reverse("accessions:detail", args=[accession.pk])
    detail = client.get(saved.url).content.decode()
    for item in ("Tube 0004", "Animal rows received", "Original specimen", "Éclair"):
        assert item in detail
    replay = client.post(submit, values)
    assert "already been received" in replay.content.decode()
    assert Accession.objects.count() == 1


def test_recheck_rows_no_partial_save_no_cross_site(page, client, other, dog):
    path, data = page
    invalid = ClientSite.objects.create(client=other, code="SITE", name="Other site", kind="clinic")
    response = client.post(path, data | {"submitter_site": invalid.pk, "rows": "tube\n007"})
    assert "submitter_site" in response.context["form"].errors
    response = client.post(path, data | {"decision": "", "rows": "tube\n007"})
    assert "decision" in response.context["form"].errors
    trial = client.post(path, data | {"rows": "tube\n005\n0-05"})
    assert trial.context["preview"].refused == 2 and not hidden(trial)["preview"]
    assert "0-05" in trial.content.decode() and "line 3" in trial.content.decode()
    assert not Accession.objects.exists()
    trial = client.post(path, data | {"rows": "tube\n005\n006"})
    submit = trial.context["action"]
    changed = data | hidden(trial) | {"rows": "tube\n005\n007"}
    response = client.post(submit, changed)
    assert "changed" in response.content.decode() and not hidden(response)["preview"]
    assert not Accession.objects.exists()
    recheck = client.post(submit, changed | {"recheck": "1"})
    assert hidden(recheck)["preview"] and not Accession.objects.exists()
    dog.revision += 1
    dog.save()
    stale = client.post(submit, changed | hidden(recheck))
    assert "species" in stale.context["form"].errors
    assert not Accession.objects.exists()


@pytest.mark.parametrize(
    "name,payload,rows",
    [
        ("animals.txt", b"tube\n1", ""),
        ("animals.csv", b"\xff", ""),
        ("animals.csv", b"tube\n1", "tube\n2"),
        ("animals.csv", b"x" * (MAX_BYTES + 1), ""),
        ("animals.csv", b"tube\n1\x00", ""),
    ],
)
def test_bad_upload_refused(page, client, name, payload, rows):
    path, data = page
    upload = SimpleUploadedFile(name, payload)
    response = client.post(path, data | {"upload": upload, "rows": rows})
    assert "upload" in response.context["form"].errors and not hidden(response)["preview"]
    assert not Accession.objects.exists()


def test_operators_only(client, page, tech):
    path, data = page
    client.force_login(tech)
    assert client.get(path).status_code == 403
    assert client.post(path, data | {"rows": "tube\n1"}).status_code == 403


def test_client_organization_accounts_cannot_read_or_receive_lists(client, page, make_user, clinic):
    portal = make_user("portal-list", "client_services", client=clinic)
    client.force_login(portal)
    path, data = page
    assert client.get(path).status_code == 403
    assert client.post(path, data | {"rows": "tube\n1"}).status_code == 403
    assert not Accession.objects.exists()
