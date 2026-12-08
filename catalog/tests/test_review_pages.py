"""Independent review of sections, specimen types and units (candidate b113872): a unit's symbol
kept exact from the form to the history, HTML escaping wherever a name, symbol, lead or reason is
drawn, the list pages' search, filters and query count, and the selectors.

Synthetic data only. Each test states what it tries.
"""

import html

import pytest
from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import User
from catalog.models import Section, SpecimenType, Unit
from catalog.selectors import lead_candidates, offered_sections, offered_units
from catalog.services import LEAD_REFUSED, update_section, update_specimen_type, update_unit
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def text(response):
    return response.content.decode()


# A unit's symbol, exactly ------------------------------------------------------------------------


def test_a_symbol_is_kept_exactly_from_the_form_to_the_history(client, keeper):
    client.force_login(keeper)
    create = reverse("catalog:unit-create")
    made = {}
    for code, typed, stored in (
        ("E9-L", " ×10⁹/L ", "×10⁹/L"),  # surrounding spaces only are dropped
        ("UG-SIGN", "µg", "µg"),  # MICRO SIGN U+00B5
        ("UG-MU", "μg", "μg"),  # GREEK SMALL LETTER MU U+03BC
        ("MG", "mg", "mg"),
        ("MEGAG", "Mg", "Mg"),
        ("CELLS", "cells/µL", "cells/µL"),
    ):
        response = client.post(create, {"code": code, "symbol": typed})
        assert response.status_code == 302, text(response)[:500]
        unit = Unit.objects.get(code=code)
        assert unit.symbol == stored
        made[code] = unit
        event = AuditEvent.objects.get(action="unit.created", object_id=str(unit.pk))
        assert event.after["symbol"] == stored
    # A symbol taken exactly as stored is refused, and the form keeps what was typed.
    response = client.post(create, {"code": "MG2", "symbol": "mg"})
    assert response.status_code == 200
    assert "Another unit already has this symbol." in text(response)
    assert 'value="mg"' in text(response)
    # A change of case only is a change, recorded exactly.
    mega = made["MEGAG"]
    edit = reverse("catalog:unit-edit", args=[mega.pk])
    response = client.post(
        edit,
        {
            "expected_revision": 1,
            "reason": "Typed in capitals",
            "is_active": "on",
            "symbol": "MG",
            "ucum_code": "",
            "description": "",
        },
    )
    assert response.status_code == 302, text(response)[:500]
    event = AuditEvent.objects.get(action="unit.updated")
    assert (event.before["symbol"], event.after["symbol"]) == ("Mg", "MG")
    detail = text(client.get(reverse("catalog:unit-detail", args=[mega.pk])))
    assert ">MG<" in detail or "MG" in detail
    page = text(client.get(reverse("catalog:unit-list"), {"per_page": 50}))
    for stored in ("×10⁹/L", "µg", "μg", "mg", "MG", "cells/µL"):
        assert stored in page
    # µ and μ were stored as two different characters.
    assert {u.symbol for u in Unit.objects.filter(code__startswith="UG-")} == {"µg", "μg"}


MARKUP = '<img src=x onerror="alert(1)">'


def test_names_symbols_leads_and_reasons_are_escaped_on_every_page(client, make_user):
    keeper = make_user("keeper", "supervisor", first_name="<u>Kim</u>", last_name=MARKUP)
    client.force_login(keeper)
    pages = []
    for kind, data in (
        ("section", {"code": "XSS", "name": f"Sec {MARKUP}", "lead": keeper.pk}),
        (
            "specimen-type",
            {"code": "XSS", "name": f"Type {MARKUP}", "container": MARKUP, "coolant": "ambient"},
        ),
        ("unit", {"code": "XSS", "symbol": MARKUP, "description": MARKUP}),
    ):
        response = client.post(reverse(f"catalog:{kind}-create"), data, follow=True)
        assert response.status_code == 200
        pages.append(text(response))  # the record page, with the "added" message
    for kind, model in (("section", Section), ("specimen-type", SpecimenType), ("unit", Unit)):
        obj = model.objects.get(code="XSS")
        edit = reverse(f"catalog:{kind}-edit", args=[obj.pk])
        form = client.get(edit)
        pages.append(text(form))
        posted = dict(form.context["form"].initial)
        posted = {
            k: ("" if v is None else v.pk if hasattr(v, "pk") else v)
            for k, v in posted.items()
            if k in form.context["form"].fields
        }
        posted |= {"reason": f"Because {MARKUP}", "expected_revision": obj.revision}
        posted["is_active"] = ""  # retire it
        if not posted.get("divisible"):
            posted.pop("divisible", None)
        response = client.post(edit, posted, follow=True)
        assert response.status_code == 200, kind
        pages.append(text(response))
        # A refused form (stale revision) shows the typed values back.
        posted["expected_revision"] = 1
        pages.append(text(client.post(edit, posted)))
        pages.append(text(client.get(reverse(f"catalog:{kind}-list"), {"active": "all"})))
        pages.append(text(client.get(reverse(f"catalog:{kind}-list"), {"q": "<img"})))
    for page in pages:
        assert MARKUP not in page
        assert "<u>Kim</u>" not in page
    joined = "".join(pages)
    assert html.escape(MARKUP, quote=True).replace("&#x27;", "&#39;") in joined or (
        "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in joined
    )
    assert "Because &lt;img" in joined  # the reason, in the history


# Lists ------------------------------------------------------------------------------------------


def test_a_search_by_a_lead_holding_two_roles_lists_each_section_once(client, keeper, make_user):
    both = make_user("both", "supervisor", "admin", first_name="Robin", last_name="Hound")
    for n in range(3):
        Section.objects.create(code=f"S{n}", name=f"Section {n}", lead=both)
    Section.objects.create(code="OTHER", name="Other")
    client.force_login(keeper)
    for sort in ("name", "-name", "code", "lead", "-lead", "is_active"):
        response = client.get(reverse("catalog:section-list"), {"q": "hound", "sort": sort})
        page = response.context["page_obj"]
        assert sorted(s.code for s in page) == ["S0", "S1", "S2"], sort
        assert page.paginator.count == 3


@pytest.mark.parametrize(
    ("kind", "params"),
    [
        ("section", {"active": "maybe"}),
        ("specimen-type", {"coolant": "wet_ice"}),
        ("specimen-type", {"coolant": "ambient", "active": "x"}),
        ("unit", {"active": "retired"}),
    ],
)
def test_an_invalid_filter_shows_no_rows(client, keeper, serology, serum, mmol, kind, params):
    client.force_login(keeper)
    response = client.get(reverse(f"catalog:{kind}-list"), params)
    assert response.status_code == 200
    assert list(response.context["page_obj"]) == []
    assert response.context["filter_form"].errors


def test_the_section_list_keeps_its_query_count_with_a_different_lead_on_each_row(
    client, keeper, make_user
):
    def make(start, stop):
        for n in range(start, stop):
            lead = make_user(f"lead-{n}", "supervisor", first_name=f"L{n}")
            Section.objects.create(code=f"S{n}", name=f"Section {n}", lead=lead)

    make(0, 3)
    client.force_login(keeper)
    url = reverse("catalog:section-list")
    client.get(url, {"per_page": 50})
    with CaptureQueriesContext(connection) as few:
        client.get(url, {"per_page": 50, "q": "section"})
    make(3, 55)
    with CaptureQueriesContext(connection) as many:
        response = client.get(url, {"per_page": 50, "q": "section"})
    assert len(response.context["page_obj"]) == 50
    assert len(many) == len(few)


# Selectors and the lead kept ---------------------------------------------------------------------


def test_lead_candidates_keep_a_current_lead_with_no_role_at_all_and_list_each_once(make_user):
    both = make_user("both", "supervisor", "admin")
    bare = make_user("bare")  # no group at all
    assert list(lead_candidates()).count(both) == 1
    assert bare not in lead_candidates()
    assert set(lead_candidates(current=bare)) == {both, bare}
    assert set(lead_candidates(current=bare.pk)) == {both, bare}


def test_offered_lists_do_not_repeat_an_active_current_value(serology, mmol):
    assert list(offered_sections(current=serology)) == [serology]
    assert list(offered_units(current=mmol.pk)) == [mmol]


def test_a_section_whose_lead_lost_every_role_and_was_deactivated_still_saves_via_the_form(
    client, keeper, make_user, serology
):
    lead = make_user("lead", "supervisor", first_name="Lee")
    update_section(
        actor=keeper, section_id=serology.pk, expected_revision=1, reason="Lead", lead=lead
    )
    lead.groups.clear()
    lead.is_active = False
    lead.save()
    client.force_login(keeper)
    edit = reverse("catalog:section-edit", args=[serology.pk])
    form = client.get(edit)
    assert "Lee" in text(form)
    response = client.post(
        edit,
        {
            "expected_revision": 2,
            "reason": "Rename",
            "is_active": "on",
            "name": "Serology and immunology",
            "lead": lead.pk,
        },
    )
    assert response.status_code == 302, text(response)[:800]
    serology.refresh_from_db()
    assert (serology.name, serology.lead_id) == ("Serology and immunology", lead.pk)
    detail = text(client.get(reverse("catalog:section-detail", args=[serology.pk])))
    assert "(account inactive)" in detail


def test_a_lead_deactivated_between_the_form_and_the_save_is_refused_on_the_form(
    client, keeper, make_user, serology
):
    lead = make_user("lead", "supervisor", first_name="Lee")
    client.force_login(keeper)
    edit = reverse("catalog:section-edit", args=[serology.pk])
    assert f'value="{lead.pk}"' in text(client.get(edit))
    lead.groups.remove(Group.objects.get(name="supervisor"))
    response = client.post(
        edit,
        {"expected_revision": 1, "reason": "Lead", "is_active": "on", "name": "Serology",
         "lead": lead.pk},
    )  # fmt: skip
    assert response.status_code == 200
    assert response.context["form"].errors.get("lead")
    serology.refresh_from_db()
    assert serology.lead_id is None and serology.revision == 1
    # The service refuses it too, whatever the form offered.
    with pytest.raises(Exception) as refused:
        update_section(
            actor=keeper, section_id=serology.pk, expected_revision=1, reason="x", lead=lead
        )
    assert LEAD_REFUSED in str(refused.value)
    assert User.objects.get(pk=lead.pk).is_active


def test_a_micro_sign_changed_to_a_greek_mu_shows_both_exactly_in_the_history(client, keeper):
    """The history draws the recorded values themselves: the micro sign before, the Greek mu
    after, superscripts and capitals as typed."""
    client.force_login(keeper)
    response = client.post(reverse("catalog:unit-create"), {"code": "K-UL", "symbol": "×10³/µL"})
    assert response.status_code == 302
    unit = Unit.objects.get(code="K-UL")
    response = client.post(
        reverse("catalog:unit-edit", args=[unit.pk]),
        {"expected_revision": 1, "reason": "Greek mu", "is_active": "on",
         "symbol": "×10³/μL", "ucum_code": "10*3/uL", "description": ""},
    )  # fmt: skip
    assert response.status_code == 302, text(response)[:500]
    page = text(client.get(reverse("catalog:unit-detail", args=[unit.pk])))
    history = page[page.index("Unit changed") :]
    assert "×10³/µL" in history and "×10³/μL" in history
    assert "10*3/uL" in history
    event = AuditEvent.objects.get(action="unit.updated")
    assert event.before["symbol"] == "×10³/µL" and event.after["symbol"] == "×10³/μL"


def test_no_lead_contact_details_reach_logs_notices_or_pages(client, keeper, make_user):
    """A section's lead is a staff account: its email address appears in no log record, no
    notice and no catalog page; its audit trace is the account id."""
    import logging

    from jobs.models import Notice

    lead = make_user("lead", "supervisor", first_name="Lee", last_name="Example")
    lead.email = "lee.lead-private@example.invalid"
    lead.save()
    records = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage() + repr(record.args) + repr(record.__dict__))

    handler = Keep(level=logging.DEBUG)
    loggers = [logging.getLogger()] + [
        logging.getLogger(name) for name in list(logging.root.manager.loggerDict)
    ]
    levels = {}
    for logger in loggers:
        levels[logger] = logger.level
        logger.addHandler(handler)
        logger.setLevel(logging.DEBUG)
    try:
        client.force_login(keeper)
        client.post(
            reverse("catalog:section-create"), {"code": "CLIN", "name": "Clin", "lead": lead.pk}
        )
        section = Section.objects.get(code="CLIN")
        client.post(
            reverse("catalog:section-edit", args=[section.pk]),
            {"expected_revision": 1, "reason": "No lead", "is_active": "on", "name": "Clin",
             "lead": ""},
        )  # fmt: skip
        pages = [
            client.get(reverse("catalog:section-list")),
            client.get(reverse("catalog:section-detail", args=[section.pk])),
            client.get(reverse("catalog:section-edit", args=[section.pk])),
            client.get(reverse("catalog:section-create")),
        ]
    finally:
        for logger in loggers:
            logger.removeHandler(handler)
            logger.setLevel(levels[logger])
    section.refresh_from_db()
    assert section.revision == 2 and section.lead_id is None
    assert not any(lead.email in record for record in records)
    assert not Notice.objects.exists()
    for page in pages:
        assert lead.email not in text(page)
    events = AuditEvent.objects.filter(object_type="catalog.section")
    assert lead.email not in repr(list(events.values("before", "after", "reason")))


def test_a_record_page_keeps_its_query_count_as_its_history_grows(client, keeper, make_user):
    """Each history entry names its actor and, for a section, the leads before and after: read in
    a fixed number of queries whatever the number of entries and accounts."""
    section = Section.objects.create(code="SERO", name="Serology")
    actors = [make_user(f"actor-{n}", "supervisor", first_name=f"A{n}") for n in range(12)]
    client.force_login(keeper)
    url = reverse("catalog:section-detail", args=[section.pk])

    def change(n):
        update_section(
            actor=actors[n],
            section_id=section.pk,
            expected_revision=n + 1,
            reason=f"R{n}",
            lead=actors[(n + 1) % len(actors)],
        )

    change(0)
    client.get(url)
    with CaptureQueriesContext(connection) as few:
        assert client.get(url).status_code == 200
    for n in range(1, 11):
        change(n)
    with CaptureQueriesContext(connection) as many:
        response = client.get(url)
    assert response.status_code == 200 and "R10" in text(response) and "A10" in text(response)
    assert len(many) == len(few)


@pytest.mark.parametrize("meanwhile", ["retired", "renamed", "reactivated"])
@pytest.mark.parametrize("kind", ["section", "specimen-type", "unit"])
def test_a_form_drawn_before_another_change_is_refused_and_keeps_the_input(
    client, keeper, make_user, serology, serum, mmol, kind, meanwhile
):
    obj = {"section": serology, "specimen-type": serum, "unit": mmol}[kind]
    other = make_user("other", "supervisor")
    update = {
        "section": lambda **kw: update_section(actor=other, section_id=obj.pk, **kw),
        "specimen-type": lambda **kw: update_specimen_type(
            actor=other, specimen_type_id=obj.pk, **kw
        ),
        "unit": lambda **kw: update_unit(actor=other, unit_id=obj.pk, **kw),
    }[kind]
    if meanwhile == "reactivated":
        update(expected_revision=1, reason="setup", is_active=False)
        obj.refresh_from_db()
    client.force_login(keeper)
    edit = reverse(f"catalog:{kind}-edit", args=[obj.pk])
    form = client.get(edit).context["form"]
    drawn = obj.revision
    change = {
        "retired": {"is_active": False},
        "renamed": {"symbol": "other/L"} if kind == "unit" else {"name": "Other name"},
        "reactivated": {"is_active": True},
    }[meanwhile]
    update(expected_revision=drawn, reason="meanwhile", **change)
    obj.refresh_from_db()
    after = (obj.revision, AuditEvent.objects.count())
    data = {k: form.initial.get(k) for k in form.fields if k in form.initial}
    data = {k: ("" if v is None else v.pk if hasattr(v, "pk") else v) for k, v in data.items()}
    typed = "Typed by me"
    data |= {"reason": "Mine", "expected_revision": drawn}
    data |= {"symbol": typed} if kind == "unit" else {"name": typed}
    if data.get("is_active") is False:
        data.pop("is_active")
    if data.get("divisible") is False:
        data.pop("divisible")
    response = client.post(edit, data)
    assert response.status_code == 200
    assert "changed. Reload and review the current record." in text(response)
    assert typed in text(response)
    obj.refresh_from_db()
    assert (obj.revision, AuditEvent.objects.count()) == after


def test_markup_in_a_changed_value_is_escaped_in_the_history(client, keeper, make_user):
    lead = make_user("lead", "supervisor", first_name="<b>Lead</b>", last_name=MARKUP)
    section = Section.objects.create(code="SERO", name=f"Before {MARKUP}")
    unit = Unit.objects.create(code="U1", symbol="<sup>9</sup>", description=MARKUP)
    update_section(
        actor=keeper, section_id=section.pk, expected_revision=1, reason=MARKUP,
        name=f"After {MARKUP}", lead=lead,
    )  # fmt: skip
    update_unit(
        actor=keeper, unit_id=unit.pk, expected_revision=1, reason=MARKUP,
        symbol="<sub>x</sub>", description=f"New {MARKUP}",
    )  # fmt: skip
    client.force_login(keeper)
    for url in (
        reverse("catalog:section-detail", args=[section.pk]),
        reverse("catalog:unit-detail", args=[unit.pk]),
    ):
        page = text(client.get(url))
        assert MARKUP not in page and "<b>Lead</b>" not in page
        assert "<sup>9</sup>" not in page and "<sub>x</sub>" not in page
    section_page = text(client.get(reverse("catalog:section-detail", args=[section.pk])))
    assert "Before &lt;img" in section_page and "After &lt;img" in section_page
    assert "&lt;b&gt;Lead&lt;/b&gt;" in section_page
    unit_page = text(client.get(reverse("catalog:unit-detail", args=[unit.pk])))
    assert "&lt;sup&gt;9&lt;/sup&gt;" in unit_page and "&lt;sub&gt;x&lt;/sub&gt;" in unit_page


def test_question_q2_a_symbol_of_invisible_characters_is_accepted(client, keeper):
    """Review question Q2, ruled: a symbol must print something. Control and format characters
    (Unicode categories Cc and Cf, such as ZERO WIDTH SPACE U+200B and SOFT HYPHEN U+00AD) are
    refused anywhere in a symbol, alone or inside one, with a message that says what to remove and
    the typed input kept; mg and Mg, and the micro sign and the Greek mu, stay distinct units, and
    superscripts are accepted."""
    client.force_login(keeper)
    url = reverse("catalog:unit-create")
    refused = (
        ("ZW", "\u200b", "U+200B"),
        ("SHY", "\u00ad", "U+00AD"),
        ("MG-ZW", "mg\u200b", "U+200B"),
        ("MID-SHY", "mmol\u00ad/L", "U+00AD"),
        ("TAB", "mg\tL", "U+0009"),
        ("LRM", "\u200emg/L", "U+200E"),
        ("BOTH", "m\u200bg\u00ad", "U+00AD, U+200B"),
    )
    for code, symbol, named in refused:
        response = client.post(url, {"code": code, "symbol": symbol})
        assert response.status_code == 200, code
        body = response.content.decode()
        assert "Remove the characters that do not print from the symbol" in body, code
        assert named in body, code
        assert response.context["form"].data["symbol"] == symbol
    assert not Unit.objects.exists()
    accepted = (
        ("MG", "mg"),
        ("MEGAG", "Mg"),
        ("UG-SIGN", "µg"),
        ("UG-MU", "μg"),
        ("E9-L", "×10⁹/L"),
        ("E3-UL", "×10³/µL"),
    )
    for code, symbol in accepted:
        assert client.post(url, {"code": code, "symbol": symbol}).status_code == 302, code
    assert dict(Unit.objects.values_list("code", "symbol")) == dict(accepted)


def test_the_service_refuses_a_symbol_that_does_not_print(keeper):
    """The rule is the model's, so the service refuses too, whatever page sends the symbol."""
    from django.core.exceptions import ValidationError

    from catalog.services import create_unit, update_unit

    with pytest.raises(ValidationError) as refused:
        create_unit(actor=keeper, code="ZW", symbol="mg\u200b")
    assert "U+200B" in str(refused.value.message_dict["symbol"])
    unit = create_unit(actor=keeper, code="MG", symbol="mg")
    with pytest.raises(ValidationError):
        update_unit(
            actor=keeper, unit_id=unit.pk, expected_revision=1, reason="x", symbol="m\u00adg"
        )
    unit.refresh_from_db()
    assert (unit.symbol, unit.revision) == ("mg", 1)
