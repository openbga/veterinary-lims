"""The collection premises of an accession that has derived specimens: its page shows the
premises and every derived specimen, correcting the premises (through the service and through the
signed form) leaves the derived specimens as they were, and a corrected receipt or collection date
meets the dates the specimens were made.

Every number here is invented (built with demonstration_number from a base starting ZZ)."""

import datetime

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date, laboratory_today
from accessions.derived import add_derived_specimen
from accessions.services import CANCELLED, cancel_accession, correct_accession
from accessions.specimen_models import DerivedKind, Specimen
from accessions.specimens import add_specimen
from clients.premises import demonstration_number
from core.models import AuditEvent

from .test_premises import LID, LID_2, PIN, PIN_2, claim_of, correction_data, premises_site, shown
from .test_views import text

pytest_plugins = ["accessions.tests.order_fixtures"]

pytestmark = pytest.mark.django_db


@pytest.fixture
def north(clinic):
    return premises_site(
        clinic, "North barn", code="NORTH", premises_number=PIN, location_identifier=LID
    )


@pytest.fixture
def east(clinic):
    return premises_site(
        clinic,
        "East barn",
        code="EAST",
        premises_number=demonstration_number("ZZ4321"),
        location_identifier=LID_2,
    )


@pytest.fixture
def south(farm):
    return premises_site(
        farm, "South pasture", code="SOUTH", premises_number=PIN_2, location_identifier=LID_2
    )


@pytest.fixture
def accession(receive, rex, north):
    """An accession received with the clinic's own premises."""
    return receive(animals=[rex.pk], collection_premises=north.pk, premises_shown=shown(north))


@pytest.fixture
def derive(cs, serum):
    def make(parent, kind=DerivedKind.ALIQUOT):
        parent.refresh_from_db()
        return add_derived_specimen(
            actor=cs,
            parent_id=parent.pk,
            expected_revision=parent.revision,
            kind=kind,
            made_on=laboratory_today(),
            specimen_type=serum,
            type_shown=serum.name,
        )

    return make


@pytest.fixture
def family(accession, add, derive):
    """Two received specimens, the first with a child and a grandchild, the second with a child."""
    first = add(decision="accepted")
    second = add(decision="accepted")
    child = derive(first)
    grandchild = derive(child, DerivedKind.SLIDE)
    other_child = derive(second, DerivedKind.EXTRACT)
    return [first, child, grandchild, second, other_child]


@pytest.fixture
def signed_in(client, cs):
    client.force_login(cs)
    return client


def kept(specimens):
    """What the derived specimens hold, to show a change to the accession left them alone."""
    return list(
        Specimen.objects.filter(pk__in=[s.pk for s in specimens])
        .order_by("pk")
        .values(
            "pk",
            "code",
            "parent_id",
            "kind",
            "made_on",
            "collected_on",
            "specimen_type_id",
            "subject_id",
            "revision",
            "is_demonstration",
        )
    )


def specimen_events(specimens):
    return AuditEvent.objects.filter(
        object_type="accessions.specimen", object_id__in=[str(s.pk) for s in specimens]
    ).count()


# --- The accession's page ----------------------------------------------------------------------


def test_the_accession_page_shows_the_premises_and_every_derived_specimen(
    signed_in, accession, family, north
):
    response = signed_in.get(reverse("accessions:detail", args=[accession.pk]))
    assert response.status_code == 200
    page = text(response)
    premises = response.context["premises"]
    assert premises.site_name == "North barn" and premises.premises_number == PIN
    assert "North barn" in page and PIN in page and LID in page
    # The Specimens panel lists the received specimens each followed by what was made from it.
    first, child, grandchild, second, other_child = family
    assert [row.specimen for row in response.context["specimens"]] == [
        first,
        child,
        grandchild,
        second,
        other_child,
    ]
    for specimen in family:
        assert f'href="{reverse("accessions:specimen-detail", args=[specimen.pk])}"' in page
        assert specimen.code in page
    assert f"{DerivedKind.SLIDE.label} from {child.display_code}" in page
    assert f"{DerivedKind.EXTRACT.label} from {second.display_code}" in page
    assert 'id="specimens-heading"' in page


def test_a_demonstration_family_is_labelled_in_the_panel_beside_the_premises(
    signed_in, accession, cs, serum, derive
):
    root = add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=accession.subjects.get().pk,
        specimen_type=serum.pk,
        type_shown=serum.name,
        coolant_state="cold",
        decision="accepted",
        is_demonstration=True,
    )
    child = derive(root)
    page = text(signed_in.get(reverse("accessions:detail", args=[accession.pk])))
    assert child.display_code in page and "(demonstration)" in page
    assert "North barn" in page


# --- Correcting the premises -----------------------------------------------------------------


def test_correcting_the_premises_through_the_service_leaves_the_derived_specimens_alone(
    cs, accession, family, north, east, clinic
):
    derived = [s for s in family if s.parent_id is not None]
    before, events = kept(family), specimen_events(family)
    accession.refresh_from_db()
    changed = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Wrong barn",
        collection_premises=east.pk,
        premises_shown=shown(east),
    )
    assert changed.collection_premises_id == east.pk and changed.revision == 2
    cleared = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=changed.revision,
        reason="No premises after all",
        collection_premises=None,
    )
    assert cleared.collection_premises_id is None and cleared.revision == 3
    assert kept(family) == before
    assert specimen_events(family) == events
    assert Specimen.objects.filter(accession=accession, parent__isnull=False).count() == len(
        derived
    )
    corrections = AuditEvent.objects.filter(
        action="accession.corrected", object_id=str(accession.pk)
    )
    assert corrections.count() == 2


def test_correcting_the_premises_through_the_form_keeps_every_derived_specimen_listed(
    signed_in, accession, family, east
):
    before = kept(family)
    url = reverse("accessions:correct", args=[accession.pk])
    claim = claim_of(signed_in.get(url))
    response = signed_in.post(
        url,
        correction_data(accession, collection_premises=east.pk, premises_claim=claim),
        follow=True,
    )
    assert response.redirect_chain[-1][0] == reverse("accessions:detail", args=[accession.pk])
    accession.refresh_from_db()
    assert accession.collection_premises_id == east.pk and accession.revision == 2
    page = text(response)
    assert "East barn" in page
    assert [row.specimen for row in response.context["specimens"]] == family
    for specimen in family:
        assert specimen.code in page
    assert kept(family) == before
    assert response.context["history"][-1]["changes"] == [
        (
            "Collection premises",
            "North barn — Example Clinic (EXCLIN)",
            "East barn — Example Clinic (EXCLIN)",
        )
    ]


def test_an_accession_cancelled_after_its_specimens_were_derived_keeps_both_on_its_page(
    signed_in, cs, accession, family, north, east
):
    accession.refresh_from_db()
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Entered twice",
    )
    accession.refresh_from_db()
    with pytest.raises(ValidationError) as caught:
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Late",
            collection_premises=east.pk,
            premises_shown=shown(east),
        )
    assert CANCELLED in caught.value.messages
    response = signed_in.get(reverse("accessions:detail", args=[accession.pk]))
    page = text(response)
    assert "North barn" in page and "Cancelled" in page
    assert [row.specimen for row in response.context["specimens"]] == family


# --- The accession's dates against the dates specimens were made --------------------------------


@pytest.fixture
def earlier(cs, receive, rex, add, north):
    """An accession received two days ago with its premises, a received specimen and a specimen
    made from it yesterday."""
    moment = timezone.now() - datetime.timedelta(days=2)
    record = receive(
        animals=[rex.pk],
        received_at=moment,
        collected_on=laboratory_date(moment),
        collection_premises=north.pk,
        premises_shown=shown(north),
    )
    root = add(accession_id=record.pk, subject=record.subjects.get().pk, decision="accepted")
    parent = Specimen.objects.get(pk=root.pk)
    made = add_derived_specimen(
        actor=cs,
        parent_id=parent.pk,
        expected_revision=parent.revision,
        kind=DerivedKind.ALIQUOT,
        made_on=laboratory_today() - datetime.timedelta(days=1),
        specimen_type=parent.specimen_type,
        type_shown=parent.specimen_type.name,
    )
    return record, root, made


def test_a_receipt_day_after_the_day_a_specimen_was_made_is_refused_naming_it(cs, earlier):
    record, root, made = earlier
    before = kept([root, made])
    with pytest.raises(ValidationError) as caught:
        correct_accession(
            actor=cs,
            accession_id=record.pk,
            expected_revision=record.revision,
            reason="Wrong day",
            received_at=timezone.now().replace(second=0, microsecond=0),
        )
    assert list(caught.value.message_dict) == ["received_at"]
    message = caught.value.message_dict["received_at"][0]
    assert made.display_code in message and str(made.made_on) in message
    record.refresh_from_db()
    assert record.revision == 1 and kept([root, made]) == before


def test_a_corrected_collection_date_leaves_a_derived_specimen_without_one(signed_in, cs, earlier):
    record, root, made = earlier
    before = kept([root, made])
    corrected = correct_accession(
        actor=cs,
        accession_id=record.pk,
        expected_revision=record.revision,
        reason="Collected the day before",
        collected_on=record.collected_on - datetime.timedelta(days=1),
    )
    assert corrected.revision == 2
    assert kept([root, made]) == before
    assert Specimen.objects.get(pk=made.pk).collected_on is None
    page = text(signed_in.get(reverse("accessions:detail", args=[record.pk])))
    assert made.code in page and "North barn" in page
    # The derived specimen's own page still opens, naming its source.
    detail = signed_in.get(reverse("accessions:specimen-detail", args=[made.pk]))
    assert detail.status_code == 200 and root.code in text(detail)
