"""What a report version reports: the frozen copy of an accession, read once, and its kind.

read_accession(accession) reads what a report prints of an accession as the database holds it
now: the laboratory's name and address, the accession's details, the submitter and the owner, the
collection premises as accessions.selectors.collection_premises gives them, the animals with
their species, breed, sex and age at collection as the accession copied them, each specimen with
its collection and receipt dates and its receipt decision (a rejected specimen with its reason, an
accepted one with a deviation with the statement for the report), and each ordered test on it:
reviewed (its lines with their values, units, reference intervals and flags as saved, its comment,
and who reviewed it and when), pending (not reviewed yet: only named), or cancelled (only named).
Specimens are listed as accessions.specimen_selectors.specimens_with_lineage gives them: each
received specimen followed by the specimens made from it, a derived one (an aliquot, block,
slide...) with what it is, the specimen it was made from, the day it was made and, when its
received specimen was accepted with a deviation, that statement, which its results may be affected
by. A test ordered from a panel names the panel as the order shows it (its code and name as the
panel's revision froze them).
Values of a test not yet reviewed are never copied. The caller holds the accession (the release,
FOR UPDATE, so that every writer of its specimens, orders, results and reviews waits: they take
the accession's row first) or reads it in one snapshot (a page, core.concurrency.one_reading).

The copy is plain JSON: text, whole numbers, booleans and lists, with dates as ISO dates and
instants as ISO date-times in the laboratory's zone (accessions.days) with their offset, so that
the PDF and every page drawn from it read the same whatever the settings say later. canonical()
writes it as the one text its SHA-256 is taken over: keys sorted, no spaces, UTF-8.

kind_of(content) decides from that copy alone: final when the accession has a specimen, every
specimen with a receipt decision of its own is decided (accepted, accepted with a deviation, or
rejected), every order is reviewed or cancelled, every reported identification is supplied and every
case has a current signed summary. PostgreSQL checks the same facts at release.
"""

import hashlib
import json
from typing import NamedTuple

from accessions.bulk_models import references_at_receipt
from accessions.days import laboratory_zone
from accessions.models import Accession
from accessions.official import report_forms
from accessions.order_models import OrderStatus
from accessions.selectors import accession_subjects, collection_premises, with_parties
from accessions.specimen_models import Decision
from accessions.specimen_selectors import specimens_with_lineage
from core.models import Lab
from results import display, narrative, order_images, sources, susceptibility
from results.models import OrderComment
from results.review_selectors import reviewed_by
from results.selectors import accession_results

from .case_records import signed_cases
from .models import Kind, ReportedState
from .pools import copy_pools

# The copy's layout; a later change to what a version holds takes the next number, and the PDF
# and the pages draw each version by its own.
FORMAT = 1
GROUP_FORMAT = 2  # Only copies with a group need the additional facts and specimen link.
BULK_FORMAT = 3  # Many-animal receipts keep the submitted reference and original specimen.
POOL_FORMAT = 4  # Each pool specimen refers to one ordered membership by subject place.
FORMAT_WITH_EARLIER = 5  # Lines may carry earlier values copied from other released versions.
DECIDED = (Decision.ACCEPTED, Decision.DEVIATION, Decision.REJECTED)


def canonical(value):
    """`value` as the one JSON text its checksum is taken over."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def instant(moment):
    """An aware datetime as the copy keeps it: in the laboratory's zone, to the second."""
    if moment is None:
        return ""
    return moment.astimezone(laboratory_zone()).isoformat(timespec="seconds")


def person(account):
    """How a report names a staff account: its first and last names joined by a space, spaces at
    either end left out, or its username when that leaves nothing. The database composes the
    releaser's name the same way when a version is written (reports migration 0002)."""
    if account is None:
        return ""
    return f"{account.first_name} {account.last_name}".strip(" ") or account.username


class Reading(NamedTuple):
    """An accession as a version would report it now."""

    accession: Accession
    content: dict
    kind: str | None  # Kind.PRELIMINARY or Kind.FINAL; None when there is no specimen
    orders: list  # [(order id, ReportedState value, accepting review id or None)]
    reviewed: int  # how many orders are reported as reviewed
    has_demonstration_specimen: bool  # suppress email even on an unsealed seed
    amendment_ready: bool = False
    # Already loaded, local reviewed orders. Never serialize the live records.
    comparison_orders: tuple = ()


def _laboratory():
    lab = Lab.objects.filter(pk=1).first()
    if lab is None:
        return {"name": "", "address": [], "phone": "", "email": ""}
    return {
        "name": lab.name,
        "address": list(lab.address_lines),
        "phone": lab.phone,
        "email": lab.email,
    }


def _premises(accession, subjects):
    printed = collection_premises(accession, subjects=subjects)
    if printed is None:
        return None
    return {
        "site_name": printed.site_name,
        "premises_number": printed.premises_number,
        "location_identifier": printed.location_identifier,
        "demonstration": printed.demonstration,
    }


def _count(value):
    """Exact text for every public copy, including counts above JavaScript's safe range."""
    return None if value is None else str(int(value))


def _subjects(subjects):
    animals, groups = [], []
    for subject in subjects:
        if subject.is_pool:
            continue
        if subject.is_group:
            groups.append(
                {
                    "place": subject.sequence,
                    "number": subject.number,
                    "name": subject.name,
                    "kind": subject.group_kind,
                    "species": subject.species_name,
                    "production_class": subject.group_snapshot["production_class"],
                    "total": _count(subject.group_total),
                    "affected": _count(subject.group_affected),
                    "dead": _count(subject.group_dead),
                }
            )
            continue
        animal = subject.animal
        animals.append(
            {
                "place": subject.sequence,
                "number": animal.number if animal is not None else "",
                "name": subject.animal_name,
                "species": subject.species.common_name,
                "breed": subject.breed_shown or "",
                "sex": subject.get_sex_display(),
                "age": subject.age_text,
            }
        )
    return animals, groups


def specimen_rows(accession):
    """The accession's specimens in the order a report lists them, each with its lineage
    (accessions.specimen_selectors.specimens_with_lineage): a received specimen, then every
    specimen made from it, each under its parent."""
    return specimens_with_lineage(accession)


def _lineage(row):
    """What a copy adds for a derived specimen (none for a received one): what it is, the
    specimen it was made from, the day it was made, and its received specimen with that
    specimen's deviation statement (its results may be affected by it), or ""."""
    if row.parent is None:
        return {}
    specimen, received = row.specimen, row.received
    return {
        "derived": specimen.get_kind_display(),
        "parent": row.parent.display_code,
        "made_on": specimen.made_on.isoformat() if specimen.made_on else "",
        "received": received.display_code,
        "received_statement": (
            received.report_statement if received.decision == Decision.DEVIATION else ""
        ),
    }


def _line(line, subject):
    return {
        "code": line.component.code,
        "name": line.component.name,
        **printed_result(line.result, subject),
    }


def printed_result(result, subject=None):
    """The public fields frozen from a saved result or one of its revisions. `subject`, the
    accession's animal or group, names which one no interval matched."""
    if result is None:  # a reviewed order has every line; kept for a copy read otherwise
        return {"value": ""}
    if result.not_done_reason:
        value = f"Not done: {result.not_done_reason}"
    elif result.narrative:
        value = narrative.printed(result.narrative)
    else:
        value = result.value_text
    printed = {
        "value": value,
        "unit": result.unit_symbol,
        "interval": display.limits_label(result),
        "flag": display.flag_label(result),
        "note": display.judgement_note(result, subject),
        "demo": result.is_demo,
    }
    # The released note is already the complete, printable text for all formats.
    # Do not infer pending status from a label the laboratory can edit.
    if result.narrative:
        printed["narrative"] = True
    if result.susceptibility:
        printed["susceptibility"] = susceptibility.table(result.susceptibility)
    if result.findings and any(row["identification"] is None for row in result.findings):
        printed["identification_pending"] = True
    return printed


def _state(order):
    if order.status == OrderStatus.REVIEWED:
        return ReportedState.REVIEWED
    if order.status == OrderStatus.CANCELLED:
        return ReportedState.CANCELLED
    return ReportedState.PENDING


def kind_of(content):
    """Kind.FINAL or Kind.PRELIMINARY for a copy of read_accession; None without a specimen."""
    specimens = content["specimens"]
    if not specimens:
        return None
    # A specimen without a receipt decision of its own (a derived one follows its source) is not
    # waiting for one.
    decided = all(specimen["decision"] in DECIDED for specimen in specimens if specimen["decision"])
    closed = all(
        test["state"] in (ReportedState.REVIEWED, ReportedState.CANCELLED)
        and ("case" not in test or test["case"]["summary"] is not None)
        and not any(line.get("identification_pending") for line in test.get("lines", ()))
        for specimen in specimens
        for test in specimen["tests"]
    )
    return Kind.FINAL if decided and closed else Kind.PRELIMINARY


def read_accession(accession_id):
    """Reading of the accession with this id (see the module); None when there is none."""
    accession = with_parties(Accession.objects.filter(pk=accession_id)).first()
    if accession is None:
        return None
    orders = accession_results(accession)
    official = report_forms(order for order, _lines in orders)
    accepted = reviewed_by(
        [order for order, _lines in orders if order.status == OrderStatus.REVIEWED]
    )
    performing = sources.performing_laboratories(accepted)
    images = order_images.approved_images(accepted)
    cases = signed_cases(accession.pk) if accepted else {}
    comments = {
        comment.order_id: comment.text
        for comment in OrderComment.objects.filter(order__accession_id=accession.pk)
    }
    by_specimen, reported, comparison_orders = {}, [], []
    for order, lines in orders:
        state = _state(order)
        review = accepted.get(order.pk) if state == ReportedState.REVIEWED else None
        if state == ReportedState.REVIEWED and review is None:
            state = ReportedState.PENDING  # reviewed without its accepting review: not reported
        test = {
            "order": order.pk,
            "code": order.test_code,
            "name": order.test_name,
            "state": state,
        }
        if order.pk in official:
            test["official_form"] = official[order.pk]
        if order.panel_revision_id is not None:  # as the order shows the panel it came from
            test.update({"panel": order.panel_code, "panel_name": order.panel_name})
        if state == ReportedState.REVIEWED:
            if review.pk in performing:
                test["performing_laboratory"] = performing[review.pk]
            else:
                comparison_orders.append((order, lines))
            if order.pk in cases:
                test["case"] = {**cases[order.pk], "review": review.pk}
            test.update(
                {
                    "lines": [_line(line, order.specimen.subject) for line in lines],
                    **({"images": images[order.pk]} if order.pk in images else {}),
                    "comment": comments.get(order.pk, ""),
                    "reviewed_by": (
                        review.sign_off.signer_name
                        if review.sign_off_id
                        else person(review.reviewed_by)
                    ),
                    **({"signed_out": True} if review.sign_off_id else {}),
                    "reviewed_at": instant(review.reviewed_at),
                }
            )
        by_specimen.setdefault(order.specimen_id, []).append(test)
        reported.append((order.pk, state, review.pk if review is not None else None))

    specimens = []
    has_demonstration_specimen = False
    for row in specimen_rows(accession):
        specimen = row.specimen
        has_demonstration_specimen |= specimen.is_demonstration
        entry = {
            "code": specimen.display_code,
            specimen.subject.kind: specimen.subject.sequence,
            "type": specimen.specimen_type.name,
            "collected_on": specimen.collection_date.isoformat(),
            "received_at": instant(accession.received_at),
            # A derived specimen has no receipt decision of its own: "".
            "decision": specimen.decision or "",
            "decision_label": specimen.get_decision_display() if specimen.decision else "",
            "statement": specimen.report_statement
            if specimen.decision == Decision.DEVIATION
            else "",
            "rejection_reason": (
                specimen.rejection_reason.label if specimen.decision == Decision.REJECTED else ""
            ),
            "tests": by_specimen.get(specimen.pk, []),
            **_lineage(row),
        }
        specimens.append(entry)

    subjects = list(accession_subjects(accession))
    animals, groups = _subjects(subjects)
    layout = GROUP_FORMAT if groups else FORMAT
    if references := references_at_receipt(accession.pk):
        layout = BULK_FORMAT
        for animal in animals:
            if animal["place"] in references:
                animal["receipt"] = references[animal["place"]]
    pools = copy_pools(accession, subjects)
    content = {
        "format": POOL_FORMAT if pools else layout,
        "laboratory": _laboratory(),
        "accession": {
            "number": accession.number,
            "client_reference": accession.client_reference,
            "purpose": accession.get_purpose_display(),
            "priority": accession.get_priority_display(),
            "collected_on": accession.collected_on.isoformat(),
            "received_at": instant(accession.received_at),
        },
        "submitter": {
            "organization": accession.submitter.name,
            "site": accession.submitter_site.name if accession.submitter_site_id else "",
            "veterinarian": accession.veterinarian.name if accession.veterinarian_id else "",
            "licence": accession.veterinarian_licence,
        },
        "owner": accession.owner_shown or "",
        "premises": _premises(accession, subjects),
        "animals": animals,
        **({"groups": groups} if groups else {}),
        **({"pools": pools} if pools else {}),
        "specimens": specimens,
    }
    amendment_ready = False
    if accession.is_reported:
        from .amendments import open_instruction, summary

        if instruction := open_instruction(accession.pk):
            content["amendment"], amendment_ready = summary(instruction, reported, content)
    reviewed = sum(1 for _order, state, _review in reported if state == ReportedState.REVIEWED)
    return Reading(
        accession,
        content,
        kind_of(content),
        reported,
        reviewed,
        has_demonstration_specimen,
        amendment_ready,
        tuple(comparison_orders),
    )


def content_sha256(content):
    return sha256_text(canonical(content))
