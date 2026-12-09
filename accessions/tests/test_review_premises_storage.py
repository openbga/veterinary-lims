"""Independent PostgreSQL checks with synthetic organizations, sites and accession data."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction

from accessions.models import Accession
from accessions.numbering import format_number
from accessions.services import PREMISES_NOT_OFFERED, cancel_accession
from clients.models import ClientSite
from clients.services import update_site

PIN = "ZZ0001A"
LID = "ZZ1001"
SITE_NUMBER_FIELDS = [
    "kind",
    "premises_number",
    "location_identifier",
    "premises_demo",
    "is_active",
]


def execute(statement, parameters):
    with connection.cursor() as cursor:
        cursor.execute(statement, parameters)


def insert_site(site):
    site.pk = None
    site.save(force_insert=True)


def update_site_row(site):
    ClientSite.objects.filter(pk=site.pk).update(
        **{name: getattr(site, name) for name in SITE_NUMBER_FIELDS}
    )


def upsert_site(site):
    ClientSite.objects.bulk_create(
        [site], update_conflicts=True, unique_fields=["id"], update_fields=SITE_NUMBER_FIELDS
    )


def merge_site(site):
    execute(
        """
        MERGE INTO clients_clientsite AS site
        USING (VALUES (%s::bigint, %s, %s, %s, %s::boolean, %s::boolean))
          AS submitted(id, kind, pin, lid, demo, active)
        ON site.id = submitted.id
        WHEN MATCHED THEN UPDATE SET
            kind = submitted.kind, premises_number = submitted.pin,
            location_identifier = submitted.lid, premises_demo = submitted.demo,
            is_active = submitted.active
        """,
        [site.pk, *(getattr(site, name) for name in SITE_NUMBER_FIELDS)],
    )


@pytest.fixture
def submitting_premises(clinic):
    return ClientSite.objects.create(
        client=clinic, name="Example north barn", kind=ClientSite.Kind.PREMISES
    )


@pytest.fixture
def owner_premises(farm):
    return ClientSite.objects.create(
        client=farm, name="Example south barn", kind=ClientSite.Kind.PREMISES
    )


@pytest.fixture
def received(receive, rex, farm):
    return receive(animals=[rex.pk], owner=farm.pk)


@pytest.mark.parametrize("write", [insert_site, update_site_row, upsert_site, merge_site])
@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"premises_number": PIN.lower()}, "client_site_pin_shape"),
        ({"location_identifier": "ZZ10001"}, "client_site_lid_shape"),
        (
            {"kind": ClientSite.Kind.CLINIC, "premises_number": PIN},
            "client_site_numbers_on_premises",
        ),
        (
            {"kind": ClientSite.Kind.OFFICE, "location_identifier": LID},
            "client_site_numbers_on_premises",
        ),
        ({"premises_demo": True}, "client_site_demo_marks_numbers"),
        ({"premises_number": PIN}, "client_site_pin"),
        ({"location_identifier": LID}, "client_site_lid"),
    ],
)
def test_site_number_constraints_apply_to_each_write_path(
    submitting_premises, write, changes, constraint
):
    target_id = submitting_premises.pk
    ClientSite.objects.create(
        client=submitting_premises.client,
        name="Example south barn",
        kind=ClientSite.Kind.PREMISES,
        premises_number=PIN,
        location_identifier=LID,
    )
    for name, value in changes.items():
        setattr(submitting_premises, name, value)
    with pytest.raises(IntegrityError) as refused, transaction.atomic():
        write(submitting_premises)
    assert refused.value.__cause__.diag.constraint_name == constraint
    stored = ClientSite.objects.get(pk=target_id)
    assert (
        stored.kind,
        stored.premises_number,
        stored.location_identifier,
        stored.premises_demo,
    ) == (
        ClientSite.Kind.PREMISES,
        "",
        "",
        False,
    )


@pytest.mark.parametrize("write", [update_site_row, upsert_site, merge_site])
@pytest.mark.parametrize(
    ("field", "number"), [("premises_number", PIN), ("location_identifier", LID)]
)
def test_numbers_are_unique_among_active_sites_of_one_organization(
    submitting_premises, owner_premises, write, field, number
):
    for place in (submitting_premises, owner_premises):
        setattr(place, field, number)
        write(place)
        place.refresh_from_db()
        assert getattr(place, field) == number

    submitting_premises.is_active = False
    write(submitting_premises)
    replacement = ClientSite.objects.create(
        client=submitting_premises.client,
        name="Example replacement barn",
        kind=ClientSite.Kind.PREMISES,
        **{field: number},
    )

    submitting_premises.is_active = True
    with pytest.raises(IntegrityError, match="unique constraint"), transaction.atomic():
        write(submitting_premises)
    submitting_premises.refresh_from_db()
    assert not submitting_premises.is_active
    assert getattr(submitting_premises, field) == getattr(replacement, field) == number


def insert_premises(record, site):
    record.pk = None
    record.sequence += 1
    record.number = format_number("", record.year, record.sequence)
    record.collection_premises = site
    record.save(force_insert=True)


def update_premises(record, site):
    execute(
        "UPDATE accessions_accession SET collection_premises_id = %s WHERE id = %s",
        [site.pk, record.pk],
    )


def upsert_premises(record, site):
    record.collection_premises = site
    Accession.objects.bulk_create(
        [record], update_conflicts=True, unique_fields=["id"], update_fields=["collection_premises"]
    )


def merge_premises(record, site):
    execute(
        """
        MERGE INTO accessions_accession AS accession
        USING (VALUES (%s::bigint, %s::bigint)) AS chosen(accession_id, site_id)
        ON accession.id = chosen.accession_id
        WHEN MATCHED THEN UPDATE SET collection_premises_id = chosen.site_id
        """,
        [record.pk, site.pk],
    )


PREMISES_WRITES = [insert_premises, update_premises, upsert_premises, merge_premises]


@pytest.mark.parametrize("write", PREMISES_WRITES)
@pytest.mark.parametrize("kind", ["wrong-organization", "wrong-kind"])
def test_accession_storage_requires_a_site_of_the_right_kind_and_organization(
    received, other, site, write, kind
):
    if kind == "wrong-organization":
        place = ClientSite.objects.create(client=other, kind=ClientSite.Kind.PREMISES, name="Barn")
        message = "site of the submitting or the owner organization"
    else:
        place = site
        message = "site of kind premises"
    original_id = received.pk
    with pytest.raises(IntegrityError, match=message), transaction.atomic():
        write(received, place)
    assert not Accession.objects.filter(collection_premises=place).exists()
    assert Accession.objects.get(pk=original_id).collection_premises_id is None


@pytest.mark.parametrize("write", PREMISES_WRITES)
@pytest.mark.parametrize("active", [True, False])
def test_storage_accepts_owner_premises_even_if_inactive(received, owner_premises, write, active):
    ClientSite.objects.filter(pk=owner_premises.pk).update(is_active=active)
    write(received, owner_premises)
    received.refresh_from_db()
    assert received.collection_premises_id == owner_premises.pk


def test_receipt_requires_the_chosen_premises_to_be_active(receive, rex, farm, owner_premises):
    ClientSite.objects.filter(pk=owner_premises.pk).update(is_active=False)
    with pytest.raises(ValidationError) as refused:
        receive(
            animals=[rex.pk],
            owner=farm.pk,
            collection_premises=owner_premises.pk,
            premises_shown=[owner_premises.name, "", ""],
        )
    assert refused.value.message_dict == {"collection_premises": [PREMISES_NOT_OFFERED]}
    assert not Accession.objects.exists()


def test_owner_and_premises_can_be_changed_together_with_consistent_values(
    received, submitting_premises, owner_premises, other
):
    update_premises(received, owner_premises)
    with pytest.raises(IntegrityError, match="site of the submitting or the owner organization"):
        with transaction.atomic():
            Accession.objects.filter(pk=received.pk).update(owner=other)

    Accession.objects.filter(pk=received.pk).update(
        owner=other, collection_premises=submitting_premises
    )
    received.refresh_from_db()
    assert (received.owner_id, received.collection_premises_id) == (
        other.pk,
        submitting_premises.pk,
    )


@pytest.mark.parametrize("write", [update_premises, upsert_premises, merge_premises])
def test_cancelled_accession_keeps_its_premises(
    received, owner_premises, submitting_premises, cs, write
):
    update_premises(received, owner_premises)
    cancel_accession(
        actor=cs, accession_id=received.pk, expected_revision=1, reason="Synthetic return"
    )
    received.refresh_from_db()
    with pytest.raises(IntegrityError, match="A cancelled accession is kept"), transaction.atomic():
        write(received, submitting_premises)
    received.refresh_from_db()
    assert received.is_cancelled
    assert received.collection_premises_id == owner_premises.pk


def test_historical_accession_keeps_site_after_it_changes_kind_and_is_deactivated(
    received, owner_premises, cs
):
    ClientSite.objects.filter(pk=owner_premises.pk).update(premises_number=PIN)
    update_premises(received, owner_premises)
    with (
        pytest.raises(IntegrityError, match="client_site_numbers_on_premises"),
        transaction.atomic(),
    ):
        ClientSite.objects.filter(pk=owner_premises.pk).update(kind=ClientSite.Kind.CLINIC)

    update_site(
        actor=cs,
        site_id=owner_premises.pk,
        expected_revision=1,
        reason="The farm office moved",
        kind=ClientSite.Kind.CLINIC,
        premises_number="",
        is_active=False,
    )
    Accession.objects.filter(pk=received.pk).update(client_reference="RECORDED")
    received.refresh_from_db()
    owner_premises.refresh_from_db()
    assert received.collection_premises_id == owner_premises.pk
    assert received.client_reference == "RECORDED"
    assert owner_premises.kind == ClientSite.Kind.CLINIC
    assert not owner_premises.is_active


def test_site_organization_change_cannot_leave_an_accessions_premises_outside_both_parties(
    received, owner_premises, other
):
    update_premises(received, owner_premises)
    try:
        with transaction.atomic():
            ClientSite.objects.filter(pk=owner_premises.pk).update(client=other)
    except IntegrityError:
        pass
    received.refresh_from_db()
    owner_premises.refresh_from_db()
    assert received.collection_premises_id == owner_premises.pk
    assert owner_premises.client_id in {received.submitter_id, received.owner_id}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation", ["create", "update"])
def test_site_services_refuse_premises_number_writes_above_read_committed(
    cs, clinic, submitting_premises, operation
):
    from clients.services import create_site

    with pytest.raises(ValidationError, match="READ COMMITTED"):
        with transaction.atomic():
            execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ", [])
            if operation == "create":
                create_site(
                    actor=cs,
                    client_id=clinic.pk,
                    kind="premises",
                    name="Synthetic additional yard",
                    location_identifier="ZZ9991",
                )
            else:
                update_site(
                    actor=cs,
                    site_id=submitting_premises.pk,
                    expected_revision=submitting_premises.revision,
                    reason="Synthetic corrected location",
                    location_identifier="ZZ9991",
                )
