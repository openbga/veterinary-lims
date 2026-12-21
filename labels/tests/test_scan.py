"""The Scan page (labels:scan): who may open it, the camera policy it alone relaxes, how a scanned
text is taken (an exact identifier shows the specimen's card on the page, anything else one and the
same answer), and the scripts it loads. The cards themselves: labels/tests/test_scan_cards.py."""

import html as htmllib
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

from accessions.services import cancel_accession, update_numbering
from accessions.tests.conftest import READERS
from core.security_headers import DEFAULT_CONTENT_SECURITY_POLICY, DEFAULT_PERMISSIONS_POLICY
from labels.views import NOT_FOUND

pytestmark = pytest.mark.django_db

SCAN = reverse("labels:scan")
SCAN_JS = Path(__file__).resolve().parents[2] / "static" / "js" / "scan.js"
STATUS = "Reading codes with the camera needs this browser's own barcode detection."
ANSWER = f"Not found {NOT_FOUND}"  # the notice's label, then the one sentence
UNSUPPORTED = "This browser cannot read codes with the camera."


def scan(client, code):
    return client.get(SCAN, {"code": code})


def body(response):
    return htmllib.unescape(response.content.decode())


def notice(response):
    """The sentence of the not-found notice, or None when the page has none."""
    page = response.content.decode()
    found = re.search(r'id="scan-not-found"[^>]*>(.*?)</div>', page, re.S)
    return (
        " ".join(re.sub(r"<[^>]+>", " ", htmllib.unescape(found.group(1))).split())
        if found
        else None
    )


def specimen_url(specimen):
    return reverse("accessions:specimen-detail", args=[specimen.pk])


@pytest.fixture
def specimen(add):
    return add()


@pytest.fixture
def lettered(make_user, receive, rex, add):
    """A specimen whose identifier has letters (the numbering prefix VD), for case checks."""
    update_numbering(
        actor=make_user("numbering", "admin"),
        expected_revision=1,
        number_prefix="VD",
        reason="Our laboratory code",
    )
    accession = receive(animals=[rex])
    result = add(accession_id=accession.pk, subject=accession.subjects.get().pk)
    assert result.code.startswith("VD")
    return result


# --- Who may open it and the policy it sets -----------------------------------------------------


@pytest.mark.parametrize("role", READERS)
def test_every_staff_role_opens_the_page_with_the_camera_allowed_and_nothing_else_relaxed(
    client, make_user, role
):
    client.force_login(make_user(f"u-{role}", role))
    response = client.get(SCAN)
    assert response.status_code == 200
    policy = response["Permissions-Policy"]
    assert "camera=(self)" in policy and "camera=()" not in policy
    for directive in DEFAULT_PERMISSIONS_POLICY.split(", "):
        if not directive.startswith("camera"):
            assert directive in policy, directive
    assert "microphone=()" in policy and "geolocation=()" in policy
    assert policy == DEFAULT_PERMISSIONS_POLICY.replace("camera=()", "camera=(self)")
    assert response["Content-Security-Policy"] == DEFAULT_CONTENT_SECURITY_POLICY


def test_every_other_page_keeps_the_default_policy(client, make_user, accession, add):
    add()
    client.force_login(make_user("client-services", "client_services"))
    for address in (
        reverse("labels:accession", args=[accession.pk]),
        reverse("accessions:detail", args=[accession.pk]),
    ):
        response = client.get(address)
        assert response["Permissions-Policy"] == DEFAULT_PERMISSIONS_POLICY, address
        assert response["Content-Security-Policy"] == DEFAULT_CONTENT_SECURITY_POLICY


def test_the_default_content_security_policy_is_not_loosened_for_the_camera():
    assert "'unsafe-inline'" not in DEFAULT_CONTENT_SECURITY_POLICY
    assert "media-src" not in DEFAULT_CONTENT_SECURITY_POLICY
    assert getattr(settings, "CONTENT_SECURITY_POLICY", DEFAULT_CONTENT_SECURITY_POLICY) == (
        DEFAULT_CONTENT_SECURITY_POLICY
    )


def test_portal_accounts_and_staff_without_a_role_are_refused(client, make_user, clinic, specimen):
    for account in (
        make_user("norole", is_staff=True, is_superuser=True),
        make_user("norole-plain"),
        make_user("portal", client=clinic),
    ):
        client.force_login(account)
        assert client.get(SCAN).status_code == 403, account.username
        # Not even a valid identifier opens anything for them.
        assert scan(client, specimen.code).status_code == 403, account.username
        assert scan(client, "nothing").status_code == 403, account.username


def test_a_visitor_who_is_not_signed_in_is_sent_to_sign_in(client, specimen):
    for response in (client.get(SCAN), scan(client, specimen.code), scan(client, "nothing")):
        assert response.status_code == 302
        assert reverse("account_login") in response["Location"]
        assert specimen_url(specimen) not in response["Location"]


def test_an_inactive_account_is_sent_to_sign_in(client, make_user, specimen):
    person = make_user("leaving", "technologist")
    client.force_login(person)
    person.is_active = False
    person.save()
    response = scan(client, specimen.code)
    assert response.status_code == 302 and reverse("account_login") in response["Location"]


# --- An exact identifier shows the specimen's card ----------------------------------------------


def card(response):
    """The scan's card on the page: (its heading text, the hrefs of its links), or None."""
    page = response.content.decode()
    found = re.search(r"<li data-scan-card[^>]*>(.*?)</li>\s*</ol>", page, re.S)
    if not found:
        return None
    heading = re.search(r"<h2[^>]*>(.*?)</h2>", found.group(1), re.S)
    title = " ".join(re.sub(r"<[^>]+>", " ", htmllib.unescape(heading.group(1))).split())
    return title, re.findall(r'<a\b[^>]*\bhref="([^"]*)"', found.group(1))


@pytest.mark.parametrize("role", READERS)
def test_every_staff_role_sees_the_specimens_card_linking_to_it_by_its_id(
    client, make_user, specimen, role
):
    client.force_login(make_user(f"u-{role}", role))
    response = scan(client, specimen.code)
    assert response.status_code == 200 and not response.has_header("Location")
    title, links = card(response)
    assert title.startswith(specimen.code)
    assert specimen_url(specimen) in links


@pytest.mark.parametrize(
    "wrap",
    ["{}", " {}", "{} ", "  {}  ", "{}\n", "{}\r\n", "{}\t", "\t{}\t", "\n{}\n", " \t{}\r\n "],
)
def test_a_wedge_scanners_whitespace_around_the_identifier_is_trimmed(
    client, staff_client, specimen, wrap
):
    response = scan(staff_client, wrap.format(specimen.code))
    assert response.status_code == 200
    assert card(response)[0].startswith(specimen.code)


@pytest.fixture
def staff_client(client, make_user):
    client.force_login(make_user("scanner", "technologist"))
    return client


def test_the_cards_links_are_the_applications_own_paths_built_from_ids(staff_client, specimen):
    response = scan(staff_client, specimen.code)
    _title, links = card(response)
    assert links
    for link in links:
        assert link.startswith("/") and not link.startswith("//") and "://" not in link
        assert specimen.code not in link
    assert response["Permissions-Policy"] == DEFAULT_PERMISSIONS_POLICY.replace(
        "camera=()", "camera=(self)"
    )


def test_a_found_specimen_empties_the_box_for_the_next_code(staff_client, specimen):
    page = scan(staff_client, specimen.code).content.decode()
    box = re.search(r'<input[^>]*name="code"[^>]*>', page).group(0)
    assert "value=" not in box and "autofocus" in box


def test_a_rejected_specimen_and_a_specimen_of_a_cancelled_accession_still_show(
    staff_client, cs, accession, add, leaked
):
    rejected = add(decision="rejected", rejection_reason=leaked, rejection_note="Empty")
    kept = add()
    response = scan(staff_client, rejected.code)
    assert response.status_code == 200 and "Rejected" in body(response)
    assert specimen_url(rejected) in card(response)[1]
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    for item in (rejected, kept):
        response = scan(staff_client, item.code)
        assert "Accession cancelled" in body(response)
        assert card(response)[1] == [specimen_url(item)]  # nothing to decide on it now
        assert staff_client.get(specimen_url(item)).status_code == 200


def test_an_identifier_with_letters_is_found_only_exactly_as_it_is_written(staff_client, lettered):
    assert card(scan(staff_client, lettered.code))[0].startswith(lettered.code)
    for wrong in (lettered.code.lower(), lettered.code.title(), lettered.code.swapcase()):
        assert wrong != lettered.code
        response = scan(staff_client, wrong)
        assert response.status_code == 200 and notice(response) == ANSWER, wrong


# --- Everything else gets one answer ------------------------------------------------------------

NOT_AN_IDENTIFIER = [
    "partial-end",
    "partial-start",
    "plus-junk",
    "junk-plus",
    "https://evil.example/",
    "http://evil.example/specimens/1/",
    "//evil.example",
    "/admin/",
    "/accessions/1/",
    "../../admin/",
    "javascript:alert(1)",
    "JaVaScRiPt:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "<script>alert(1)</script>",
    '"><img src=x onerror=alert(1)>',
    "' onfocus='alert(1)",
    "{{ 7*7 }}",
    "${7*7}",
    "' OR '1'='1",
    "'; DROP TABLE accessions_specimen; --",
    "1 OR 1=1",
    "%",
    "%%",
    "_",
    "%00",
    "\\",
    "*",
    "x" * 10_000,
    "9" * 41,
    "\x00",
    "\x01\x02",
    "\x1b[31m",
    "\x7f",
    "a\x00b",
    "\x08",
    "​",
    "‮",
    "ＶＤ２６",
    "١٢٣",
    "ポチ",
    "💥",
    "0",
    "-1",
    "nothing",
]


@pytest.mark.parametrize("raw", NOT_AN_IDENTIFIER)
def test_anything_that_is_not_an_exact_identifier_gets_the_same_answer_never_a_redirect(
    staff_client, specimen, raw
):
    if raw == "partial-end":
        raw = specimen.code[:-1]
    elif raw == "partial-start":
        raw = specimen.code[1:]
    elif raw == "plus-junk":
        raw = specimen.code + "x"
    elif raw == "junk-plus":
        raw = "x" + specimen.code
    response = scan(staff_client, raw)
    assert response.status_code == 200
    assert not response.has_header("Location")
    assert response["Content-Type"].startswith("text/html")
    if raw.strip():
        assert notice(response) == ANSWER
        assert 'id="scan-not-found"' in response.content.decode()
    # The camera policy is still the scan page's, and the specimen is not opened.
    assert "camera=(self)" in response["Permissions-Policy"]


@pytest.mark.parametrize("query", ["%ff%fe", "%ED%A0%80", "%00", "%c0%af", "code=%25", "%E2%80%AE"])
def test_a_query_string_that_is_not_valid_utf8_or_holds_a_null_is_not_a_server_error(
    staff_client, query
):
    response = staff_client.get(f"{SCAN}?code={query}")
    assert response.status_code == 200
    assert not response.has_header("Location")
    assert notice(response) == ANSWER


def test_identifiers_with_something_added_or_taken_away_are_not_found(staff_client, lettered):
    code = lettered.code
    for raw in (
        code[:-1],
        code[1:],
        code + "0",
        code + " x",
        code + ";",
        code + "\x00",
        code + "​",
        code + "/",
        f"{code}&code={code}",
        f"{code}%0a",
        "x" + code,
        f"{code} {code}",
        code.replace("-", ""),
        code.replace("-", "_"),
    ):
        response = scan(staff_client, raw)
        assert response.status_code == 200, repr(raw)
        assert notice(response) == ANSWER, repr(raw)


def test_an_identifier_of_more_than_forty_characters_is_not_found_even_when_it_starts_with_one(
    staff_client, specimen
):
    response = scan(staff_client, specimen.code + "0" * 40)
    assert response.status_code == 200 and notice(response) == ANSWER


def test_every_not_found_answer_has_the_same_status_and_sentence(staff_client, specimen):
    sentences = set()
    for raw in ("nothing", "https://evil.example/", "/admin/", "x" * 5000, "' OR 1=1 --", "\x01"):
        response = scan(staff_client, raw)
        assert response.status_code == 200
        sentences.add(notice(response))
    assert sentences == {ANSWER}


def test_the_not_found_sentence_names_no_identifier_and_no_reason(staff_client, specimen):
    page = body(scan(staff_client, "WXYZ26-000999-9"))
    sentence = notice(scan(staff_client, "WXYZ26-000999-9"))
    assert sentence == ANSWER
    assert "WXYZ26-000999-9" in page  # echoed only inside the box, escaped (see below)
    assert "cancelled" not in sentence and "rejected" not in sentence


@pytest.mark.parametrize(
    "raw",
    [
        '<script>alert("x")</script>',
        '"><img src=x onerror=alert(1)>',
        "'><svg onload=alert(1)>",
        "</textarea><script>1</script>",
        "&lt;b&gt;&amp;",
    ],
)
def test_the_scanned_text_is_html_escaped_wherever_it_is_shown(staff_client, raw):
    response = scan(staff_client, raw)
    page = response.content.decode()
    assert response.status_code == 200
    assert raw not in page or raw == "&lt;b&gt;&amp;"
    assert "<script>alert" not in page
    assert "<img src=x" not in page and "<svg onload" not in page
    assert "onerror=alert(1)>" not in page.replace("&gt;", "")
    # The input box keeps what was typed, escaped, so the person can correct it.
    assert htmllib.escape(raw) in page or htmllib.escape(raw, quote=False) in page
    assert "&amp;lt;" in page if raw == "&lt;b&gt;&amp;" else True


def test_a_blank_scan_shows_the_plain_page_without_a_not_found_notice(staff_client):
    for raw in ("", " ", "   ", "\n", "\t\r\n"):
        response = scan(staff_client, raw)
        assert response.status_code == 200
        assert "scan-not-found" not in response.content.decode(), repr(raw)
    response = staff_client.get(SCAN)
    assert response.status_code == 200 and "scan-not-found" not in response.content.decode()


def test_other_methods_and_extra_parameters_never_redirect_or_fail(staff_client, specimen):
    response = staff_client.post(SCAN, {"code": specimen.code})
    assert response.status_code in (200, 403, 405) and not response.has_header("Location")
    response = staff_client.get(SCAN, {"code": ["nothing", specimen.code]})
    assert response.status_code == 200 and not response.has_header("Location")
    response = staff_client.get(SCAN, {"next": "https://evil.example/", "code": specimen.code})
    assert response.status_code == 200 and "evil.example" not in response.content.decode()
    response = staff_client.get(SCAN, {"next": "https://evil.example/", "code": "zzz"})
    assert response.status_code == 200 and not response.has_header("Location")


def test_a_scan_does_not_record_anything(staff_client, specimen):
    from core.models import AuditEvent
    from labels.models import LabelPrint

    before = AuditEvent.objects.count()
    scan(staff_client, specimen.code)
    scan(staff_client, "nothing")
    assert AuditEvent.objects.count() == before and not LabelPrint.objects.exists()


# --- The page's markup and script -------------------------------------------------------------


def test_the_page_loads_only_its_own_scripts_and_includes_scan_js(staff_client):
    page = staff_client.get(SCAN).content.decode()
    sources = re.findall(r"<script\b[^>]*\bsrc=\"([^\"]*)\"", page)
    assert sources and all(source.startswith("/static/") for source in sources), sources
    assert any(source.split("?")[0].endswith("js/scan.js") for source in sources)
    assert not re.search(r"<script\b[^>]*\bsrc=\"(?!/static/)", page)
    # No executable inline script (the content security policy forbids it): only data blocks.
    for tag in re.findall(r"<script\b[^>]*>", page):
        assert "src=" in tag or 'type="application/json"' in tag, tag
    assert not re.search(r"\son(?:click|load|error|submit)=", page)


def test_the_camera_controls_are_hidden_until_the_script_finds_the_browser_can_read_codes(
    staff_client,
):
    page = staff_client.get(SCAN).content.decode()
    for marker in ("data-scan-start", "data-scan-stop", "data-scan-video", "data-scan-unsupported"):
        tag = re.search(rf"<[a-z]+[^>]*\b{marker}\b[^>]*>", page)
        assert tag, marker
        assert re.search(r"\shidden(\s|>|=)", tag.group(0)), marker
    status = re.search(r"<p[^>]*data-scan-status[^>]*>(.*?)</p>", page, re.S)
    assert status and STATUS in htmllib.unescape(status.group(1))
    unsupported = re.search(r"<p[^>]*data-scan-unsupported[^>]*>(.*?)</p>", page, re.S)
    assert unsupported and UNSUPPORTED in htmllib.unescape(unsupported.group(1))
    assert "Use a scanner, or type the identifier" in htmllib.unescape(unsupported.group(1))
    assert 'data-formats="code_128,qr_code"' in page


def test_the_manual_box_works_without_the_script(staff_client):
    page = staff_client.get(SCAN).content.decode()
    form = re.search(r"<form[^>]*id=\"scan-form\"[^>]*>(.*?)</form>", page, re.S)
    assert form and 'method="get"' in form.group(0)
    assert 'name="code"' in form.group(1) and 'type="submit"' in form.group(1)
    assert "autofocus" in form.group(1) and 'autocomplete="off"' in form.group(1)
    assert 'action="' not in form.group(0) or 'action="/labels/scan/"' in form.group(0)


def test_the_script_uses_only_the_browsers_own_detection_and_loads_nothing_from_elsewhere():
    source = SCAN_JS.read_text()
    assert "BarcodeDetector" in source and "getUserMedia" in source
    assert "data-scan-unsupported" in source and "unsupported.hidden = false" in source
    assert not re.search(r"https?://", source)
    for forbidden in (
        "eval(",
        "new Function",
        "document.write",
        "import(",
        "importScripts",
        "fetch(",
        "XMLHttpRequest",
    ):
        assert forbidden not in source, forbidden
    # A code read goes into the identifier box and the form is sent: never followed as an address.
    assert "window.location" not in source and "location.href" not in source
    assert "location.assign" not in source and "location.replace" not in source
