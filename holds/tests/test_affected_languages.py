"""Affected reports and a version's recipients in the person's language (core.language): their
columns, filters, kinds, methods and messages are translated, while report and run numbers, tests,
names, sites and destinations stay as recorded. The version they open is still in English, and so
are the forms that share the filter's fields."""

import re

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.days import laboratory_date
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from catalog.lab_tests import update_test
from holds.forms import ReportFilter
from reports.display import KIND_NAMES, METHOD_NAMES
from reports.models import DeliveryMethod
from reports.tests.delivery_examples import grant, publish, revoke
from reports.tests.test_amendments import amend
from reports.tests.test_report_deliveries import MAIL, dispatch
from runs.tests.conftest import new_run

pytest_plugins = ["accessions.tests.language_fixtures"]

URL = reverse("holds:affected")
FAX = "+1 555 0100 (ext. 7)"
# Written the same in these languages.
SAME = {
    "Actions": {"fr"},
    "Contact <bdi>%(name)s</bdi>": {"fr"},
    "Destination": {"fr"},
    "Fax": {"es", "fr", "pt"},
    "Final": {"es", "pt", "id"},
    "Portal": {"es", "pt", "id"},
    "Run": {"id"},
    "Site": {"fr"},
    "Site <bdi>%(name)s</bdi>": {"fr"},
    "versions": {"fr"},
}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or code in SAME.get(text, ())), f"{code}: {text!r}"
    return own


def page_of(version):
    return reverse("holds:recipients", args=[version.pk])


def cells(page):
    body = main_part(page)[1]
    return body[body.index("<tbody>") : body.index("</tbody>")]


@pytest.fixture
def barn(farm):
    return farm.sites.create(name="North barn")


@pytest.fixture
def released(cs, accession, reviewed_order, releaser, other, farm, barn):
    """One version with a copy by each method: the mailed one was sent, the fax later revoked."""
    grant(cs, accession, farm, site_id=barn.pk)
    mail = grant(cs, accession, other, "mail", destination=MAIL)
    fax = grant(cs, accession, farm, "fax", destination=FAX)
    version = publish(releaser, accession)
    dispatch(cs, version.deliveries.get(recipient=mail))
    revoke(cs, accession, fax)
    return version


@pytest.mark.parametrize("code", CHOSEN)
def test_the_filter_and_the_methods_are_worded_in_every_language(code):
    fields = ReportFilter.base_fields
    names = ("test", "run", "released_from", "released_to")
    marked = [*(fields[name].label for name in names), *METHOD_NAMES.values()]
    marked += [fields["test"].empty_label, fields["run"].empty_label]
    assert len(marked) == 9
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        assert (own == english) is (code in SAME.get(english, ())), f"{code}: {english!r}"


def test_a_method_reads_in_english_as_its_label():
    assert set(METHOD_NAMES) == set(DeliveryMethod)
    with translation.override("en"):
        for method, name in METHOD_NAMES.items():
            assert str(name) == DeliveryMethod(method).label


@pytest.mark.django_db
def test_both_pages_are_in_the_persons_language_with_records_as_recorded(
    released, sup, cs, clinic, other, farm, barn, read_in
):
    """Every text of the English page either changes or is a record."""
    organizations = {f"{party.name} (#{party.pk})" for party in (other, farm, barn)}
    records = {released.code, clinic.name, FAX, *MAIL.splitlines(), *organizations}
    # One word in both languages, and the sender's name.
    records |= {"Final", "Portal", "Fax", cs.get_full_name() or cs.username}
    for url, title, wanted in (
        (URL, "Informes afectados", {"Released from", "All runs", "Recipients"}),
        (
            page_of(released),
            f"Destinatarios de {released.code}",
            {"At release", "Mail", "Portal access only", "Revoked later", "Sent by"},
        ),
    ):
        english = read_in("en", sup).get(url)
        tag, body = main_part(english)
        assert "lang=" not in tag and 'lang="' not in body
        assert wanted <= texts(body), url
        spanish = read_in("es", sup).get(url)
        tag, own = main_part(spanish)
        assert 'lang="es"' in tag and 'lang="en"' not in own
        assert f"<title>{title} · " in spanish.content.decode()
        kept = left_in_english(body, own, records)
        assert not kept, f"still in English {sorted(kept)}"


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_lists_columns_kinds_and_messages(released, sup, clinic, read_in, code):
    client = read_in(code, sup)
    page = client.get(URL)
    body = main_part(page)[1]
    for text in ("Report", "Kind", "Released", "Submitter", "Additional recipients", "Actions"):
        assert f'data-vr-col-label="{own_words(code, text)}"' in body, text
    intro = (
        "Find report versions containing reviewed results by test, run and release date, "
        "including versions later replaced."
    )
    assert own_words(code, intro) in shown(body)
    assert own_words(code, "versions", "list noun") in shown(body[body.index("vr-pagination") :])
    row = cells(page)
    with translation.override(code):
        kind = str(KIND_NAMES[released.kind, False])
    assert f"<td>{kind}</td>" in row and f"<bdi>{clinic.name}</bdi>" in row
    link = own_words(code, 'Recipients<span class="visually-hidden"> of %(code)s</span>')
    assert link % {"code": f'<span class="vr-id-text">{released.code}</span>'} in row
    refusal = "Correct the highlighted filters to see report versions."
    for query, text in (
        ({"q": "nothing"}, "No versions match these filters"),
        ({"q": "x" * 201}, refusal),
        ({"test": "invalid"}, refusal),
        ({"released_from": "2026-02-02", "released_to": "2026-02-01"}, refusal),
    ):
        answer = client.get(URL, query)
        assert not list(answer.context["page_obj"])
        assert own_words(code, text) in shown(main_part(answer)[1]), query
    searched = own_words(code, "Report number or submitter")
    assert f'placeholder="{searched}"' in body


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_a_laboratory_without_reviewed_results(sup, read_in, code):
    words = shown(main_part(read_in(code, sup).get(URL))[1])
    assert own_words(code, "No reports with reviewed results") in words
    assert own_words(code, "Each released version with reviewed results appears here.") in words


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_recipients_of_a_version(released, sup, cs, other, farm, barn, read_in, code):
    page = read_in(code, sup).get(page_of(released))
    body = main_part(page)[1]
    words = shown(body)
    for text, context in (
        ("Affected reports", None),
        ("At release", None),
        ("Submitter", None),
        ("Site", None),
        ("Additional recipients", None),
        ("Recipient", None),
        ("Method", "delivery"),
        ("Destination", "delivery"),
        ("Dispatch", "delivery"),
        (
            "These instructions show who was listed to receive the report. They do not confirm "
            "receipt or a download.",
            None,
        ),
    ):
        assert own_words(code, text, context) in words, text
    portal, mail, fax = cells(page).split("</tr>")[:3]
    name = f"<bdi>{farm.name} (#{farm.pk})</bdi>"
    at = own_words(code, "Site <bdi>%(name)s</bdi>") % {"name": f"{barn.name} (#{barn.pk})"}
    assert f"{name} · {at}" in portal
    for row, method in ((portal, "Portal"), (mail, "Mail"), (fax, "Fax")):
        context = None if method == "Portal" else "delivery method"
        assert f"<td>{own_words(code, method, context)}</td>" in row, method
    assert own_words(code, "Portal access only") in portal
    sender = cs.get_full_name() or cs.username
    assert own_words(code, "Sent by <bdi>%(name)s</bdi>") % {"name": sender} in mail
    assert f'<span class="vr-id-text">{MAIL.replace(chr(10), "<br>")}</span>' in mail
    assert own_words(code, "Not recorded", "dispatch") in fax and f">{FAX}</span>" in fax
    later = own_words(code, "Revoked later")
    assert [later in shown(row) for row in (portal, mail, fax)] == [False, False, True]


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_a_version_without_additional_recipients(
    cs, accession, reviewed_order, releaser, sup, read_in, code
):
    version = publish(releaser, accession)
    words = shown(main_part(read_in(code, sup).get(page_of(version)))[1])
    for text in (
        "No additional recipients recorded",
        "This version has no recorded delivery instructions beyond the submitter.",
    ):
        assert own_words(code, text) in words, text


@pytest.mark.django_db
def test_a_contact_and_an_amended_kind_are_worded(
    released, sup, cs, accession, other, releaser, read_in
):
    contact = other.contacts.create(name="Synthetic Contact", email="contact@example.invalid")
    grant(cs, accession, other, "mail", destination="18 Example Lane", contact_id=contact.pk)
    amend(sup, accession, details={"client_reference": "CORR-7"})
    later = publish(releaser, accession)
    client = read_in("fr", sup)
    newest, first = cells(client.get(URL)).split("</tr>")[:2]
    assert "<td>Modifié (définitif)</td>" in newest and "Modifié" not in first
    body = main_part(client.get(page_of(later)))[1]
    assert "Modifié (définitif)" in shown(body)
    assert f"Contact <bdi>{contact.name} (#{contact.pk})</bdi>" in body


@pytest.mark.django_db
def test_a_retired_test_is_worded_in_the_filter_and_not_in_the_form(
    released, reviewed_order, tech, panel, sup, read_in
):
    """The filter and the form for a test hold offer the same tests; only the filter's page is
    translated. A chosen run reads the same in both."""
    run = new_run(tech, panel)
    test = reviewed_order.test
    update_test(
        actor=sup,
        test_id=test.pk,
        expected_revision=test.revision,
        is_active=False,
        reason="Retire the old catalog entry.",
    )
    named = f"{test.code} · {test.name} · "
    day = laboratory_date(released.released_at).isoformat()
    for code in ("en", *CHOSEN):
        client = read_in(code, sup)
        for lookup, word in (
            ("affected-tests", own_words(code, "Retired", "test")),
            ("hold-tests", "Retired"),
        ):
            offered = client.get(reverse("lookup", args=[lookup]), {"q": test.code}).json()
            assert named + word in [row["text"] for row in offered["results"]], (code, lookup)
        page = client.get(URL, {"test": test.pk, "released_from": day, "released_to": day})
        assert list(page.context["page_obj"]) == [released]
        body = main_part(page)[1]
        assert f"{named}{own_words(code, 'Retired', 'test')}" in texts(body)
        chips = shown(body.split('class="vr-chips"')[1].split("</table>")[0])
        assert f"{own_words(code, 'Test')}: {test.name}" in chips
        assert f"{own_words(code, 'Released from')}: {day}" in chips
        page = client.get(URL, {"run": run.pk})
        chips = shown(main_part(page)[1].split('class="vr-chips"')[1])
        assert f"{own_words(code, 'Run', 'laboratory run')}: {run.number}" in chips
        assert not list(page.context["page_obj"])


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(released, sup, clinic, read_in):
    for code in ("ar", "ur"):
        page = read_in(code, sup).get(page_of(released))
        # The tab, the heading and the breadcrumb hold plain text: an isolate keeps the order.
        title = own_words(code, "Recipients of %(code)s") % {"code": f"\u2066{released.code}\u2069"}
        whole = page.content.decode()
        assert f"<title>{title} · " in whole
        assert re.search(rf"<h1[^>]*>\s*{title}\s*</h1>", whole)
        assert f'aria-current="page">{title}</li>' in whole
    assert "\u2066" not in read_in("fr", sup).get(page_of(released)).content.decode()


@pytest.mark.django_db
def test_markup_in_a_destination_and_a_name_is_shown_as_typed(
    accession, reviewed_order, releaser, cs, sup, other, read_in
):
    type(other).objects.filter(pk=other.pk).update(name="<b>Other</b>")
    grant(cs, accession, other, "mail", destination="<b>18</b>\nExample Lane")
    version = publish(releaser, accession)
    body = main_part(read_in("ar", sup).get(page_of(version)))[1]
    assert '<span class="vr-id-text">&lt;b&gt;18&lt;/b&gt;<br>Example Lane</span>' in body
    assert f"<bdi>&lt;b&gt;Other&lt;/b&gt; (#{other.pk})</bdi>" in body


@pytest.mark.django_db
def test_the_version_and_the_forms_stay_in_english(released, sup, read_in):
    client = read_in("fr", sup)
    for url, wanted in (
        (reverse("reports:version", args=[released.pk]), {released.kind_label}),
        (reverse("holds:place"), {"Test", "First day"}),
        (reverse("holds:place-run"), {"Run", "First day"}),
    ):
        tag, body = main_part(client.get(url))
        assert 'lang="en"' in tag and wanted <= texts(body), url


@pytest.mark.django_db
def test_only_supervisors_read_the_pages_in_any_language(released, sup, tech, make_user, read_in):
    for user, status in ((tech, 403), (sup, 200), (make_user("admin", "admin"), 200)):
        client = read_in("fr", user)
        for url in (URL, page_of(released), reverse("lookup", args=["affected-tests"])):
            assert client.get(url).status_code == status, url
