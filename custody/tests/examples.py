"""Exercise the same signed forms from server tests and the dialog registry journey."""

from datetime import timedelta

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession
from accessions.tests.conftest import PASSWORD
from accounts.models import User
from custody.models import CustodyEvent


def moment(days=1, hour=10):
    return f"{timezone.localdate() - timedelta(days=days):%Y-%m-%d}T{hour:02d}:00"


def url(action, case, *objects):
    return reverse(f"custody:{action}", args=[case.pk, *(obj.pk for obj in objects)])


def shown(client, path):
    page = client.get(path)
    assert page.status_code == 200
    return page.context["form"]["shown"].value()


def transfer(client, path, **changes):
    data = {
        "shown": shown(client, path),
        "handed_by": "Sky Example",
        "handed_to": "Lee Example",
        "occurred_at": moment(),
        "seal": "EX-16",
        "confirm_password": PASSWORD,
    }
    data.update(changes)
    return data


def signed(client, path, **changes):
    response = client.post(path, transfer(client, path, **changes))
    assert response.status_code == 302
    return CustodyEvent.objects.latest("pk")


def handover(client, path, **changes):
    """The fields of a handover correction, as the form drew them, with `changes`."""
    data = {
        "shown": shown(client, path),
        "name": "Lee Example",
        "reason": "Misspelled the recipient",
        "confirm_password": PASSWORD,
    }
    data.update(changes)
    return data


def demo_transfer(password):
    """Two synthetic transfers on the existing demo, without changing seed_demo. Returns the first,
    which can be corrected on its own or with the handover to the second."""
    client = Client()
    client.force_login(User.objects.get(username="demo_admin"))
    accession = Accession.objects.get(client_reference="CAH-8821")
    specimen = accession.specimens.order_by("pk").first()
    mark = url("mark", accession)
    assert client.post(mark, {"shown": shown(client, mark), "confirm": "on"}).status_code == 302
    record = url("record", accession, specimen)
    first = signed(client, record, confirm_password=password)
    signed(
        client,
        record,
        confirm_password=password,
        handed_by=first.handed_to,
        handed_to="Jo Example",
        occurred_at=moment(hour=12),
    )
    return first
