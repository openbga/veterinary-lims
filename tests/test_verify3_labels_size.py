"""The migration baseline, the status shown beside the stock, and recovered revisions."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from html.parser import HTMLParser

import pytest
from django.db import connections
from django.urls import reverse

from accessions.tests.conftest import PASSWORD
from core.models import AuditEvent
from labels import views
from labels.models import LabelSettings
from labels.services import SIZE_REVISION, update_label_size
from labels.tests.conftest import *  # noqa: F403
from labels.tests.test_kept import past_the_limit
from labels.tests.test_migrations import FIRST, SECOND, applied, intact, migrate, tables
from labels.tests.test_views import text

pytestmark = pytest.mark.django_db
DEFAULT = (Decimal("50.8"), Decimal("25.4"), 1)


class HiddenInputs(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.values = {}
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        field = dict(attrs)
        if tag == "input" and field.get("type") == "hidden" and "name" in field:
            self.values[field["name"]] = field["value"]


@pytest.mark.django_db(transaction=True)
def test_empty_labels_migration_round_trip_at_each_boundary():
    try:
        migrate([("labels", None)])
        assert not applied() and not tables()
        baseline_events = list(AuditEvent.objects.values_list("pk", flat=True))
        migrate([("labels", FIRST)])
        assert applied() == [FIRST]
        rows = LabelSettings.objects.values_list("pk", "width_mm", "height_mm", "revision")
        assert list(rows) == [(1, *DEFAULT)]
        assert list(AuditEvent.objects.values_list("pk", flat=True)) == baseline_events
        migrate([("labels", SECOND)])
        assert intact()
        migrate([("labels", FIRST)])
        assert list(rows.all()) == [(1, *DEFAULT)]
        migrate([("labels", None)])
        assert not applied() and not tables()
        migrate()
        assert intact() and list(rows.all()) == [(1, *DEFAULT)]
    finally:
        migrate()


def test_zero_cannot_save_even_before_the_first_stock_change(client, sup):
    client.force_login(sup)
    url = reverse("labels:size")
    page = client.get(url)
    assert HiddenInputs(page).values["expected_revision"] == str(
        LabelSettings.objects.get().revision
    )
    refused = client.post(
        url,
        {"width_mm": "70", "height_mm": "35", "expected_revision": "0", "reason": "Synthetic roll"},
    )
    assert refused.status_code == 200 and refused.context["form"].errors
    row = LabelSettings.objects.get()
    assert (row.width_mm, row.height_mm, row.revision) == DEFAULT
    assert not AuditEvent.objects.filter(action="labels.size_set").exists()


def test_return_to_default_dimensions_still_shows_that_a_size_was_saved(client, sup, accession):
    client.force_login(sup)
    urls = (reverse("labels:size"), reverse("labels:accession", args=[accession.pk]))
    for url in urls:
        assert "(the default" in text(client.get(url))
    for revision, width, height in ((1, "70", "35"), (2, "50.8", "25.4")):
        reply = client.post(
            urls[0],
            {
                "expected_revision": str(revision),
                "width_mm": width,
                "height_mm": height,
                "reason": "Synthetic stock change",
            },
        )
        assert reply.status_code == 302
        for url in urls:
            body = text(client.get(url))
            assert f"{width} × {height} mm" in body
            assert "(the default" not in body
    assert AuditEvent.objects.filter(action="labels.size_set").count() == 2


@pytest.mark.parametrize("another_save", [False, True], ids=["unchanged", "changed"])
def test_recovered_saved_stock_notice_predicts_what_the_submitted_form_does(
    client, sup, make_user, another_save
):
    other = make_user("stock-second-reviewer", "supervisor")
    update_label_size(
        actor=other,
        expected_revision=1,
        width_mm="60",
        height_mm="30",
        reason="First synthetic roll",
    )
    client.force_login(sup)
    url = reverse("labels:size")
    page = client.get(url)
    hidden = HiddenInputs(page).values
    assert hidden["expected_revision"] == str(LabelSettings.objects.get().revision) == "2"
    changes = {"width_mm": "70", "height_mm": "35", "reason": "Different synthetic roll"}
    past_the_limit(sup)
    expired = client.post(url, {**hidden, **changes}, HTTP_REFERER=f"http://testserver{url}")
    assert expired.status_code == 302 and expired.url.startswith(reverse("account_login"))
    if another_save:
        update_label_size(
            actor=other, expected_revision=2, width_mm="80", height_mm="40", reason="Other roll"
        )
    signed_in = client.post(expired.url, {"login": sup.username, "password": PASSWORD})
    assert signed_in.status_code == 302 and signed_in.url == url
    recovered = client.get(signed_in.url)
    assert recovered.context["kept"]["restored"]
    body = text(recovered)
    assert "kept without the version" not in body
    assert ("This record changed after you typed it" in body) == another_save
    if not another_save:
        assert "Check it before you send it." in body
    fields = {key: recovered.context["form"][key].value() for key in changes}
    assert fields == changes
    revision = HiddenInputs(recovered).values["expected_revision"]
    assert revision == hidden["expected_revision"]
    submitted = client.post(url, {**fields, "expected_revision": revision})
    row = LabelSettings.objects.get()
    assert AuditEvent.objects.filter(action="labels.size_set").count() == 2
    if another_save:
        assert (
            submitted.status_code == 200
            and SIZE_REVISION in submitted.context["form"].errors["__all__"]
        )
        assert (row.width_mm, row.height_mm, row.revision) == (80, 40, 3)
    else:
        assert submitted.status_code == 302
        assert (row.width_mm, row.height_mm, row.revision) == (70, 35, 3)


@pytest.mark.django_db(transaction=True)
def test_first_save_during_size_page_render_keeps_default_caption_with_its_stock(
    client, sup, make_user, monkeypatch
):
    """Both committed page states are acceptable. A mix of them was never true."""
    other = make_user("first-stock-keeper", "supervisor")
    client.force_login(sup)
    url = reverse("labels:size")
    read = views.label_settings

    def save_first_stock():
        try:
            update_label_size(
                actor=other, expected_revision=1, width_mm="70", height_mm="35", reason="First roll"
            )
        finally:
            connections.close_all()

    def read_with_intervening_commit():
        row = read()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(save_first_stock).result()
        return row

    with monkeypatch.context() as patch:
        patch.setattr(views, "label_settings", read_with_intervening_commit)
        page = client.get(url)
    assert page.status_code == 200 and LabelSettings.objects.get().revision == 2
    body = text(page)
    stock_caption = body.split("stock the printer holds: ", 1)[1].split(". 2 × 1 inches", 1)[0]
    observed = (HiddenInputs(page).values["expected_revision"], stock_caption)
    assert observed in (
        ("1", "50.8 × 25.4 mm (the default, 2 × 1 inches, until a size is saved)"),
        ("2", "70 × 35 mm"),
    )
