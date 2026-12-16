"""Kept typing on the existing forms that this checkout shares with origin/main."""

import pytest
from django import forms
from django.urls import reverse

from accessions.forms import ReceiveForm
from accessions.tests.test_order_views import hidden
from accessions.tests.test_verify_order_recovery import sign_back_in, submit_after_inactivity
from accounts import kept
from accounts.models import KeptDraft
from animals.forms import AnimalForm, SpeciesForm
from catalog.forms import SectionForm, SpecimenTypeForm, UnitForm
from catalog.lab_test_forms import ChoiceListForm
from catalog.lab_test_forms import TestForm as CatalogTestForm
from clients.forms import ClientForm
from clients.models import Client


@pytest.mark.parametrize(
    "form_class",
    [
        ClientForm,
        AnimalForm,
        SpeciesForm,
        SectionForm,
        SpecimenTypeForm,
        UnitForm,
        ChoiceListForm,
        CatalogTestForm,
        ReceiveForm,
    ],
)
def test_existing_form_keeps_the_same_fields_and_control_kinds(form_class, clinic, monkeypatch):
    form = form_class(submitter=clinic) if form_class is ReceiveForm else form_class()

    # Use the exact multi-value registry from before this round on the same form.
    with monkeypatch.context() as original:
        original.setattr(kept, "SEVERAL_WIDGETS", (forms.CheckboxSelectMultiple,))
        original.delitem(kept.FAMILIES, forms.SelectMultiple)
        old_fields = kept.keepable(form)
        old_kinds = kept.controls_of(form)

    names, typed, several = kept.keepable(form)
    assert names and typed
    assert (names, typed, several) == old_fields
    assert kept.controls_of(form) == old_kinds
    if form_class is CatalogTestForm:
        # Official form fields add the required details, kept as ticked like the other lists.
        assert set(several) == {"species", "specimen_types", "required_fields"}
    if form_class is ReceiveForm:
        assert "animals" not in names  # this multiple-choice widget fetches its records remotely


@pytest.mark.django_db(transaction=True)
def test_existing_new_client_form_restores_its_text_after_an_actual_session_limit(client, cs):
    url = reverse("clients:client-create")
    client.force_login(cs)
    original = client.get(url)
    assert original.status_code == 200
    fields = {
        "name": "Synthetic Review Clinic",
        "notes": "Two boxes will arrive on the next courier.",
        "organization_type": "companion_practice",
    }
    token = hidden(original.content.decode(), kept.FIELD)
    login_url = submit_after_inactivity(client, cs, url, {**fields, kept.FIELD: token})
    assert not Client.objects.filter(name=fields["name"]).exists()
    restored = sign_back_in(client, cs, login_url, url)
    assert restored.status_code == 200
    assert "is back in the form" in restored.content.decode()
    for name, value in fields.items():
        assert restored.context["form"][name].value() == value
    assert KeptDraft.objects.get(form="client-new", user=cs).taken_at is not None
