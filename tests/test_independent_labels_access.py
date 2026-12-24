"""Independent checks for label authorization and the manual scan workflow."""

import re
from decimal import Decimal
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from accessions.services import cancel_accession, update_numbering
from accessions.specimen_selectors import accession_specimens
from accessions.tests.conftest import *  # noqa: F403
from accessions.tests.specimens.conftest import *  # noqa: F403
from core.models import AuditEvent
from core.security_headers import DEFAULT_CONTENT_SECURITY_POLICY, DEFAULT_PERMISSIONS_POLICY
from labels.models import LabelPrint, LabelSettings, PrintedSpecimen
from labels.services import label_settings, print_claim, print_labels, update_label_size
from labels.tests.conftest import label_size_row  # noqa: F401  Ruled (revision 0): the row labels.0001 makes, which an earlier transactional test on the same worker empties

pytestmark = pytest.mark.django_db

NOT_FOUND = "No specimen has this identifier. Check the label and scan or type it again."
SCAN_POLICY = DEFAULT_PERMISSIONS_POLICY.replace("camera=()", "camera=(self)")


def opened(response):
    """Where the scan's card opens the specimen (its Open specimen button): a scan stays on the
    Scan page and shows the specimen as a card (labels.scan_cards). Ruled (scan card)."""
    assert response.status_code == 200 and not response.has_header("Location")
    found = re.search(
        r'<a class="btn[^"]*" href="([^"]*)">(?:(?!</a>).)*Open specimen</a>',
        response.content.decode(),
        re.S,
    )
    return found.group(1) if found else None


class Page(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.tags = []
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def links(self):
        return {attrs.get("href") for tag, attrs in self.tags if tag == "a"}


@pytest.fixture
def two_clients(add, receive, farm, cow):
    local = add()
    other_accession = receive(submitter=farm, animals=[cow])
    remote = add(accession_id=other_accession.pk, subject=other_accession.subjects.get().pk)
    return local, remote


def accession_print_url(specimen):
    return reverse("labels:accession", args=[specimen.accession_id])


def specimen_url(specimen):
    return reverse("accessions:specimen-detail", args=[specimen.pk])


def issued_claim(accession):
    return print_claim(accession, accession_specimens(accession), label_settings())


def assert_label_history(*, prints, size_changes):
    assert LabelPrint.objects.count() == prints
    assert PrintedSpecimen.objects.count() == prints
    assert AuditEvent.objects.filter(action="labels.printed").count() == prints
    assert AuditEvent.objects.filter(action="labels.size_set").count() == size_changes
    # Ruled (revision 0): the size row always exists (labels.0001 makes it at revision 1);
    # each save adds one.
    assert LabelSettings.objects.get().revision == 1 + size_changes


@pytest.mark.parametrize(
    ("kind", "print_allowed", "size_allowed", "scan_allowed", "denied_status"),
    [
        ("admin", True, True, True, 403),
        ("supervisor", True, True, True, 403),
        ("client_services", True, False, True, 403),
        ("technologist", True, False, True, 403),
        ("pathologist", False, False, True, 403),
        ("billing", False, False, True, 403),
        ("portal-same", False, False, False, 403),
        ("portal-other", False, False, False, 403),
        ("no-role", False, False, False, 403),
        ("superuser-only", False, False, False, 403),
        ("inactive", False, False, False, 302),
        ("anonymous", False, False, False, 302),
    ],
)
def test_label_routes_services_and_links_agree_on_roles(
    client,
    make_user,
    two_clients,
    clinic,
    farm,
    kind,
    print_allowed,
    size_allowed,
    scan_allowed,
    denied_status,
):
    local, remote = two_clients
    if kind == "anonymous":
        actor = AnonymousUser()
    elif kind.startswith("portal-"):
        actor = make_user(kind, client=clinic if kind == "portal-same" else farm)
    elif kind == "no-role":
        actor = make_user(kind)
    elif kind == "superuser-only":
        actor = make_user(kind, is_staff=True, is_superuser=True)
    else:
        actor = make_user(kind, "admin" if kind == "inactive" else kind)
    if actor.is_authenticated:
        client.force_login(actor)
    if kind == "inactive":
        # The direct service still gets the previously active instance.
        inactive = type(actor).objects.get(pk=actor.pk)
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])

    login = reverse("account_login")
    scan = reverse("labels:scan")
    size = reverse("labels:size")
    print_page = accession_print_url(local)
    shown = issued_claim(local.accession)
    print_request = {"specimens": [local.pk], "copies": 1, "shown": shown}
    size_request = {
        "expected_revision": 1,  # Ruled (revision 0): the stored revision of the default, not 0
        "width_mm": "57.0",
        "height_mm": "32.0",
        "reason": "New test roll",
    }

    def check_status(response, allowed, success_status=200):
        assert response.status_code == (success_status if allowed else denied_status)
        if response.status_code == 302 and not allowed:
            assert urlsplit(response["Location"]).path == login

    check_status(client.get(print_page), print_allowed)
    check_status(client.get(size), size_allowed)
    scan_page = client.get(scan)
    check_status(scan_page, scan_allowed)
    # The manual scanner uses GET. A POST may render its empty form for a staff account.
    check_status(client.post(scan, {"code": local.code}), scan_allowed)
    for item in two_clients:
        result = client.get(scan, {"code": item.code})
        check_status(result, scan_allowed)  # Ruled (scan card): a card, not a redirect
        if scan_allowed:
            assert opened(result) == specimen_url(item)
            assert client.get(opened(result)).status_code == 200

    if scan_allowed:
        accession = client.get(reverse("accessions:detail", args=[local.accession_id]))
        specimen = client.get(specimen_url(local))
        assert scan in Page(accession).links()
        assert (size in Page(accession).links()) == size_allowed
        assert (print_page in Page(accession).links()) == print_allowed
        assert (f"{print_page}?specimen={local.pk}" in Page(specimen).links()) == print_allowed
    else:
        for item in (local, remote):
            check_status(client.get(reverse("accessions:detail", args=[item.accession_id])), False)
            check_status(client.get(accession_print_url(item)), False)
            check_status(client.get(specimen_url(item)), False)

    print_response = client.post(print_page, print_request)
    check_status(print_response, print_allowed)
    if print_allowed:
        assert print_response["Content-Type"] == "application/pdf"
        label_print, content = print_labels(
            actor=actor, accession_id=local.accession_id, **print_request
        )
        assert label_print.printed_by_id == actor.pk
        assert content.startswith(b"%PDF-")
    else:
        with pytest.raises(PermissionDenied):
            print_labels(actor=actor, accession_id=local.accession_id, **print_request)

    check_status(client.post(size, size_request), size_allowed, 302)
    if size_allowed:
        saved = update_label_size(
            actor=actor,
            expected_revision=2,  # Ruled (revision 0): the default is 1, the first save 2
            width_mm=Decimal("60.0"),
            height_mm=Decimal("34.0"),
            reason="Another test roll",
        )
        assert saved.revision == 3  # Ruled (revision 0)
    else:
        with pytest.raises(PermissionDenied):
            update_label_size(
                actor=actor,
                expected_revision=1,  # Ruled (revision 0)
                width_mm=Decimal("57.0"),
                height_mm=Decimal("32.0"),
                reason="New test roll",
            )
    assert_label_history(prints=2 if print_allowed else 0, size_changes=2 if size_allowed else 0)


def test_print_request_refuses_a_selection_crossing_accessions_without_partial_print(
    client,
    cs,
    two_clients,
):
    local, remote = two_clients
    client.force_login(cs)
    form_page = client.get(accession_print_url(local))
    assert form_page.status_code == 200
    shown = form_page.context["form"]["shown"].value()
    request = {"specimens": [local.pk, remote.pk], "copies": 2, "shown": shown}
    response = client.post(accession_print_url(local), request)
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/html")
    assert response.context["form"].errors["specimens"] == [
        "Choose specimens of this accession that take a label."
    ]
    assert remote.code not in response.content.decode()
    with pytest.raises(ValidationError, match="Choose specimens of this accession"):
        print_labels(actor=cs, accession_id=local.accession_id, **request)
    assert_label_history(prints=0, size_changes=0)


def test_scan_opens_rejected_and_cancelled_specimens_but_print_links_are_absent(
    client,
    cs,
    accession,
    add,
    leaked,
    receive,
    farm,
    cow,
):
    rejected = add(decision="rejected", rejection_reason=leaked, rejection_note="Empty tube")
    other_accession = receive(submitter=farm, animals=[cow])
    cancelled = add(accession_id=other_accession.pk, subject=other_accession.subjects.get().pk)
    cancel_accession(
        actor=cs,
        accession_id=other_accession.pk,
        expected_revision=1,
        reason="Synthetic duplicate accession",
    )
    assert accession.pk != other_accession.pk
    client.force_login(cs)
    for specimen in (rejected, cancelled):
        response = client.get(reverse("labels:scan"), {"code": specimen.code})
        # Ruled (scan card): the card's Open specimen link leads there, not a redirect
        assert opened(response) == specimen_url(specimen)
        detail = client.get(opened(response))
        assert detail.status_code == 200
        assert f"{accession_print_url(specimen)}?specimen={specimen.pk}" not in Page(detail).links()
    assert_label_history(prints=0, size_changes=0)


def test_manual_scan_uses_exact_case_and_one_message_for_nonmatching_text(
    client,
    cs,
    make_user,
    receive,
    rex,
    add,
):
    update_numbering(
        actor=make_user("numbering-admin", "admin"),
        expected_revision=1,
        number_prefix="EX",
        reason="Synthetic laboratory identifier prefix",
    )
    accession = receive(animals=[rex])
    specimen = add(accession_id=accession.pk, subject=accession.subjects.get().pk)
    assert specimen.code.startswith("EX")
    client.force_login(cs)
    scan = reverse("labels:scan")
    blank = client.get(scan, {"code": " \r\t "})
    assert blank.status_code == 200
    assert blank.context["not_found"] is None
    for candidate in (specimen.code, f" \t{specimen.code}\r\n "):
        response = client.get(scan, {"code": candidate})
        assert opened(response) == specimen_url(specimen)  # Ruled (scan card)
    invalid = (
        specimen.code.lower(),
        specimen.code.replace("-", " -", 1),
        specimen.code.translate(str.maketrans("0123456789", "０１２３４５６７８９")),
        f"https://example.invalid{specimen_url(specimen)}",
        f"<b>{specimen.code}</b>",
        f"{specimen.code}\x00",
        f"{specimen.code}{'9' * 41}",
    )
    for candidate in invalid:
        response = client.get(scan, {"code": candidate})
        assert response.status_code == 200, repr(candidate)
        assert "Location" not in response
        assert response.context["not_found"] == NOT_FOUND
        assert response.context["form"]["code"].value() == candidate
        assert f"<b>{specimen.code}</b>" not in response.content.decode()
    assert_label_history(prints=0, size_changes=0)


def test_scan_form_submits_without_javascript_and_only_scan_enables_camera(client, make_user, add):
    actor = make_user("supervisor-reviewer", "supervisor")
    specimen = add()
    scan = reverse("labels:scan")
    client.force_login(actor)
    scan_page = client.get(scan)
    assert scan_page.status_code == 200
    page = Page(scan_page)
    form = next(
        attrs for tag, attrs in page.tags if tag == "form" and attrs.get("id") == "scan-form"
    )
    assert form["method"].lower() == "get"
    input_field = next(
        attrs for tag, attrs in page.tags if tag == "input" and attrs.get("name") == "code"
    )
    assert "autofocus" in input_field
    assert any(tag == "button" and attrs.get("type") == "submit" for tag, attrs in page.tags)
    submission = client.get(
        urljoin(scan, form.get("action", "")), {input_field["name"]: specimen.code}
    )
    assert opened(submission) == specimen_url(specimen)  # Ruled (scan card)

    assets = [attrs["src"] for tag, attrs in page.tags if tag == "script" and "src" in attrs]
    assets.extend(
        attrs["href"]
        for tag, attrs in page.tags
        if tag == "link" and "stylesheet" in attrs.get("rel", "").split()
    )
    assert all(src.startswith("/static/") for src in assets)
    assert any(re.search(r"/js/scan(?:\.[a-f0-9]+)?\.js$", src) for src in assets)
    for response in (scan_page, submission, client.get(scan, {"code": "unknown"})):
        assert response["Permissions-Policy"] == SCAN_POLICY
        assert response["Content-Security-Policy"] == DEFAULT_CONTENT_SECURITY_POLICY
    for path in (specimen_url(specimen), accession_print_url(specimen), reverse("labels:size")):
        response = client.get(path)
        assert response.status_code == 200
        assert response["Permissions-Policy"] == DEFAULT_PERMISSIONS_POLICY
        assert response["Content-Security-Policy"] == DEFAULT_CONTENT_SECURITY_POLICY
