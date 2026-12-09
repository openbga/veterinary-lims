"""Submit the rendered label forms after sign-in or a concurrent save."""

import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from html.parser import HTMLParser

import pytest
from django.db import connections
from django.urls import reverse

from accessions.tests.conftest import PASSWORD
from animals.services import update_animal
from core.models import AuditEvent
from labels import views
from labels.models import LabelPrint, LabelSettings
from labels.services import SIZE_REVISION, update_label_size
from labels.tests.conftest import *  # noqa: F403
from labels.tests.test_kept import KEPT_FIELD, past_the_limit


class PrintControls(HTMLParser):
    """Read successful input controls from the print form as served to the browser."""

    def __init__(self, response):
        super().__init__()
        self.active = False
        self.values = {"specimens": []}
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        field = dict(attrs)
        if tag == "form":
            self.active = field.get("id") == "label-print-form"
        if not self.active or tag != "input" or "disabled" in field or "name" not in field:
            return
        if field.get("type") == "checkbox":
            if "checked" in field:
                self.values[field["name"]].append(field["value"])
        else:
            self.values[field["name"]] = field.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.active = False


@pytest.mark.django_db
def test_returned_print_form_preserves_old_selection_and_claim_or_requires_reselection(
    client, cs, sup, accession, add, rex
):
    first, second = add(), add()
    url = reverse("labels:accession", args=[accession.pk])
    client.force_login(cs)
    typed = PrintControls(client.get(url)).values
    # Ruled (recovered print): nothing is ticked by default, the first specimen neither
    assert typed["specimens"] == [] and str(first.pk) not in typed["specimens"]
    typed.update(specimens=[str(second.pk)], copies="3")
    past_the_limit(cs)
    stopped = client.post(url, typed, HTTP_REFERER=f"http://testserver{url}")
    assert stopped.status_code == 302 and stopped.url.startswith(reverse("account_login"))
    assert not LabelPrint.objects.exists()
    update_animal(
        actor=sup,
        animal_id=rex.pk,
        expected_revision=rex.revision,
        name="Clover",
        reason="Synthetic correction during sign-in",
    )
    login = client.post(stopped.url, {"login": cs.username, "password": PASSWORD})
    assert login.status_code == 302 and login.url == url
    returned = client.get(login.url)
    drawn = PrintControls(returned).values
    submitted = client.post(url, drawn)
    issued = list(
        AuditEvent.objects.filter(action="labels.printed").values_list("after", flat=True)
    )
    assert submitted["Content-Type"].startswith("text/html") and not issued, (
        f"Typed only {second.code}, three copies. Returned form selected {drawn['specimens']} "
        f"with {drawn['copies']} copies. Submitting it returned {submitted['Content-Type']}; "
        f"print audit: {issued}"
    )
    assert drawn["copies"] == typed["copies"]
    if drawn["specimens"]:
        assert drawn["specimens"] == typed["specimens"]
        assert b"changed" in submitted.content.lower()
    else:
        assert re.search(
            r"(?:choose|select|tick|review).{0,80}again|"
            r"(?:could not|couldn.t|unable to).{0,60}(?:keep|restore|put back)",
            returned.content.decode(),
            re.IGNORECASE,
        )
    assert not LabelPrint.objects.exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("saved_before", [False, True], ids=["first-save", "existing-size"])
def test_size_page_carries_revision_of_the_dimensions_it_displays(
    client, make_user, sup, monkeypatch, saved_before
):
    other = make_user("stock-keeper", "supervisor")
    if saved_before:
        update_label_size(
            actor=sup,
            expected_revision=1,  # Ruled (revision 0): the stored revision of the default
            width_mm="60",
            height_mm="30",
            reason="Initial stock",
        )
    url = reverse("labels:size")
    client.force_login(sup)
    read = views.label_settings

    def commit_size():
        try:
            update_label_size(
                actor=other,
                expected_revision=int(saved_before) + 1,  # Ruled (revision 0): as stored
                width_mm="80",
                height_mm="40",
                reason="Wider stock",
            )
        finally:
            connections.close_all()

    def read_then_commit():
        old = read()
        with ThreadPoolExecutor(1) as pool:
            pool.submit(commit_size).result(timeout=60)
        return old

    with monkeypatch.context() as patch:
        patch.setattr(views, "label_settings", read_then_commit)
        drawn = client.get(url)
    assert drawn.status_code == 200
    form = drawn.context["form"]
    width, height = ("60.0", "30.0") if saved_before else ("50.8", "25.4")
    assert (str(form["width_mm"].value()), str(form["height_mm"].value())) == (width, height)
    stock = drawn.context["stock"]
    assert (stock.width, stock.height) == (Decimal(width), Decimal(height))
    assert stock.text in drawn.content.decode()
    # Ruled (revision 0): the form posts the stored revision: 1 for the default labels.0001
    # made, 2 once saved.
    assert str(form["expected_revision"].value()) == str(int(saved_before) + 1)
    posted = client.post(
        url,
        {
            "expected_revision": str(form["expected_revision"].value()),
            "width_mm": "70",
            "height_mm": "35",
            "reason": "Opened before stock changed",
        },
    )
    assert posted.status_code == 200
    assert SIZE_REVISION in posted.context["form"].non_field_errors()
    assert posted.context["form"]["reason"].value() == "Opened before stock changed"
    latest = LabelSettings.objects.get()
    # Ruled (revision 0): one more than the stored revision the other save named
    assert (latest.width_mm, latest.height_mm, latest.revision) == (80, 40, int(saved_before) + 2)


@pytest.mark.django_db
def test_size_advice_describes_what_the_saved_minimum_can_hold(client, sup, accession, add):
    # All 100 identifiers were actually issued before the stock change, under the same prefix.
    for _ in range(100):
        last = add()
    assert last.code.endswith("-100")
    client.force_login(sup)
    size = reverse("labels:size")
    advice = client.get(size).content.decode()
    saved = client.post(
        size,
        {
            "expected_revision": "1",  # Ruled (revision 0): the stored revision of the default
            "width_mm": "47.1",
            "height_mm": "16.3",
            "reason": "Test the smallest stock described on the page",
        },
    )
    if saved.status_code == 200:
        assert saved.context["form"].errors
        return
    assert saved.status_code == 302
    assert LabelSettings.objects.get().revision == 2  # Ruled (revision 0)
    url = reverse("labels:accession", args=[accession.pk])
    page = client.get(url)
    printed = client.post(
        url,
        {
            "specimens": [last.pk],
            "copies": "1",
            "shown": page.context["form"]["shown"].value(),
        },
    )
    if printed["Content-Type"] == "application/pdf":
        return
    errors = printed.context["form"].non_field_errors()
    assert any(last.code in error and "barcode" in error for error in errors), errors
    assert "longest identifier the laboratory's numbering gives" not in advice, (
        f"The page promises to refuse stock too small for the longest identifier. "
        f"It saved the stock, then refused {last.code} with {list(errors)}"
    )


@pytest.mark.django_db
def test_recovery_identifies_a_first_stock_save_as_a_change_after_known_default_revision(
    client, sup, make_user
):
    url = reverse("labels:size")
    other = make_user("stock-supervisor", "supervisor")
    client.force_login(sup)
    original = client.get(url)
    form = original.context["form"]
    old_revision = str(form["expected_revision"].value())
    # Ruled (revision 0): the form posts the stored revision of the default labels.0001 made, 1.
    assert old_revision == "1" and not AuditEvent.objects.filter(action="labels.size_set").exists()
    typed = {
        "_vr_kept": KEPT_FIELD.search(original.content)[1].decode(),
        "expected_revision": old_revision,
        "width_mm": "70.0",
        "height_mm": "30.0",
        "reason": "New synthetic label roll",
    }
    past_the_limit(sup)
    stopped = client.post(url, typed, HTTP_REFERER=f"http://testserver{url}")
    assert stopped.status_code == 302 and stopped.url.startswith(reverse("account_login"))
    update_label_size(
        actor=other, expected_revision=1, width_mm="80", height_mm="40", reason="First stock save"
    )  # Ruled (revision 0)
    login = client.post(stopped.url, {"login": sup.username, "password": PASSWORD})
    assert login.status_code == 302 and login.url == url
    returned = client.get(login.url)
    form = returned.context["form"]
    restored = {key: str(form[key].value()) for key in typed if key != "_vr_kept"}
    assert restored == {key: value for key, value in typed.items() if key != "_vr_kept"}
    refused = client.post(url, restored)
    assert SIZE_REVISION in refused.context["form"].non_field_errors()
    assert LabelSettings.objects.get().revision == 2  # Ruled (revision 0)
    assert AuditEvent.objects.filter(action="labels.size_set").count() == 1
    assert b"kept without the version" not in returned.content, (
        "The form restored its original revision 0 and correctly refused the stale save, "
        "but told the operator that the original version had not been kept."
    )


@pytest.mark.django_db
def test_four_letter_prefix_settings_accept_the_stock_that_decodes_the_original_edge_sample(
    client, sup, make_user
):
    import pypdfium2 as pdfium
    import zxingcpp

    from accessions.services import update_numbering
    from labels.content import LabelContent
    from labels.layout import Stock
    from labels.render import pdf

    update_numbering(
        actor=make_user("numbering-admin", "admin"),
        expected_revision=1,
        number_prefix="WXYZ",
        reason="Synthetic numbering prefix",
    )
    client.force_login(sup)
    url = reverse("labels:size")
    form = client.get(url).context["form"]
    initial = {"expected_revision": form["expected_revision"].value(), "reason": "Test label roll"}
    for width, height in (("58.0", "16.3"), ("58.1", "16.2")):
        refused = client.post(url, {**initial, "width_mm": width, "height_mm": height})
        assert refused.status_code == 200 and refused.context["form"].errors
        # Ruled (revision 0): the default, unchanged
        assert LabelSettings.objects.get().revision == 1
    saved = client.post(url, {**initial, "width_mm": "58.1", "height_mm": "16.3"})
    assert saved.status_code == 302
    row = LabelSettings.objects.get()
    assert (row.width_mm, row.height_mm) == (Decimal("58.1"), Decimal("16.3"))
    code = "WXYZ26-000123-99"
    sample = LabelContent(1, code, "A", "S")
    with pdfium.PdfDocument(pdf([sample], Stock(row.width_mm, row.height_mm))) as document:
        pixels = document[0].render(scale=203 / 72).to_pil()
        found = {(item.format.name, item.text) for item in zxingcpp.read_barcodes(pixels)}
    assert found == {("QRCode", code), ("Code128", code)}
