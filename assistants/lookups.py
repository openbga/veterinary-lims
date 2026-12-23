"""The look-ups staff and portal accounts make through an assistant (docs/assistant-access.md).

Each applies the rule of the page that shows the same record: every staff page here checks
accounts.roles.require_staff (the worklist also turnaround.permissions.require_reader); a portal
look-up reads only what reports.portal.portal_scope lets the account see, as the portal shows
it. A record the person may not open answers as not found. Every field is declared with its class
(assistants.schema.Field); the registry returns only those of the classes allowed.
"""

from datetime import date

from django.db.models import OuterRef, Q, Subquery
from django.db.models.functions import Length
from django.utils.translation import gettext_noop

from accessions.days import laboratory_today, within_days
from accessions.models import Accession, Purpose, Status
from accessions.order_selectors import accession_orders
from accessions.selectors import accession_subjects, with_parties
from accessions.specimen_selectors import accession_specimens
from accounts.roles import require_staff
from animals.models import Animal
from animals.selectors import search_animals, with_identifiers
from catalog.interval_models import ReferenceInterval
from catalog.intervals import age_range_label, sex_label
from catalog.intervals import today as interval_today
from catalog.models import ResultKind, Section, Test
from catalog.selectors import for_species
from clients.models import Client, ClientSite, OrganizationType
from external_ids.models import ExternalSystem, RecordKind
from external_ids.selectors import identifier_carriers
from reports.portal import portal_scope, public_details
from reports.selectors import accession_versions
from results.review_selectors import latest_review
from results.selectors import order_results
from turnaround.selectors import scheduled_orders

from .models import Disclosure, Group
from .schema import PAGE_LIMIT, Field, Result, Tool, Unavailable, day, integer, page, string, text

FACTS = Disclosure.FACTS
OWNERS = Disclosure.OWNERS
PREMISES = Disclosure.PREMISES
TEXT = Disclosure.TEXT


def _f(label, disclosure=FACTS, kind="string", **kwargs):
    return Field(label, disclosure, kind, nullable=kwargs.pop("nullable", True), **kwargs)


def _rows(label, children, disclosure=FACTS):
    return Field(label, disclosure, "object", many=True, children=children)


def _is_person(client):
    """An organization of the type Animal owner is a person: its name is an owner's name."""
    return client.organization_type == OrganizationType.ANIMAL_OWNER


def _names(client):
    person = _is_person(client)
    return {
        "name": None if person else client.name,
        "owner_name": client.name if person else None,
    }


def _matching(context, text):
    """Organizations whose name contains `text` or whose account code is `text`. A person's
    name is matched only when owner details may be returned, so a search confirms no more than
    the answer would show."""
    named = Q(name__icontains=text)
    if OWNERS not in context.classes:
        named &= ~Q(organization_type=OrganizationType.ANIMAL_OWNER)
    return Client.objects.filter(named | Q(account_number__iexact=text))


def _organization(client):
    if client is None:
        return None
    return {**_names(client), "code": client.account_number or None}


ORGANIZATION = {
    "name": _f("Organization name"),
    "owner_name": _f("Name of an owner who is a person", OWNERS),
    "code": _f("Account code"),
}


def _staff(context):
    require_staff(context.user)


# Accessions and specimens

ACCESSION_ROW = {
    "number": _f("Accession number", nullable=False),
    "status": _f("Status", nullable=False),
    "purpose": _f("Purpose", nullable=False),
    "priority": _f("Priority", nullable=False),
    "received_at": _f("Received", nullable=False),
    "submitter": Field("Submitting organization", FACTS, "object", children=ORGANIZATION),
    "url": _f("Page", nullable=False),
}


def _accession_row(context, accession):
    return {
        "number": accession.number,
        "status": accession.get_status_display(),
        "purpose": accession.get_purpose_display(),
        "priority": accession.get_priority_display(),
        "received_at": text(accession.received_at),
        "submitter": _organization(accession.submitter),
        "url": context.url("accessions:detail", accession.pk),
    }


def find_accessions(context, args):
    _staff(context)
    rows = with_parties(Accession.objects.all())
    if number := args.get("number", "").strip():
        rows = rows.filter(number__icontains=number)
    if client := args.get("client", "").strip():
        organizations = _matching(context, client).values("pk")
        rows = rows.filter(Q(submitter__in=organizations) | Q(owner__in=organizations))
    if status := args.get("status"):
        rows = rows.filter(status=status)
    if purpose := args.get("purpose"):
        rows = rows.filter(purpose=purpose)
    first, last = args.get("received_from"), args.get("received_to")
    rows = within_days(
        rows,
        "received_at",
        date.fromisoformat(first) if first else None,
        date.fromisoformat(last) if last else None,
    )
    found, next_offset = page(rows.order_by("-received_at", "pk"), args["offset"], args["limit"])
    return Result([_accession_row(context, row) for row in found], next_offset=next_offset)


SUBJECT = {
    "animal_number": _f("Animal number"),
    "name": _f("Animal name"),
    "group_number": _f("Group number"),
    "group_name": _f("Group name"),
    "species": _f("Species", nullable=False),
    "breed": _f("Breed"),
    "sex": _f("Sex", nullable=False),
    "age_at_collection": _f("Age at collection"),
}
SPECIMEN = {
    "code": _f("Specimen identifier", nullable=False),
    "type": _f("Specimen type", nullable=False),
    "derived_from": _f("Derived from"),
    "animal_number": _f("Animal number"),
    "group_number": _f("Group number"),
    "decision": _f("Receipt decision"),
    "rejection_reason": _f("Rejection reason"),
    "deviation": _f("Deviation", TEXT),
    "report_statement": _f("Statement on the report", TEXT),
    "rejection_note": _f("Rejection note", TEXT),
}
ORDER = {
    "order_id": _f("Order ID", kind="integer", nullable=False),
    "test_code": _f("Test code", nullable=False),
    "test": _f("Test", nullable=False),
    "section": _f("Section", nullable=False),
    "specimen": _f("Specimen identifier", nullable=False),
    "priority": _f("Priority", nullable=False),
    "status": _f("Status", nullable=False),
    "results_url": _f("Results page", nullable=False),
}
ACCESSION = {
    **{name: item for name, item in ACCESSION_ROW.items() if name != "url"},
    "collected_on": _f("Collection date"),
    "owner": Field(
        "Owner or producer organization", FACTS, "object", children=ORGANIZATION, nullable=True
    ),
    "submitting_site": _f("Submitting site", OWNERS),
    "veterinarian": _f("Submitting veterinarian", OWNERS),
    "veterinarian_licence": _f("Veterinarian's licence or accreditation number", OWNERS),
    "owner_name": _f("Owner's name", OWNERS),
    "premises_number": _f("Collection premises identification number", PREMISES),
    "location_identifier": _f("Collection premises location identifier", PREMISES),
    "history": _f("Clinical history", TEXT),
    "animals": _rows("Animals", SUBJECT),
    "animal_count": _f("Number of animals", kind="integer", nullable=False),
    "specimens": _rows("Specimens", SPECIMEN),
    "specimen_count": _f("Number of specimens", kind="integer", nullable=False),
    "orders": _rows("Ordered tests", ORDER),
    "order_count": _f("Number of ordered tests", kind="integer", nullable=False),
    "url": _f("Page", nullable=False),
}


def _subject(subject):
    animal = subject.animal
    name = subject.amended_name if subject.amended_name is not None else (animal and animal.name)
    # A group is named by the copy its accession took at receipt.
    group = subject.is_group
    return {
        "animal_number": animal.number if animal else None,
        "name": name or None,
        "group_number": subject.number if group else None,
        "group_name": subject.name if group else None,
        "species": subject.species_name,
        "breed": subject.breed.name if subject.breed_id else (subject.breed_text or None),
        "sex": subject.get_sex_display(),
        "age_at_collection": subject.age_text or None,
    }


def _specimen(specimen, parents):
    subject = specimen.subject
    return {
        "code": specimen.code,
        "type": specimen.specimen_type.name,
        "derived_from": parents.get(specimen.parent_id),
        "animal_number": subject.animal.number if subject and subject.animal_id else None,
        "group_number": subject.number if subject and subject.is_group else None,
        "decision": specimen.get_decision_display() if specimen.decision else None,
        "rejection_reason": specimen.rejection_reason.label
        if specimen.rejection_reason_id
        else None,
        "deviation": specimen.deviation or None,
        "report_statement": specimen.report_statement or None,
        "rejection_note": specimen.rejection_note or None,
    }


def _order(context, order):
    return {
        "order_id": order.pk,
        "test_code": order.test_code,
        "test": order.test_name,
        "section": order.test.section.name,
        "specimen": order.specimen.code,
        "priority": order.get_priority_display(),
        "status": order.get_status_display(),
        "results_url": context.url("results:order", order.pk),
    }


def _accession(number):
    accession = with_parties(Accession.objects.all()).filter(number__iexact=number.strip()).first()
    if accession is None:
        raise Unavailable
    return accession


def get_accession(context, args):
    _staff(context)
    accession = _accession(args["number"])
    premises = accession.collection_premises
    # A pool mixes specimens of animals already listed; its specimen is listed with the others.
    subjects = [subject for subject in accession_subjects(accession) if not subject.is_pool]
    specimens = list(accession_specimens(accession))
    orders = list(accession_orders(accession))
    parents = {specimen.pk: specimen.code for specimen in specimens}
    data = {
        **{key: value for key, value in _accession_row(context, accession).items() if key != "url"},
        "collected_on": text(accession.collected_on),
        "owner": _organization(accession.owner),
        "submitting_site": accession.submitter_site.name if accession.submitter_site_id else None,
        "veterinarian": accession.veterinarian.name if accession.veterinarian_id else None,
        "veterinarian_licence": accession.veterinarian_licence or None,
        "owner_name": accession.owner_name or None,
        "premises_number": (premises.premises_number or None) if premises else None,
        "location_identifier": (premises.location_identifier or None) if premises else None,
        "history": accession.history or None,
        # A long accession lists its first rows; the counts and its page give the rest.
        "animals": [_subject(subject) for subject in subjects[:PAGE_LIMIT]],
        "animal_count": len(subjects),
        "specimens": [_specimen(specimen, parents) for specimen in specimens[:PAGE_LIMIT]],
        "specimen_count": len(specimens),
        "orders": [_order(context, order) for order in orders[:PAGE_LIMIT]],
        "order_count": len(orders),
        "url": context.url("accessions:detail", accession.pk),
    }
    return Result(data, record=accession)


# Animals

ANIMAL_ROW = {
    "number": _f("Animal number", nullable=False),
    "name": _f("Name"),
    "species": _f("Species", nullable=False),
    "breed": _f("Breed"),
    "sex": _f("Sex", nullable=False),
    "organization": Field("Organization", FACTS, "object", children=ORGANIZATION),
    "active": _f("Active", kind="boolean", nullable=False),
    "url": _f("Page", nullable=False),
}
IDENTIFIER = {
    "scheme": _f("Identifier scheme", nullable=False),
    "value": _f("Identifier", nullable=False),
}
ANIMAL = {
    **{name: item for name, item in ANIMAL_ROW.items() if name != "url"},
    "birth_date": _f("Date of birth"),
    "age": _f("Age today"),
    "identifiers": _rows("Identifiers", IDENTIFIER),
    "owner_name": _f("Owner's name", OWNERS),
    "markings": _f("Markings", TEXT),
    "url": _f("Page", nullable=False),
}


def _animal_row(context, animal):
    return {
        "number": animal.number,
        "name": animal.name or None,
        "species": animal.species.common_name,
        "breed": animal.breed_shown or None,
        "sex": animal.get_sex_display(),
        "organization": _organization(animal.client),
        "active": animal.is_active,
        "url": context.url("animal:detail", animal.pk),
    }


def find_animals(context, args):
    _staff(context)
    rows = search_animals(with_identifiers(Animal.objects.all()), args["text"])
    rows = rows.order_by(Length("number"), "number", "pk")
    found, next_offset = page(rows, args["offset"], args["limit"])
    return Result([_animal_row(context, row) for row in found], next_offset=next_offset)


def get_animal(context, args):
    _staff(context)
    animal = with_identifiers(Animal.objects.filter(number__iexact=args["number"].strip())).first()
    if animal is None:
        raise Unavailable
    age = animal.age_at(laboratory_today())
    row = _animal_row(context, animal)
    del row["url"]
    data = {
        **row,
        "birth_date": text(animal.birth_date),
        "age": age.describe() if age else None,
        "identifiers": [
            {"scheme": identifier.get_scheme_display(), "value": identifier.value}
            for identifier in animal.active_identifiers
        ],
        "owner_name": animal.owner_name or None,
        "markings": animal.markings or None,
        "url": context.url("animal:detail", animal.pk),
    }
    return Result(data, record=animal)


# Orders and worklists

WORKLIST_ROW = {
    "order_id": _f("Order ID", kind="integer", nullable=False),
    "accession": _f("Accession number", nullable=False),
    "specimen": _f("Specimen identifier", nullable=False),
    "test_code": _f("Test code", nullable=False),
    "test": _f("Test", nullable=False),
    "priority": _f("Priority", nullable=False),
    "status": _f("Status", nullable=False),
    "received_at": _f("Received", nullable=False),
    "due_on": _f("Due"),
    "results_url": _f("Results page", nullable=False),
}


def read_worklist(context, args):
    _staff(context)
    section = Section.objects.filter(code__iexact=args["section"].strip()).first()
    if section is None:
        raise Unavailable
    rows = scheduled_orders(
        context.user,
        section=section,
        deadline=args.get("deadline", ""),
        today=laboratory_today(),
    ).select_related("accession", "specimen", "test", "test_revision")
    if args.get("stat_only"):
        rows = rows.filter(priority="stat")
    found, next_offset = page(rows, args["offset"], args["limit"])
    data = [
        {
            "order_id": order.pk,
            "accession": order.accession.number,
            "specimen": order.specimen.code,
            "test_code": order.test_code,
            "test": order.test_name,
            "priority": order.get_priority_display(),
            "status": order.get_status_display(),
            "received_at": text(order.accession.received_at),
            "due_on": text(order.due_day),
            "results_url": context.url("results:order", order.pk),
        }
        for order in found
    ]
    return Result(data, next_offset=next_offset)


# Results and reports

LINE = {
    "code": _f("Line code", nullable=False),
    "name": _f("Line", nullable=False),
    "value": _f("Value as entered"),
    "text_value": _f("Text result as written", TEXT),
    "unit": _f("Unit"),
    "flag": _f("Flag"),
    "critical": _f("Critical flag"),
    "interval_low": _f("Reference interval low"),
    "interval_high": _f("Reference interval high"),
    "interval_unit": _f("Reference interval unit"),
    "interval_note": _f("Comparison note"),
    "demonstration_values": _f("Demonstration values", kind="boolean", nullable=False),
    "revision": _f("Result revision", kind="integer"),
    "not_done_reason": _f("Reason not done", TEXT),
}
REVIEW = {
    "decision": _f("Decision", nullable=False),
    "reviewed_at": _f("Reviewed", nullable=False),
    "return_reason": _f("Reason returned", TEXT),
}
ORDER_RESULTS = {
    "order_id": _f("Order ID", kind="integer", nullable=False),
    "accession": _f("Accession number", nullable=False),
    "specimen": _f("Specimen identifier", nullable=False),
    "test_code": _f("Test code", nullable=False),
    "test": _f("Test", nullable=False),
    "status": _f("Status", nullable=False),
    "lines": _rows("Result lines", LINE),
    "review": Field("Latest review", FACTS, "object", children=REVIEW, nullable=True),
    "url": _f("Results page", nullable=False),
}


def _comparison_note(result):
    from results.display import judgement_note

    return judgement_note(result) or None


def _line(line):
    result = line.result
    component = line.component
    if result is None:
        values = dict.fromkeys(
            (
                "value",
                "text_value",
                "unit",
                "flag",
                "critical",
                "interval_low",
                "interval_high",
                "interval_unit",
                "interval_note",
                "revision",
                "not_done_reason",
            )
        )
        return {
            "code": component.code,
            "name": component.name,
            **values,
            "demonstration_values": False,
        }
    # A text result, or a narrative's diagnoses, is what someone wrote, so it is returned only
    # with that class.
    written = component.kind in (ResultKind.TEXT, ResultKind.NARRATIVE)
    value = None if result.not_done_reason else (result.value_text or None)
    return {
        "code": component.code,
        "name": component.name,
        "value": None if written else value,
        "text_value": value if written else None,
        "unit": result.unit_symbol or None,
        "flag": result.get_flag_display() if result.flag else None,
        "critical": f"Critical {result.critical_flag}" if result.critical_flag else None,
        "interval_low": text(result.interval_low),
        "interval_high": text(result.interval_high),
        "interval_unit": result.interval_unit_symbol or None,
        "interval_note": _comparison_note(result),
        "demonstration_values": bool(result.is_demo or result.interval_is_demo),
        "revision": result.revision,
        "not_done_reason": result.not_done_reason or None,
    }


def get_order_results(context, args):
    _staff(context)
    from accessions.order_models import OrderedTest

    order = (
        OrderedTest.objects.select_related("accession", "specimen", "test", "test_revision")
        .filter(pk=args["order_id"])
        .first()
    )
    if order is None:
        raise Unavailable
    review = latest_review(order)
    data = {
        "order_id": order.pk,
        "accession": order.accession.number,
        "specimen": order.specimen.code,
        "test_code": order.test_code,
        "test": order.test_name,
        "status": order.get_status_display(),
        "lines": [_line(line) for line in order_results(order)[:PAGE_LIMIT]],
        "review": None
        if review is None
        else {
            "decision": review.get_decision_display(),
            "reviewed_at": text(review.reviewed_at),
            "return_reason": review.reason or None,
        },
        "url": context.url("results:order", order.pk),
    }
    return Result(data, record=order)


VERSION = {
    "code": _f("Report number", nullable=False),
    "kind": _f("Kind", nullable=False),
    "amended": _f("Amended", kind="boolean", nullable=False),
    "released_at": _f("Released", nullable=False),
    "current": _f("Current version", kind="boolean", nullable=False),
    "replaced_by": _f("Replaced by"),
    "url": _f("Page", nullable=False),
}
REPORTS = {
    "accession": _f("Accession number", nullable=False),
    "status": _f("Accession status", nullable=False),
    "versions": _rows("Report versions", VERSION),
}


def _versions(context, accession, route, *, versions=None):
    return [
        {
            "code": version.code,
            "kind": version.get_kind_display(),
            "amended": version.amendment_id is not None,
            "released_at": text(version.released_at),
            "current": version.is_current,
            "replaced_by": version.replaced_by or None,
            "url": context.url(route, version.pk if route == "reports:version" else accession.pk),
        }
        for version in list(reversed(accession_versions(accession, versions=versions)))[:PAGE_LIMIT]
    ]


def list_report_versions(context, args):
    _staff(context)
    accession = _accession(args["number"])
    data = {
        "accession": accession.number,
        "status": accession.get_status_display(),
        "versions": _versions(context, accession, "reports:version"),
    }
    return Result(data, record=accession)


# The catalog

TEST_ROW = {
    "code": _f("Test code", nullable=False),
    "name": _f("Test", nullable=False),
    "section": _f("Section", nullable=False),
    "active": _f("Active", kind="boolean", nullable=False),
    "url": _f("Page", nullable=False),
}
INTERVAL = {
    "species": _f("Species", nullable=False),
    "sex": _f("Sex", nullable=False),
    "ages": _f("Ages", nullable=False),
    "breed": _f("Breed"),
    "low": _f("Low"),
    "high": _f("High"),
    "unit": _f("Unit"),
    "critical_low": _f("Critical below"),
    "critical_high": _f("Critical above"),
    "in_use_from": _f("In use from", nullable=False),
    "in_use_until": _f("In use until (exclusive)"),
    "demonstration_values": _f("Demonstration values", kind="boolean", nullable=False),
    "source": _f("Source", TEXT),
}
COMPONENT = {
    "code": _f("Line code", nullable=False),
    "name": _f("Line", nullable=False),
    "kind": _f("Result kind", nullable=False),
    "unit": _f("Unit"),
    "reference_intervals": _rows("Reference intervals in use today", INTERVAL),
}
TEST = {
    **{name: item for name, item in TEST_ROW.items() if name != "url"},
    "species": Field("Species", FACTS, many=True),
    "specimen_types": Field("Specimen types", FACTS, many=True),
    "lines": _rows("Result lines", COMPONENT),
    "submitter_note": _f("Note for submitters", TEXT),
    "url": _f("Page", nullable=False),
}


def _test_row(context, test):
    return {
        "code": test.code,
        "name": test.name,
        "section": test.section.name,
        "active": test.is_active,
        "url": context.url("catalog:test-detail", test.pk),
    }


def find_tests(context, args):
    _staff(context)
    rows = Test.objects.select_related("section")
    if words := args.get("text", "").strip():
        rows = rows.filter(Q(name__icontains=words) | Q(code__icontains=words))
    if section := args.get("section", "").strip():
        rows = rows.filter(section__code__iexact=section)
    if species := args.get("species", "").strip():
        from animals.models import Species

        found = Species.objects.filter(common_name__iexact=species).first()
        if found is None:
            return Result([], next_offset=None)
        rows = for_species(rows, found)
    if not args.get("include_inactive"):
        rows = rows.filter(is_active=True)
    found, next_offset = page(rows.distinct().order_by("code", "pk"), args["offset"], args["limit"])
    return Result([_test_row(context, row) for row in found], next_offset=next_offset)


def _interval(interval):
    return {
        "species": interval.species.common_name,
        "sex": sex_label(interval),
        "ages": age_range_label(interval),
        "breed": interval.breed.name if interval.breed_id else None,
        "low": text(interval.low),
        "high": text(interval.high),
        "unit": interval.unit.symbol if interval.unit_id else None,
        "critical_low": text(interval.critical_low),
        "critical_high": text(interval.critical_high),
        "in_use_from": text(interval.valid_from),
        "in_use_until": text(interval.valid_to),
        "demonstration_values": interval.is_demo,
        "source": interval.source or None,
    }


def get_test(context, args):
    _staff(context)
    test = (
        Test.objects.select_related("section")
        .prefetch_related("species", "specimen_types")
        .filter(code__iexact=args["code"].strip())
        .first()
    )
    if test is None:
        raise Unavailable
    today = interval_today()
    intervals = {}
    for interval in (
        ReferenceInterval.objects.filter(component__test=test, valid_from__lte=today)
        .filter(Q(valid_to__isnull=True) | Q(valid_to__gt=today))
        .select_related("species", "breed", "unit")
        .order_by("species__common_name", "sex", "age_from_days", "pk")
    ):
        intervals.setdefault(interval.component_id, []).append(_interval(interval))
    lines = [
        {
            "code": component.code,
            "name": component.name,
            "kind": component.get_kind_display(),
            "unit": component.unit.symbol if component.unit_id else None,
            "reference_intervals": intervals.get(component.pk, [])[:PAGE_LIMIT],
        }
        for component in test.components.filter(is_active=True)
        .select_related("unit")
        .order_by("order", "pk")[:PAGE_LIMIT]
    ]
    row = _test_row(context, test)
    del row["url"]
    data = {
        **row,
        "species": sorted(species.common_name for species in test.species.all())[:PAGE_LIMIT],
        "specimen_types": sorted(kind.name for kind in test.specimen_types.all())[:PAGE_LIMIT],
        "lines": lines,
        "submitter_note": test.submitter_note or None,
        "url": context.url("catalog:test-detail", test.pk),
    }
    return Result(data, record=test)


# Client organizations

CLIENT_ROW = {
    "client_id": _f("Organization ID", kind="integer", nullable=False),
    "name": _f("Organization name"),
    "owner_name": _f("Name of an owner who is a person", OWNERS),
    "code": _f("Account code"),
    "type": _f("Organization type", nullable=False),
    "active": _f("Active", kind="boolean", nullable=False),
    "url": _f("Page", nullable=False),
}
SITE = {
    "code": _f("Site code"),
    "kind": _f("Site kind", nullable=False),
    "active": _f("Active", kind="boolean", nullable=False),
    "name": _f("Site name", OWNERS),
    "address": _f("Address", OWNERS),
    "phone": _f("Telephone", OWNERS),
    "premises_number": _f("Premises identification number", PREMISES),
    "location_identifier": _f("Location identifier", PREMISES),
    "instructions": _f("Instructions", TEXT),
}
CLIENT = {
    **{name: item for name, item in CLIENT_ROW.items() if name != "url"},
    "parent": _f("Parent organization"),
    "email": _f("Email", OWNERS),
    "phone": _f("Telephone", OWNERS),
    "address": _f("Address", OWNERS),
    "notes": _f("Notes", TEXT),
    "sites": _rows("Sites", SITE),
    "site_count": _f("Number of sites", kind="integer", nullable=False),
    "url": _f("Page", nullable=False),
}


def _client_row(context, client):
    return {
        "client_id": client.pk,
        **_names(client),
        "code": client.account_number or None,
        "type": client.get_organization_type_display(),
        "active": client.is_active,
        "url": context.url("clients:client-detail", client.pk),
    }


def _address(record):
    parts = (
        record.address_line1,
        record.address_line2,
        record.city,
        record.state,
        record.postal_code,
    )
    return ", ".join(part for part in parts if part) or None


def find_clients(context, args):
    _staff(context)
    words = args["text"].strip()
    rows = _matching(context, words)
    found, next_offset = page(rows.order_by("name", "pk"), args["offset"], args["limit"])
    return Result([_client_row(context, row) for row in found], next_offset=next_offset)


def get_client(context, args):
    _staff(context)
    client = Client.objects.select_related("parent").filter(pk=args["client_id"]).first()
    if client is None:
        raise Unavailable
    sites = list(ClientSite.objects.filter(client=client).order_by("-is_active", "name", "pk"))
    row = _client_row(context, client)
    del row["url"]
    data = {
        **row,
        "parent": _names(client.parent)["name"] if client.parent_id else None,
        "email": client.email or None,
        "phone": client.phone or None,
        "address": _address(client),
        "notes": client.notes or None,
        "sites": [
            {
                "code": site.code or None,
                "kind": site.get_kind_display(),
                "active": site.is_active,
                "name": site.name,
                "address": _address(site),
                "phone": site.phone or None,
                "premises_number": site.premises_number or None,
                "location_identifier": site.location_identifier or None,
                "instructions": site.instructions or None,
            }
            for site in sites[:PAGE_LIMIT]
        ],
        "site_count": len(sites),
        "url": context.url("clients:client-detail", client.pk),
    }
    return Result(data, record=client)


# A record by an identifier from another system

CARRIER = {
    "kind": _f("Record kind", nullable=False),
    "number": _f("Record number", nullable=False),
    "url": _f("Page", nullable=False),
}
# A record of each kind is found only for a connection that may open it now: approved and still
# allowed (registry._effective gives the tools), so a connection never gains a kind later.
CARRIER_TOOLS = {
    RecordKind.ACCESSION: "get_accession",
    RecordKind.SPECIMEN: "get_accession",
    RecordKind.ANIMAL: "get_animal",
}


def _carrier(context, identifier):
    kind = RecordKind(identifier.kind)
    if kind == RecordKind.ACCESSION:
        record = identifier.accession
        number, url = record.number, context.url("accessions:detail", record.pk)
    elif kind == RecordKind.ANIMAL:
        record = identifier.animal
        number, url = record.number, context.url("animal:detail", record.pk)
    else:
        record = identifier.specimen
        number = record.code
        url = context.url("accessions:detail", record.accession_id)
    return {"kind": kind.label, "number": number, "url": url}


def find_by_identifier(context, args):
    _staff(context)
    system = ExternalSystem.objects.filter(code__iexact=args["system"].strip()).first()
    if system is None:
        return Result([], next_offset=None)
    kinds = [kind for kind, tool in CARRIER_TOOLS.items() if tool in context.tools]
    rows = identifier_carriers(system, args["value"]).filter(kind__in=kinds)
    found, next_offset = page(rows, args["offset"], args["limit"])
    return Result([_carrier(context, row) for row in found], next_offset=next_offset)


# The portal

PORTAL_ROW = {
    "number": _f("Accession number", nullable=False),
    "status": _f("Status", nullable=False),
    "received_at": _f("Received"),
    "current_report": _f("Current report number"),
    "url": _f("Page", nullable=False),
}


def _portal_status(accession):
    # As the portal shows it: an additional recipient sees the state of its last released copy.
    return Status(accession.public_status).label


def portal_accession_list(context, args):
    scope = portal_scope(context.user)
    # The account's latest released copy, which for an additional recipient is the last one
    # shared with it.
    current = scope.versions.filter(accession_id=OuterRef("pk")).order_by("-number")
    rows = public_details(scope).annotate(current_report=Subquery(current.values("code")[:1]))
    if status := args.get("status"):
        rows = rows.filter(public_status=status)
    found, next_offset = page(
        rows.order_by("-public_received", "-pk"), args["offset"], args["limit"]
    )
    data = [
        {
            "number": accession.number,
            "status": _portal_status(accession),
            "received_at": text(accession.public_received),
            "current_report": accession.current_report,
            "url": context.url("portal_reports:accession", accession.pk),
        }
        for accession in found
    ]
    return Result(data, next_offset=next_offset)


def portal_report_versions(context, args):
    scope = portal_scope(context.user)
    accession = scope.accessions.filter(number__iexact=args["number"].strip()).first()
    if accession is None:
        raise Unavailable
    data = {
        "accession": accession.number,
        "status": _portal_status(accession),
        # Only the versions the portal shows this account.
        "versions": _versions(
            context, accession, "portal_reports:accession", versions=scope.versions
        ),
    }
    return Result(data, record=accession)


NUMBER = string("Exact accession number, such as 26-000123.", max_length=30)
PAGE_ORDER_RECEIVED = "Newest received first."

TOOLS = (
    Tool(
        "find_accessions",
        gettext_noop("Find accessions"),
        "Find accessions by part of their number, by submitting or owner organization (part of "
        "its name or its exact account code), status, purpose and the day received. Each row "
        "gives the number, status, purpose, priority, when it was received, the submitting "
        "organization and the address of its page.",
        (Group.ACCESSIONS,),
        "staff",
        {
            "number": string("Part of the accession number.", max_length=30),
            "client": string("Part of an organization's name, or its exact account code."),
            "status": string("Status.", choices=Status.values),
            "purpose": string("Purpose.", choices=Purpose.values),
            "received_from": day("Received on or after this day (YYYY-MM-DD)."),
            "received_to": day("Received on or before this day (YYYY-MM-DD)."),
        },
        ACCESSION_ROW,
        find_accessions,
        many=True,
        order=PAGE_ORDER_RECEIVED,
    ),
    Tool(
        "get_accession",
        gettext_noop("Open an accession"),
        "Open one accession by its exact number: its details, its animals, its specimens with "
        "their receipt decisions and its ordered tests, each test with its order ID for "
        "get_order_results.",
        (Group.ACCESSIONS,),
        "staff",
        {"number": NUMBER},
        ACCESSION,
        get_accession,
        required=("number",),
        record_type="accessions.accession",
    ),
    Tool(
        "find_animals",
        gettext_noop("Find animals"),
        "Find animals by part of their name or number (such as AN-000123) or by an identifier "
        "such as a microchip or ear tag, however it is spaced.",
        (Group.ANIMALS,),
        "staff",
        {"text": string("Name, number or identifier.")},
        ANIMAL_ROW,
        find_animals,
        required=("text",),
        many=True,
        order="By animal number.",
    ),
    Tool(
        "get_animal",
        gettext_noop("Open an animal"),
        "Open one animal by its exact laboratory number, with its active identifiers.",
        (Group.ANIMALS,),
        "staff",
        {"number": string("Exact animal number, such as AN-000123.", max_length=20)},
        ANIMAL,
        get_animal,
        required=("number",),
        record_type="animals.animal",
    ),
    Tool(
        "read_worklist",
        gettext_noop("Read a section's worklist"),
        "Read the open orders of one section by its exact section code, optionally only those "
        "overdue or due today, or only STAT orders. Each row has its order ID for "
        "get_order_results.",
        (Group.ORDERS,),
        "staff",
        {
            "section": string("Exact section code.", max_length=20),
            "deadline": string(
                "Only overdue orders or those due today.", choices=("overdue", "today")
            ),
            "stat_only": {"type": "boolean", "description": "If true, only STAT orders."},
        },
        WORKLIST_ROW,
        read_worklist,
        required=("section",),
        many=True,
        order="STAT first, then the oldest received.",
    ),
    Tool(
        "get_order_results",
        gettext_noop("Read an order's results"),
        "Read the result lines of one order by its order ID, each with its value as entered, "
        "unit, flag and the reference interval kept with it, and the order's latest review.",
        (Group.RESULTS,),
        "staff",
        {"order_id": integer("Order ID from get_accession or read_worklist.")},
        ORDER_RESULTS,
        get_order_results,
        required=("order_id",),
        record_type="accessions.orderedtest",
    ),
    Tool(
        "list_report_versions",
        gettext_noop("List an accession's reports"),
        "List the released report versions of one accession by its exact number, newest first, "
        "with whether each is current or which version replaced it.",
        (Group.RESULTS,),
        "staff",
        {"number": NUMBER},
        REPORTS,
        list_report_versions,
        required=("number",),
        record_type="accessions.accession",
    ),
    Tool(
        "find_by_identifier",
        gettext_noop("Find a record by another system's identifier"),
        "Find the accession, specimen or animal that carries an identifier of another system, by "
        "the system's exact code and the identifier, however it is spaced.",
        (Group.ACCESSIONS, Group.ANIMALS),
        "staff",
        {
            "system": string("Exact code of the other system.", max_length=40),
            "value": string("The identifier.", max_length=200),
        },
        CARRIER,
        find_by_identifier,
        required=("system", "value"),
        many=True,
        order="Accessions, then animals, then specimens.",
    ),
    Tool(
        "find_tests",
        gettext_noop("Find tests in the catalog"),
        "Find tests by part of their name or code, by exact section code or by species name. "
        "Active tests only unless include_inactive is true.",
        (Group.CATALOG,),
        "staff",
        {
            "text": string("Part of the test's name or code."),
            "section": string("Exact section code.", max_length=20),
            "species": string("Exact species name, such as Dog."),
            "include_inactive": {"type": "boolean", "description": "If true, also inactive tests."},
        },
        TEST_ROW,
        find_tests,
        many=True,
        order="By test code.",
    ),
    Tool(
        "get_test",
        gettext_noop("Open a test"),
        "Open one test by its exact code, with its result lines and the reference intervals in "
        "use today.",
        (Group.CATALOG,),
        "staff",
        {"code": string("Exact test code.", max_length=40)},
        TEST,
        get_test,
        required=("code",),
        record_type="catalog.test",
    ),
    Tool(
        "find_clients",
        gettext_noop("Find client organizations"),
        "Find client organizations by part of their name or their exact account code.",
        (Group.CLIENTS,),
        "staff",
        {"text": string("Part of the name, or the exact account code.")},
        CLIENT_ROW,
        find_clients,
        required=("text",),
        many=True,
        order="By name.",
    ),
    Tool(
        "get_client",
        gettext_noop("Open a client organization"),
        "Open one client organization by its organization ID from find_clients, with its sites.",
        (Group.CLIENTS,),
        "staff",
        {"client_id": integer("Organization ID from find_clients.")},
        CLIENT,
        get_client,
        required=("client_id",),
        record_type="clients.client",
    ),
    Tool(
        "portal_accessions",
        gettext_noop("List your submissions"),
        "List the submissions the client portal shows this account, optionally by status, with "
        "the number of the current report.",
        (Group.RESULTS,),
        "portal",
        {"status": string("Status.", choices=Status.values)},
        PORTAL_ROW,
        portal_accession_list,
        many=True,
        order=PAGE_ORDER_RECEIVED,
    ),
    Tool(
        "portal_report_versions",
        gettext_noop("List a submission's reports"),
        "List the released report versions the client portal shows this account for one "
        "submission by its exact accession number, "
        "newest first, with whether each is current or which version replaced it.",
        (Group.RESULTS,),
        "portal",
        {"number": NUMBER},
        REPORTS,
        portal_report_versions,
        required=("number",),
        record_type="accessions.accession",
    ),
)
