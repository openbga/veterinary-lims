"""The Sections, Specimen types and Units pages: who reads them, who changes them, and what each
page shows."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from catalog.models import Section, SpecimenType, Unit
from catalog.services import update_section
from core.models import AuditEvent

from .conftest import KEEPERS, NOT_KEEPERS, READERS

pytestmark = pytest.mark.django_db
KINDS = ("section", "specimen-type", "unit")
CHANGE_PAGES = ("create", "edit")


@pytest.fixture
def records(serology, serum, mmol):
    return {"section": serology, "specimen-type": serum, "unit": mmol}


def urls(records):
    out = {}
    for kind, obj in records.items():
        out[kind, "list"] = reverse(f"catalog:{kind}-list")
        out[kind, "create"] = reverse(f"catalog:{kind}-create")
        out[kind, "detail"] = reverse(f"catalog:{kind}-detail", args=[obj.pk])
        out[kind, "edit"] = reverse(f"catalog:{kind}-edit", args=[obj.pk])
    return out


def posted(kind, obj, **changes):
    """What the edit form posts for `obj` unchanged, with `changes`."""
    data = {"expected_revision": obj.revision, "reason": "Correction", "is_active": "on"}
    if kind == "section":
        data |= {"name": obj.name, "lead": obj.lead_id or ""}
    elif kind == "specimen-type":
        data |= {
            "name": obj.name,
            "container": obj.container,
            "coolant": obj.coolant,
            "divisible": "on" if obj.divisible else "",
        }
    else:
        data |= {"symbol": obj.symbol, "ucum_code": obj.ucum_code, "description": obj.description}
    return data | changes


@pytest.mark.parametrize("role", READERS)
def test_every_staff_role_reads_the_lists_and_record_pages(client, make_user, records, role):
    client.force_login(make_user(f"reader-{role}", role))
    page = urls(records)
    keeps = role in KEEPERS
    for kind, text in (
        ("section", "Serology"),
        ("specimen-type", "Red-top tube"),
        ("unit", "mmol/L"),
    ):
        listing = client.get(page[kind, "list"])
        assert listing.status_code == 200 and text in listing.content.decode()
        detail = client.get(page[kind, "detail"])
        assert detail.status_code == 200 and text in detail.content.decode()
        # The controls are links to the forms, shown only to keepers.
        assert (f'href="{page[kind, "create"]}"' in listing.content.decode()) is keeps
        assert (f'href="{page[kind, "edit"]}"' in detail.content.decode()) is keeps


def test_portal_accounts_visitors_and_accounts_without_a_role_are_refused(
    client, make_user, records, clinic
):
    page = urls(records)
    for account in (make_user("portal", client=clinic), make_user("owner", is_superuser=True)):
        client.force_login(account)
        for key, url in page.items():
            assert client.get(url).status_code == 403, key
            if key[1] in CHANGE_PAGES:
                assert client.post(url, {"name": "Refused"}).status_code == 403, key
    client.logout()
    for url in page.values():
        response = client.get(url)
        assert response.status_code == 302 and reverse("account_login") in response["Location"]
        assert client.post(url, {}).status_code == 302
    assert not AuditEvent.objects.exists()


@pytest.mark.parametrize("role", NOT_KEEPERS)
def test_roles_that_only_read_cannot_open_or_submit_a_change(client, make_user, records, role):
    client.force_login(make_user(f"reader-{role}", role))
    page = urls(records)
    for kind, obj in records.items():
        for name in CHANGE_PAGES:
            assert client.get(page[kind, name]).status_code == 403
            data = posted(kind, obj, name="Refused", symbol="refused", code="REF")
            assert client.post(page[kind, name], data).status_code == 403
    for obj in records.values():
        obj.refresh_from_db()
        assert obj.revision == 1
    assert Section.objects.count() == SpecimenType.objects.count() == Unit.objects.count() == 1
    assert not AuditEvent.objects.exists()


@pytest.mark.parametrize("kind", KINDS)
def test_unknown_records_are_not_found(client, keeper, kind):
    client.force_login(keeper)
    for name in ("detail", "edit"):
        assert client.get(reverse(f"catalog:{kind}-{name}", args=[999999])).status_code == 404
    assert client.post(reverse(f"catalog:{kind}-edit", args=[999999]), {}).status_code == 404


def test_a_keeper_creates_each_kind_with_its_code_in_capitals(client, keeper):
    client.force_login(keeper)
    created = {
        "section": {"name": " Clinical pathology ", "code": " clinpath ", "lead": keeper.pk},
        "specimen-type": {
            "name": "Serum",
            "code": "serum",
            "container": "Red-top tube",
            "coolant": "cold_packs",
            "divisible": "on",
        },
        "unit": {"symbol": " ×10³/µL ", "code": "k-ul", "ucum_code": "10*3/uL"},
    }
    for kind, data in created.items():
        response = client.post(reverse(f"catalog:{kind}-create"), data)
        assert response.status_code == 302, response.content.decode()[:500]
    section, kind_, unit = Section.objects.get(), SpecimenType.objects.get(), Unit.objects.get()
    assert (section.code, section.name, section.lead) == ("CLINPATH", "Clinical pathology", keeper)
    assert (kind_.code, kind_.coolant, kind_.divisible) == ("SERUM", "cold_packs", True)
    assert (unit.code, unit.symbol, unit.ucum_code) == ("K-UL", "×10³/µL", "10*3/uL")
    assert response["Location"] == reverse("catalog:unit-detail", args=[unit.pk])
    assert AuditEvent.objects.filter(actor=keeper).count() == 3
    detail = client.get(response["Location"]).content.decode()
    assert "×10³/µL" in detail and "10*3/uL" in detail


def test_the_create_forms_refuse_taken_or_malformed_values_and_keep_the_input(
    client, keeper, records
):
    client.force_login(keeper)
    taken = client.post(
        reverse("catalog:section-create"), {"name": "Serology 2", "code": "serology"}
    ).content.decode()
    assert "Another section already uses this code." in taken and 'value="Serology 2"' in taken
    named = client.post(
        reverse("catalog:specimen-type-create"),
        {"name": "SERUM", "code": "SER2", "coolant": "ambient"},
    ).content.decode()
    assert "Another active specimen type already has this name." in named
    bad = client.post(
        reverse("catalog:unit-create"), {"symbol": "×10⁹/L", "code": "E9", "ucum_code": "10 9/L"}
    ).content.decode()
    assert "A UCUM code uses only ASCII letters, digits and signs" in bad
    assert 'value="×10⁹/L"' in bad and 'value="10 9/L"' in bad
    symbol = client.post(
        reverse("catalog:unit-create"), {"symbol": "mmol/L", "code": "MMOL2"}
    ).content.decode()
    assert "Another unit already has this symbol." in symbol
    code = client.post(
        reverse("catalog:section-create"), {"name": "Bad", "code": "bad code!"}
    ).content.decode()
    assert "Use capital letters, digits, hyphens and underscores" in code
    assert Section.objects.count() == SpecimenType.objects.count() == Unit.objects.count() == 1
    assert not AuditEvent.objects.exists()


@pytest.mark.parametrize("kind", KINDS)
def test_the_edit_form_has_no_code_field_and_keeps_the_code(client, keeper, records, kind):
    obj = records[kind]
    client.force_login(keeper)
    url = reverse(f"catalog:{kind}-edit", args=[obj.pk])
    page = client.get(url)
    assert "code" not in page.context["form"].fields
    assert 'name="code"' not in page.content.decode() and obj.code in page.content.decode()
    change = {"symbol": "mmol/l"} if kind == "unit" else {"name": "Renamed"}
    response = client.post(url, posted(kind, obj, code="CHANGED", **change))
    assert response.status_code == 302
    obj.refresh_from_db()
    assert obj.code == records[kind].code and obj.revision == 2
    assert AuditEvent.objects.get().reason == "Correction"


@pytest.mark.parametrize("kind", KINDS)
def test_an_edit_drawn_before_another_change_is_refused_and_keeps_the_input(
    client, keeper, records, kind
):
    obj = records[kind]
    client.force_login(keeper)
    change = {"description": "Typed meanwhile"} if kind == "unit" else {"name": "Typed meanwhile"}
    stale = posted(kind, obj, **change)
    type(obj).objects.filter(pk=obj.pk).update(revision=2)
    body = client.post(reverse(f"catalog:{kind}-edit", args=[obj.pk]), stale).content.decode()
    noun = kind.replace("-", " ")
    assert f"This {noun} changed. Reload and review the current record." in body
    assert 'value="Typed meanwhile"' in body
    # A stale form refused by its own checks (the reason left out) says so too.
    stale["reason"] = ""
    body = client.post(reverse(f"catalog:{kind}-edit", args=[obj.pk]), stale).content.decode()
    assert f"This {noun} changed." in body
    assert not AuditEvent.objects.exists()


def test_retiring_shows_the_record_retired_and_the_history_shows_the_change(
    client, keeper, make_user, serology
):
    lead = make_user("lead", "supervisor", first_name="Lee", last_name="Lead")
    client.force_login(keeper)
    url = reverse("catalog:section-edit", args=[serology.pk])
    client.post(url, posted("section", serology, lead=lead.pk, reason="Name the lead"))
    serology.refresh_from_db()
    data = posted("section", serology, is_active="", reason="Merged into clinical pathology")
    assert client.post(url, data).status_code == 302
    body = client.get(reverse("catalog:section-detail", args=[serology.pk])).content.decode()
    assert "This section is retired." in body
    assert "Merged into clinical pathology" in body and "Name the lead" in body
    assert "Lee Lead" in body and "No lead" in body  # the lead's change, before and after
    listing = client.get(reverse("catalog:section-list") + "?active=no").content.decode()
    assert "Serology" in listing and "Retired" in listing


def test_the_lead_offers_supervisors_and_keeps_the_current_lead(
    client, keeper, make_user, serology
):
    tech = make_user("tech", "technologist", first_name="Tess")
    former = make_user("former", "supervisor", first_name="Fran")
    update_section(
        actor=keeper, section_id=serology.pk, expected_revision=1, reason="x", lead=former
    )
    former.groups.clear()
    client.force_login(keeper)
    form = client.get(reverse("catalog:section-edit", args=[serology.pk])).context["form"]
    offered = set(form.fields["lead"].queryset)
    assert keeper in offered and former in offered and tech not in offered
    new = client.get(reverse("catalog:section-create")).context["form"]
    assert set(new.fields["lead"].queryset) == {keeper}
    refused = client.post(
        reverse("catalog:section-create"), {"name": "New", "code": "NEW", "lead": tech.pk}
    )
    assert refused.status_code == 200 and not Section.objects.filter(code="NEW").exists()


def test_the_specimen_type_list_filters_by_coolant_and_status(client, keeper, serum):
    SpecimenType.objects.create(code="TISSUE", name="Tissue", coolant="ambient", is_active=False)
    client.force_login(keeper)
    url = reverse("catalog:specimen-type-list")
    cold = client.get(url + "?coolant=cold_packs").content.decode()
    assert "Serum" in cold and "Tissue" not in cold
    retired = client.get(url + "?active=no").content.decode()
    assert "Tissue" in retired and "Serum" not in retired
    found = client.get(url + "?q=red-top").content.decode()
    assert "Serum" in found and "Tissue" not in found
    invalid = client.get(url + "?coolant=wet_ice").content.decode()
    assert "Serum" not in invalid


@pytest.mark.parametrize("kind", KINDS)
def test_list_pages_keep_a_query_budget(client, keeper, make_user, kind):
    """The number of queries does not grow with the rows shown (a section's lead is joined)."""
    lead = make_user("lead", "supervisor")

    def make(start, stop):
        for n in range(start, stop):
            if kind == "section":
                Section.objects.create(code=f"S{n}", name=f"Section {n}", lead=lead)
            elif kind == "specimen-type":
                SpecimenType.objects.create(code=f"T{n}", name=f"Type {n}", coolant="ambient")
            else:
                Unit.objects.create(code=f"U{n}", symbol=f"u{n}")

    make(0, 3)
    client.force_login(keeper)
    url = reverse(f"catalog:{kind}-list")
    client.get(url, {"per_page": 50})  # the page size is saved once
    with CaptureQueriesContext(connection) as few:
        assert client.get(url, {"per_page": 50}).status_code == 200
    make(3, 60)
    with CaptureQueriesContext(connection) as many:
        response = client.get(url, {"per_page": 50})
    assert len(response.context["page_obj"]) == 50
    assert len(many) == len(few)
