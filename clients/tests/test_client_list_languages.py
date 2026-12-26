"""The staff Client organizations list in the person's language (core.language): its columns, types,
states, action and filters, the one billing adds included, are translated, while records stay as
the laboratory entered them. An organization's own page and form are still in English."""

import re

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from clients.forms import ClientFilter
from clients.models import Client, OrganizationType
from clients.wording import TYPE_NAMES
from core.vocabulary import US_STATES

pytest_plugins = ["accessions.tests.language_fixtures"]

URL = reverse("clients:client-list")
STATES = {name for _code, name in US_STATES}
# Written the same in these languages.
SAME = {"Status": {"id"}, "Contacts": {"fr"}, "Active": {"fr"}, "Inactive": {"fr"}}


def test_every_type_has_the_models_own_name_in_english():
    assert list(TYPE_NAMES) == list(OrganizationType)  # the filter lists them in this order
    assert all(str(TYPE_NAMES[choice]) == choice.label for choice in OrganizationType)


@pytest.mark.parametrize("code", CHOSEN)
def test_every_filter_is_worded_in_every_language(code):
    """A filter added without marking its words, by this app or another, would stay in English."""
    marked = []
    for field in ClientFilter.base_fields.values():
        marked += [field.label, field.help_text]
        marked += [label for _value, label in getattr(field, "choices", ())]
    assert "ready_charges" in ClientFilter.base_fields and len(marked) > len(STATES) + 25
    for word in filter(None, marked):
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        if english in STATES:  # a state is a name, as in the organization's address
            assert own == english
        else:
            assert own != english or code in SAME.get(english, ()), f"{code}: {english!r}"


@pytest.mark.parametrize("code", CHOSEN)
def test_a_status_and_a_state_never_share_a_heading(code):
    """Spanish and Portuguese use one word for both; the two columns stand side by side."""
    assert in_words(code, "Status") != in_words(code, "State", "address")
    every, state = (
        in_words(code, "All statuses", "organization status"),
        in_words(code, "Any state", "address"),
    )
    assert every != state


@pytest.mark.django_db
def test_the_list_is_in_the_persons_language_with_records_as_entered(make_user, seeded, read_in):
    """Every text of the English page either changes or is a record. The rows are the same."""
    reader = make_user("list-words", "admin")  # the action, and every filter
    address = {"per_page": 100, "sort": "-organization_type"}
    english = read_in("en", reader).get(URL, address)
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    spanish = read_in("es", reader).get(URL, address)
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    assert "<title>Organizaciones cliente · " in spanish.content.decode()
    fields = ("name", "account_number", "email", "phone", "city", "state")
    records = STATES.union(*Client.objects.values_list(*fields))
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    rows = [client.pk for client in english.context["page_obj"]]
    assert rows and rows == [client.pk for client in spanish.context["page_obj"]]


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_a_row_names_its_type_parent_and_status(make_user, clinic, read_in, code):
    Client.objects.filter(pk=clinic.pk).update(organization_type="mixed_practice")
    Client.objects.create(
        name="Example Closed Barn", organization_type="producer", parent=clinic, is_active=False
    )
    page = read_in(code, make_user("list-row", "technologist")).get(URL)
    body = main_part(page)[1]
    clinic_row, barn_row = re.findall(r"<tr>.*?</tr>", body[body.index("<tbody>") :], re.S)
    for row, kind, status in (
        (clinic_row, "Mixed or large-animal practice", "Active"),
        (barn_row, "Producer, farm or ranch", "Inactive"),
    ):
        for text, context in ((kind, "organization type"), (status, "organization status")):
            own = in_words(code, text, context)
            assert (own == text) is (code == "en" or code in SAME.get(text, ())), text
            assert own in texts(row)
    part_of = in_words(code, "Part of <bdi>%(name)s</bdi>") % {"name": "Example Clinic"}
    assert part_of in barn_row and "Example Clinic" in part_of
    assert (part_of == "Part of <bdi>Example Clinic</bdi>") is (code == "en")
    for text, context in (("City", "address"), ("State", "address"), ("Account code", None)):
        assert f'data-vr-col-label="{in_words(code, text, context)}"' in body
    noun = in_words(code, "organizations", "list noun")
    assert noun in shown(body[body.index("vr-pagination") :])


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_refused_and_unmatched_states_and_the_action(make_user, read_in, code):
    manager = make_user("list-states", "client_services")
    client = read_in(code, manager)
    refusal = (
        "Correct the highlighted filter above. No organizations are hidden by an invalid filter."
    )
    for query, wanted in (
        (
            {},
            (
                "No client organizations yet",
                "Add the organizations your laboratory serves, then their contacts and portal "
                "accounts.",
                "New organization",
            ),
        ),
        ({"q": "nothing"}, ("No organizations match these filters",)),
        ({"q": "x" * 201}, (refusal,)),
        ({"state": "ZZ"}, (refusal,)),
    ):
        body = main_part(client.get(URL, query))[1]
        for text in wanted:
            own = in_words(code, text)
            assert own != text and own in shown(body), (query, text)
    searched = "Organization, account code, email, phone or city"
    assert in_words(code, searched) != searched
    assert f'placeholder="{in_words(code, searched)}"' in body

    # The chips name the filter and what was chosen.
    chips = shown(
        main_part(client.get(URL, {"active": "no", "organization_type": "agency"}))[1].split(
            'class="vr-chips"'
        )[1]
    )
    for text, context in (
        ("Organization type", None),
        ("Government agency", "organization type"),
        ("Inactive", "organization status"),
    ):
        assert in_words(code, text, context) in chips

    # Someone who may not add organizations is not offered it, in any language.
    page = read_in(code, make_user("list-reader", "technologist")).get(URL)
    assert reverse("clients:client-create") not in main_part(page)[1]


@pytest.mark.django_db
def test_the_billing_filter_keeps_its_readers(make_user, clinic, read_in):
    billing = read_in("fr", make_user("list-billing", "billing")).get(URL, {"ready_charges": "yes"})
    assert "Avec des frais prêts" in shown(main_part(billing)[1].split('class="vr-chips"')[1])
    other = read_in("fr", make_user("list-other", "technologist")).get(URL)
    assert "ready_charges" not in other.context["filter_form"].fields
    assert "Frais prêts" not in shown(main_part(other)[1])


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(make_user, clinic, read_in):
    Client.objects.filter(pk=clinic.pk).update(phone="(555) 010-0100", name="Clinic <2> (East)")
    page = read_in("ar", make_user("list-rtl", "technologist")).get(URL)
    tag, body = main_part(page)
    assert 'lang="ar"' in tag
    assert "<bdi>Clinic &lt;2&gt; (East)</bdi></a>" in body
    assert '<td class="vr-id">EXCLIN</td>' in body
    assert '<span class="vr-id-text">(555) 010-0100</span>' in body
    assert "<bdi>frontdesk@clinic.example.invalid</bdi></a>" in body
    assert "<td><bdi>Exampleville</bdi></td>" in body and "<td><bdi>NY</bdi></td>" in body


@pytest.mark.django_db
def test_the_pages_beside_the_list_are_still_in_english(make_user, clinic, read_in):
    Client.objects.filter(pk=clinic.pk).update(organization_type="agency")
    client = read_in("fr", make_user("list-detail", "client_services"))
    for name, args, words in (
        ("client-detail", [clinic.pk], {"Government agency", "Active"}),
        ("client-create", [], {"Organization type", "Government agency"}),
    ):
        page = client.get(reverse(f"clients:{name}", args=args))
        assert 'lang="en"' in main_part(page)[0], name
        assert words <= texts(main_part(page)[1]), name
