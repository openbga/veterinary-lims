"""Every pricing route checks its reader and keeps the original decision through recovery."""

from datetime import timedelta
from decimal import Decimal as D
from urllib.parse import urlencode

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.services import cancel_accession
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_views import hidden
from accessions.tests.test_verify_order_recovery import sign_back_in, submit_after_inactivity
from accounts import kept
from billing.models import AssignedPrice, Charge, Item, PriceList
from billing.pricing import publication
from core.models import AccessRecord, AuditEvent

from .conftest import price
from .test_charges import _adjust

pytestmark = pytest.mark.django_db


def path(name, *args):
    return reverse("billing:" + name, args=args)


def test_only_the_effective_role_can_read_or_submit_each_route(
    clerk, client, cs, tech, sup, releaser, accession, clinic, make_user, second
):
    source = price(clerk, fees={"Private handling": D("139.47")})
    line = Charge.objects.get()
    pages = [
        path("prices"),
        path("publish"),
        path("price", source.pk),
        path("charges"),
        path("accession", accession.pk),
        path("add", accession.pk),
        path("resolve", accession.pk, line.pk),
    ]
    link = f'href="{path("accession", accession.pk)}"'.encode()
    admin = make_user("administrator", "admin")
    portal = make_user("client", "billing", client=clinic)
    root = make_user("root", is_staff=True, is_superuser=True)
    for actor in (cs, tech, sup, releaser, portal, root):
        client.force_login(actor)
        for url in pages:
            response = client.get(url)
            assert response.status_code == 403
            assert b"Private handling" not in response.content and b"139.47" not in response.content
        for url in (pages[1], pages[5], pages[6]):
            assert client.post(url, {}).status_code == 403
        if actor in (cs, tech, sup, releaser):
            detail = client.get(reverse("accessions:detail", args=[accession.pk]))
            assert detail.status_code == 200
            # The page help describes the panel to staff. Only its authorized
            # audience receives the action link, counts and financial data.
            assert link not in detail.content and b'id="charges-heading"' not in detail.content
            assert "billing_counts" not in detail.context
            for private in (b"Private handling", b"139.47", b"Missing price"):
                assert private not in detail.content
    for actor in (admin, clerk):
        client.force_login(actor)
        for url in pages:
            assert client.get(url).status_code == 200
        assert b"139.47" in client.get(pages[2]).content
        detail = client.get(reverse("accessions:detail", args=[accession.pk]))
        assert link in detail.content and b'id="charges-heading"' in detail.content
        assert detail.context["billing_counts"] == {"total": 1, "ready": 0, "missing": 1}
        assert AccessRecord.objects.filter(
            account=actor, object_type="billing.charge", object_id=str(line.pk)
        ).exists()
    assert Charge.objects.count() == 1 and PriceList.objects.count() == 1


def test_cancelled_accession_refuses_stale_posts_and_preserves_input(
    clerk, cs, accession, client, second
):
    price(clerk)
    client.force_login(clerk)
    line = Charge.objects.get()
    urls = [path("add", accession.pk), path("resolve", accession.pk, line.pk)]
    tokens = [hidden(client.get(url).content.decode(), "shown") for url in urls]
    accession.refresh_from_db()
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Duplicate submission",
    )
    for url, shown in zip(urls, tokens, strict=True):
        assert client.get(url).status_code == 302
        response = client.post(
            url,
            dict(
                kind="manual",
                description="Courier",
                amount="4.25",
                reason="Extra transport",
                shown=shown,
            ),
        )
        assert response.status_code == 200
        assert b"cancelled" in response.content and b"Extra transport" in response.content
        assert b"4.25" in response.content
        if url == urls[0]:
            assert b"Courier" in response.content
    assert not AssignedPrice.objects.exists()
    assert Charge.objects.count() == 1


def test_publication_requires_every_original_field_rechecks_claim_and_scopes_form_budget(
    clerk, client, accession, titre, chem, screen, settings
):
    client.force_login(clerk)
    url = path("publish")
    user_data = {
        "shown": publication(clerk)[2],
        "currency": "USD",
        "effective_on": str(laboratory_today()),
        "accession": "",
        "stat": "0.00",
        "fees": "Courier = 2.25",
        f"test_{titre.pk}": "7.86",
        f"test_{chem.pk}": "",
        f"panel_{screen.pk}": "4.87",
    }
    field = f"test_{chem.pk}"
    incomplete = dict(user_data)
    incomplete.pop(field)
    for invalid in (
        incomplete,
        user_data | {field: ["1.00", "2.00"]},
        user_data | {"fees": "Local = 1.58\nlocal = 0.00"},
        user_data | {"shown": "bad"},
    ):
        response = client.post(url, invalid)
        assert response.status_code == 200 and response.context["form"].errors
        assert b"7.86" in response.content and not PriceList.objects.exists()
    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = 4
    encoded = urlencode(user_data)
    assert (
        client.post(url, encoded, content_type="application/x-www-form-urlencoded").status_code
        == 302
    )
    row = PriceList.objects.get()
    assert row.entry_count == 4 and row.prices.get(kind=Item.STAT).amount == D("0")
    assert (
        client.post(
            path("add", accession.pk), encoded, content_type="application/x-www-form-urlencoded"
        ).status_code
        == 400
    )


def test_charge_page_reads_a_fixed_number_of_queries_as_history_grows(
    clerk, client, accession, tech, specimen, titre
):
    price(clerk, tests={titre.pk: D("0")})
    place(tech, specimen, titre)
    client.force_login(clerk)
    url = path("accession", accession.pk)
    assert client.get(url).status_code == 200
    with CaptureQueriesContext(connection) as initial:
        assert client.get(url).status_code == 200
    for index in range(20):
        _adjust(clerk, accession, description=f"Charge {index}", amount=D("0.03"))
    with CaptureQueriesContext(connection) as expanded:
        response = client.get(url)
    assert len(expanded) <= len(initial) + 1
    assert response.context["total"] == D("0.60") and b"USD 0.60" in response.content


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("action", ["publish", "add", "resolve"])
@pytest.mark.parametrize("changed", [False, True])
def test_recovery_after_session_limit_preserves_original_claim(
    client, clerk, accession, titre, second, action, changed
):
    source = price(clerk)
    line = Charge.objects.get()
    client.force_login(clerk)
    args = {"publish": [], "add": [accession.pk], "resolve": [accession.pk, line.pk]}[action]
    url = path(action, *args)
    page = client.get(url).content.decode()
    fields = {field: hidden(page, field) for field in ("shown", kept.FIELD)}
    fields["reason"] = "Additional collection"
    if action == "publish":
        fields.update(
            {
                "currency": "USD",
                "effective_on": str(laboratory_today()),
                "accession": "",
                "stat": "",
                "fees": "",
                "test_" + str(titre.pk): "3.49",
            }
        )
    else:
        fields["amount"] = "3.49"
        if action == "add":
            fields.update(kind=Item.MANUAL, description="Late delivery")
    login = submit_after_inactivity(client, clerk, url, fields)
    if changed:
        price(clerk)
    restored = sign_back_in(client, clerk, login, url)
    body = restored.content.decode()
    assert "is back in the form" in body and "Additional collection" in body and "3.49" in body
    assert hidden(body, "shown") == fields["shown"]
    fields[kept.FIELD] = hidden(body, kept.FIELD)
    response = client.post(url, fields)
    if changed:
        assert response.status_code == 200 and b"changed" in response.content
        assert not AssignedPrice.objects.exists() and Charge.objects.count() == 1
        assert PriceList.objects.count() == 2
    else:
        assert response.status_code == 302
        if action == "publish":
            assert PriceList.objects.exclude(pk=source.pk).get().prices.get().amount == D("3.49")
        elif action == "add":
            assert Charge.objects.get(kind=Item.MANUAL).amount == D("3.49")
        else:
            assert AssignedPrice.objects.get().amount == D("3.49")


def test_a_later_dated_list_is_named_on_the_form_and_after_publishing(clerk, client, titre):
    today = laboratory_today()
    later = price(clerk, tests={titre.pk: D("2.00")}, effective_on=today + timedelta(days=30))
    client.force_login(clerk)
    form = client.get(path("publish")).content.decode()
    assert "Later list published" in form and str(later.effective_on) in form
    response = client.post(
        path("publish"),
        {
            "shown": publication(clerk)[2],
            "currency": "USD",
            "effective_on": str(today),
            "accession": "",
            "stat": "",
            "fees": "",
            f"test_{titre.pk}": "1.00",
            "reason": "Synthetic interim price",
        },
        follow=True,
    )
    notes = [str(m) for m in response.context["messages"]]
    assert f"{later} takes effect on {later.effective_on:%Y-%m-%d}" in notes[-1]
    assert AuditEvent.objects.filter(
        action="billing.published", reason="Synthetic interim price"
    ).exists()
