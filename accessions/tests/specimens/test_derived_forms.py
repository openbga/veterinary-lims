"""Normal and dialog routes, signed choices, session recovery and snapshot consistency."""

import pytest
from django.core import signing
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen, correct_derived_specimen
from accessions.derived_forms import SHOWN_SALT
from accessions.specimen_forms import SHOWN_STALE
from accessions.specimen_models import DerivedKind, Specimen
from accessions.specimens import SPECIMEN_CHANGED, correct_specimen
from accessions.tests.conftest import READERS
from catalog.models import SpecimenType
from catalog.services import update_specimen_type

from .conftest import CORRECTORS, RECORDERS
from .test_verify_recovery import RecordForm, recover
from .test_verify_render_snapshots import get_during_change, input_value, option_label

pytestmark = pytest.mark.django_db
DIALOG = {"HTTP_X_VR_FORM": "1", "HTTP_HX_REQUEST": "true"}


@pytest.fixture
def parent(add):
    return add(decision="accepted")


@pytest.fixture
def child(cs, parent, edta):
    return add_derived_specimen(
        actor=cs,
        parent_id=parent.pk,
        expected_revision=parent.revision,
        specimen_type=edta.pk,
        type_shown=edta.name,
        kind=DerivedKind.ALIQUOT,
        made_on=laboratory_today(),
    )


def form_values(client, url):
    response = client.get(url)
    assert response.status_code == 200
    return RecordForm(response.content.decode()).values


def values(edta):
    return {
        "kind": DerivedKind.BLOCK.value,
        "specimen_type": str(edta.pk),
        "made_on": laboratory_today().isoformat(),
    }


@pytest.mark.parametrize("role", READERS)
def test_roles_on_both_form_surfaces(client, make_user, role, parent, child):
    client.force_login(make_user(f"form-{role}", role))
    for page, pk, permitted in [("add", parent.pk, RECORDERS), ("correct", child.pk, CORRECTORS)]:
        url = reverse(f"accessions:derived-{page}", args=[pk])
        for headers in ({}, DIALOG):
            assert client.get(url, **headers).status_code == (200 if role in permitted else 403)
            if role not in permitted:
                assert client.post(url, {}, **headers).status_code == 403


def test_signed_out_portal_and_unassigned_readers(client, make_user, parent, child, clinic, other):
    urls = [
        reverse("accessions:derived-add", args=[parent.pk]),
        reverse("accessions:derived-correct", args=[child.pk]),
    ]
    for url in urls:
        assert reverse("account_login") in client.get(url).url
        assert reverse("account_login") in client.post(url, {}).url
    for user in (
        make_user("no-role", is_staff=True, is_superuser=True),
        make_user("submitter-reader", client=clinic),
        make_user("other-reader", client=other),
    ):
        client.force_login(user)
        for url in urls:
            for headers in ({}, DIALOG):
                assert client.get(url, **headers).status_code == 403
                assert client.post(url, {}, **headers).status_code == 403


def test_record_correct_and_repeat_with_a_reason(client, cs, parent, edta):
    client.force_login(cs)
    url = reverse("accessions:derived-add", args=[parent.pk])
    response = client.post(url, form_values(client, url) | values(edta))
    child = parent.children.get()
    assert response.url == reverse("accessions:specimen-detail", args=[child.pk])
    url = reverse("accessions:derived-correct", args=[child.pk])
    posted = form_values(client, url) | {"kind": "slide"}
    assert "reason" in client.post(url, posted).context["form"].errors
    response = client.post(url, posted | {"reason": "Checked the preparation record."})
    assert response.url == reverse("accessions:specimen-detail", args=[child.pk])
    child.refresh_from_db()
    assert child.kind == "slide" and child.revision == 2
    unchanged = client.post(url, form_values(client, url) | {"reason": "Checked again."})
    assert unchanged.context["form"].non_field_errors()


@pytest.mark.parametrize("headers", [{}, DIALOG])
def test_stale_correction_shows_current_values_beside_the_kept_form(
    client, cs, child, edta, serum, headers
):
    client.force_login(cs)
    url = reverse("accessions:derived-correct", args=[child.pk])
    draft = form_values(client, url) | values(edta) | {"reason": "Checked the preparation."}
    current = correct_derived_specimen(
        actor=cs,
        specimen_id=child.pk,
        parent_revision=child.parent.revision,
        expected_revision=child.revision,
        specimen_type=serum.pk,
        type_shown=serum.name,
        kind=DerivedKind.SLIDE,
        made_on=child.made_on,
        reason="Verified the slide.",
    )
    refused = client.post(url, draft, **headers)
    page = refused.content.decode()
    assert SPECIMEN_CHANGED in page
    summary = page.split("Current specimen details", 1)[1].split("</dl>", 1)[0]
    for value in (current.display_code, serum.name, "Slide", current.made_on.isoformat()):
        assert value in summary
    again = RecordForm(page).values
    assert again["expected_revision"] == str(current.revision)
    for key in ("kind", "specimen_type", "made_on", "reason"):
        assert again[key] == draft[key]
    assert client.post(url, again).status_code == 302
    child.refresh_from_db()
    assert child.kind == "block" and child.specimen_type_id == edta.pk


def test_wrong_record_tampered_claim_and_malformed_post_keep_input(client, cs, parent, add, edta):
    client.force_login(cs)
    url = reverse("accessions:derived-add", args=[parent.pk])
    other = reverse("accessions:derived-add", args=[add(decision="accepted").pk])
    posted = form_values(client, url) | values(edta)
    for target, changed in (
        (other, {}),
        (url, {"shown": "altered"}),
        (url, {"specimen_type": "Ⅷ"}),
    ):
        result = client.post(target, posted | changed)
        assert result.status_code == 200 and result.context["form"].errors
        assert RecordForm(result.content.decode()).values["kind"] == "block"
    assert not Specimen.objects.filter(parent__isnull=False).exists()


def test_received_and_derived_forms_only_open_for_their_record(client, cs, parent, child):
    client.force_login(cs)
    for method in (client.get, client.post):
        for route, record in [
            ("specimen-decide", child),
            ("specimen-correct", child),
            ("derived-correct", parent),
        ]:
            assert method(reverse(f"accessions:{route}", args=[record.pk])).status_code == 404


@pytest.mark.parametrize("page", ["add", "correct"])
def test_recovery_uses_the_revision_at_typing(client, cs, sup, parent, child, edta, page):
    url = reverse(f"accessions:derived-{page}", args=[parent.pk if page == "add" else child.pk])
    edits = values(edta)
    if page == "correct":
        edits["reason"] = "Verified the preparation record."

    def intervene():
        if page == "add":
            correct_specimen(
                actor=sup,
                specimen_id=parent.pk,
                expected_revision=parent.revision,
                reason="Recounted the tubes.",
                containers=2,
            )
        else:
            correct_derived_specimen(
                actor=sup,
                specimen_id=child.pk,
                parent_revision=parent.revision,
                expected_revision=child.revision,
                reason="Verified the material.",
                specimen_type=edta.pk,
                type_shown=edta.name,
                kind=DerivedKind.SLIDE,
                made_on=child.made_on,
            )

    recovered = recover(client, cs, url, edits, intervene)
    assert {key: recovered[key] for key in edits} == edits
    result = client.post(url, recovered)
    assert SHOWN_STALE in result.content.decode()
    assert RecordForm(result.content.decode()).values["kind"] == "block"
    child.refresh_from_db()
    assert parent.children.count() == 1
    assert child.kind == ("slide" if page == "correct" else "aliquot")


@pytest.mark.parametrize("page", ["add", "correct"])
def test_recovered_type_must_still_have_its_original_meaning(
    client, cs, sup, parent, child, edta, page
):
    url = reverse(f"accessions:derived-{page}", args=[parent.pk if page == "add" else child.pk])
    edits = values(edta)
    if page == "correct":
        edits["reason"] = "Verified the material."

    def change():
        update_specimen_type(
            actor=sup,
            specimen_type_id=edta.pk,
            expected_revision=edta.revision,
            reason="Use the revised name.",
            name="Prepared specimen",
        )

    recovered = recover(client, cs, url, edits, change)
    assert recovered["specimen_type"] == ""
    assert recovered["kind"] == edits["kind"] and recovered["made_on"] == edits["made_on"]
    assert "specimen_type" in client.post(url, recovered).context["form"].errors


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("page", ["add", "correct"])
def test_concurrent_type_rename_pairs_label_and_claim_in_one_snapshot(
    client, cs, sup, parent, child, edta, page
):
    client.force_login(cs)
    url = reverse(f"accessions:derived-{page}", args=[parent.pk if page == "add" else child.pk])

    def change():
        update_specimen_type(
            actor=sup,
            specimen_type_id=edta.pk,
            expected_revision=edta.revision,
            reason="Review the terminology.",
            name="Revised wording",
        )

    html = get_during_change(client, url, SpecimenType, change)
    claim = signing.loads(input_value(html, "shown"), salt=SHOWN_SALT)
    assert option_label(html, "specimen_type", edta.pk) == claim["types"][str(edta.pk)] == edta.name
    posted = RecordForm(html).values | values(edta)
    if page == "correct":
        posted["reason"] = "Checked the preparation record."
    result = client.post(url, posted)
    assert result.status_code == 200 and result.context["form"].errors
    assert "Revised wording" in result.content.decode()
    assert parent.children.count() == 1 and parent.children.first().kind == DerivedKind.ALIQUOT


@pytest.mark.django_db(transaction=True)
def test_record_values_and_type_offer_belong_to_one_render_reading(
    client, cs, sup, parent, child, edta
):
    client.force_login(cs)
    url = reverse("accessions:derived-correct", args=[child.pk])

    def change_both():
        # The sibling connection commits the correction and rename together after the view
        # reads the specimen, before it reads the type picker.
        correct_derived_specimen(
            actor=sup,
            specimen_id=child.pk,
            expected_revision=child.revision,
            parent_revision=parent.revision,
            reason="Check the preparation kind.",
            kind=DerivedKind.SLIDE,
            made_on=child.made_on,
            specimen_type=edta.pk,
            type_shown=edta.name,
        )
        update_specimen_type(
            actor=sup,
            specimen_type_id=edta.pk,
            expected_revision=edta.revision,
            reason="Use the new name.",
            name="Revised material name",
        )

    html = get_during_change(client, url, Specimen, change_both)
    claim = signing.loads(input_value(html, "shown"), salt=SHOWN_SALT)
    posted = RecordForm(html).values
    assert posted["kind"] == "aliquot"
    assert int(posted["expected_revision"]) == claim["revision"] == child.revision
    assert option_label(html, "specimen_type", edta.pk) == claim["types"][str(edta.pk)] == edta.name
    result = client.post(url, posted | {"kind": "cassette", "reason": "Checked the entry."})
    child.refresh_from_db()
    assert result.status_code == 200 and result.context["form"].errors
    assert child.kind == DerivedKind.SLIDE


def test_refused_save_displays_the_type_retired_while_typing(client, cs, sup, parent, edta):
    client.force_login(cs)
    url = reverse("accessions:derived-add", args=[parent.pk])
    posted = form_values(client, url) | values(edta)
    update_specimen_type(
        actor=sup,
        specimen_type_id=edta.pk,
        expected_revision=edta.revision,
        reason="Retired the local description.",
        is_active=False,
    )
    result = client.post(url, posted)
    html = result.content.decode()
    assert result.status_code == 200 and "specimen_type" in result.context["form"].errors
    assert option_label(html, "specimen_type", edta.pk) == f"{edta.name} (retired)"
    fields = RecordForm(html).values
    assert all(fields[key] == value for key, value in values(edta).items())
    assert not parent.children.exists()
