"""An amended version's page shows what each change printed before and prints now, from the two
released copies alone (reports.amendments.printed_changes); the release preview, PDF, JSON and CSV
keep the list of labels. Synthetic examples only."""

import json
import re
from html import unescape

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from reports import amendments
from reports.tests.conftest import pdf_text, release
from reports.tests.test_amendments import REASON, amend, line
from results.tests.conftest import complete, enter, review

pytestmark = pytest.mark.django_db

# --- Pairing, on synthetic copies ----------------------------------------------------------------


def copy(**changes):
    content = {
        "accession": {
            "number": "26-000042",
            "client_reference": "",
            "purpose": "Diagnostic",
            "priority": "Routine",
            "collected_on": "2026-03-02",
            "received_at": "2026-03-03T09:15:00-05:00",
        },
        "submitter": {
            "organization": "Example Clinic",
            "site": "",
            "veterinarian": "",
            "licence": "",
        },
        "owner": "",
        "premises": None,
        "animals": [
            {
                "place": 1,
                "number": "AN-100001",
                "name": "Pepper",
                "species": "Dog",
                "breed": "Beagle",
                "sex": "Spayed female",
                "age": "4 years",
            }
        ],
        "specimens": [
            {
                "code": "26-000042-1",
                "animal": 1,
                "type": "Serum",
                "collected_on": "2026-03-02",
                "decision": "accepted",
                "decision_label": "Accepted",
                "statement": "",
                "rejection_reason": "",
                "tests": [
                    {
                        "code": "BIOPANEL",
                        "name": "Example panel",
                        "state": "reviewed",
                        "lines": [
                            {
                                "code": "ALB",
                                "name": "Albumin",
                                "value": "31.5",
                                "unit": "g/L",
                                "interval": "",
                                "flag": "",
                                "note": "",
                            }
                        ],
                        "images": [{"caption": "Left lateral"}],
                        "case": {"summary": {"text": "Mild change."}},
                    }
                ],
            }
        ],
    }
    for path, value in changes.items():
        *parents, key = path.split("__")
        target = content
        for part in parents:
            target = target[int(part)] if part.isdigit() else target[part]
        target[key] = value
    return content


def amended(base_changes=(), **changes):
    content = copy(**changes)
    content["amendment"] = {"base": "26-000042-R1", "changes": list(base_changes)}
    return content


SPECIMEN = "26-000042-1"


def test_each_label_is_paired_with_both_printed_values_in_its_order():
    labels = [
        "Accession — Client's reference",
        "Animal AN-100001 — sex",
        "Animal AN-100001 — Date of birth",
        "Animal AN-100001 — breed",
        "Specimen 26-000042-1 — specimen type",
        f"{SPECIMEN} — BIOPANEL / ALB",
        f"{SPECIMEN} — BIOPANEL / Images",
        f"{SPECIMEN} — BIOPANEL / Case summary",
    ]
    now = amended(
        labels,
        accession__client_reference="CORR-12",
        animals__0__sex="Male",
        animals__0__age="5 years",
        specimens__0__type="Plasma",
    )
    test = now["specimens"][0]["tests"][0]
    test["lines"][0].update(value="32.0", interval="25.0 to 40.0 g/L", flag="")
    test["images"] = [{"caption": "Left lateral"}, {"caption": ""}]
    test["case"] = {"summary": {"text": "Moderate change."}}
    rows = amendments.printed_changes(copy(), now)
    shown = [
        (row["where"], row["identifier"], row["field"], row["line"], row["basis"]) for row in rows
    ]
    assert shown == [
        ("Accession", "26-000042", "Client's reference", "Detail", False),
        ("Animal", "AN-100001", "Sex", "Detail", True),
        ("Animal", "AN-100001", "Date of birth", "Detail", True),
        ("Animal", "AN-100001", "Breed", "Detail", False),
        ("Specimen", SPECIMEN, "Specimen type", "Detail", False),
        ("Specimen", SPECIMEN, "Albumin (ALB)", "Result", False),
        ("Specimen", SPECIMEN, "Report images", "Result", False),
        ("Specimen", SPECIMEN, "Case summary", "Result", False),
    ]
    values = [(row["was"], row["now"]) for row in rows]
    assert values[0] == ({"text": "", "more": []}, {"text": "CORR-12", "more": []})
    assert values[1] == ({"text": "Spayed female", "more": []}, {"text": "Male", "more": []})
    # A corrected date of birth prints as the age at collection.
    assert values[2] == ({"text": "4 years", "more": []}, {"text": "5 years", "more": []})
    assert rows[2]["printed"] == "age at collection" and rows[1]["printed"] == ""
    assert rows[1]["note"] == "Pepper"
    assert values[3] == ({"text": "Beagle", "more": []}, {"text": "Beagle", "more": []})
    assert [row["same"] for row in rows] == [False, False, False, True, False, False, False, False]
    assert values[4] == ({"text": "Serum", "more": []}, {"text": "Plasma", "more": []})
    assert values[5] == (
        {"text": "31.5 g/L", "more": []},
        {"text": "32.0 g/L", "more": ["Reference interval 25.0 to 40.0 g/L"]},
    )
    assert rows[5]["note"] == "Example panel (BIOPANEL)"
    assert values[6] == (
        {"text": "1 picture: Left lateral", "more": []},
        {"text": "2 pictures: Left lateral; No caption", "more": []},
    )
    assert values[7] == (
        {"text": "Mild change.", "more": []},
        {"text": "Moderate change.", "more": []},
    )


def test_species_sex_age_and_collection_date_carry_the_interval_basis_and_nothing_else_does():
    labels = {
        "Animal AN-100001 — species": True,
        "Animal AN-100001 — sex": True,
        "Animal AN-100001 — Age at collection": True,
        "Animal AN-100001 — Date of birth": True,
        "Animal AN-100001 — Estimated age": True,
        "Accession — Collection date": True,
        f"Specimen {SPECIMEN} — Collection date": True,
        "Animal AN-100001 — animal name": False,
        "Animal AN-100001 — breed": False,
        "Animal AN-100001 — Breed as written": False,
        "Accession — Received": False,
        "Accession — Client's reference": False,
        f"Specimen {SPECIMEN} — specimen type": False,
        f"{SPECIMEN} — BIOPANEL / ALB": False,
    }
    rows = amendments.printed_changes(copy(), amended(list(labels)))
    assert [row["basis"] for row in rows] == list(labels.values())
    assert not any(row.get("unpaired") for row in rows)


def test_a_correction_that_reads_the_same_in_print_is_kept_and_noted():
    """A date of birth corrected within the same printed age, a picture replaced under the same
    caption and a result corrected to the same printed text."""
    labels = [
        "Animal AN-100001 — Date of birth",
        f"{SPECIMEN} — BIOPANEL / Images",
        f"{SPECIMEN} — BIOPANEL / ALB",
        "Accession — Client's reference",
    ]
    rows = amendments.printed_changes(
        copy(), amended(labels, accession__client_reference="CORR-12")
    )
    assert [row["same"] for row in rows] == [True, True, True, False]
    assert rows[0]["was"] == rows[0]["now"] == {"text": "4 years", "more": []}


def test_the_premises_print_with_their_location_identifier_and_none_is_not_printed():
    premises = {
        "site_name": "North pasture",
        "premises_number": "00EX123",
        "location_identifier": "LOC-1",
        "demonstration": True,
    }
    label = ["Accession — collection premises"]
    (added,) = amendments.printed_changes(copy(), amended(label, premises=premises))
    assert added["was"] is None
    assert added["now"] == {"text": "North pasture · 00EX123 · LOC-1", "more": []}
    moved = amendments.printed_changes(
        copy(premises=premises),
        amended(label, premises={**premises, "location_identifier": "LOC-2"}),
    )
    assert moved[0]["now"]["text"] == "North pasture · 00EX123 · LOC-2" and not moved[0]["same"]


def test_a_label_the_copies_cannot_pair_is_kept_with_nothing_compared():
    rows = amendments.printed_changes(
        copy(), amended(["Accession — Something retired", "26-000042-9 — OLD / X"])
    )
    assert [(row["where"], row["identifier"], row["field"], row["line"]) for row in rows] == [
        ("Accession", "", "Something retired", "Detail"),
        ("Specimen", "26-000042-9", "OLD / X", "Result"),
    ]
    assert all(row["unpaired"] and row["was"] is row["now"] is None for row in rows)
    assert amendments.printed_changes(copy(), copy()) == []


def test_an_item_one_copy_does_not_print_reads_as_not_printed():
    now = amended([f"{SPECIMEN} — BIOPANEL / GLU"])
    now["specimens"][0]["tests"][0]["lines"].append(
        {"code": "GLU", "name": "Glucose", "value": "5.7", "unit": "mmol/L", "flag": "High"}
    )
    (row,) = amendments.printed_changes(copy(), now)
    assert row["was"] is None and row["now"] == {"text": "5.7 mmol/L", "more": ["High"]}
    assert not row["same"]


# --- The pages -----------------------------------------------------------------------------------


def what_changed(html):
    return html.split('id="version-changes-heading"', 1)[1].split("</section>", 1)[0]


def cells(html):
    """Each body row of `html`'s table as its cells' text, tags dropped and white space joined."""
    body = html.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    return [
        [
            " ".join(unescape(re.sub(r"<[^>]+>", " ", cell)).split())
            for cell in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S)
        ]
        for row in re.findall(r"<tr>(.*?)</tr>", body, re.S)
    ]


@pytest.fixture
def corrected(accession, reviewed_order, releaser, sup, tech, authorize_review):
    """R1, then R2 amending it: a new client's reference, the animal's sex (which the reference
    intervals follow, so its numeric lines are rejudged) and a corrected albumin."""
    original = release(releaser, accession).version
    subject = accession.subjects.get()
    authorize_review(sup)
    amend(
        sup,
        accession,
        *(line(reviewed_order, code) for code in ("ALB", "GLU", "RATIO")),
        details={"client_reference": "CORR-12"},
        animals={subject.pk: {"sex": "female"}},
    )
    enter(tech, reviewed_order, {"ALB": "32.0"}, reason="Transposed digits on the worksheet")
    complete(tech, reviewed_order)
    review(releaser, reviewed_order)
    return original, release(releaser, accession).version


def test_the_amended_page_shows_was_and_now_from_the_two_copies(
    client, corrected, reviewed_order, tech, rex
):
    original, version = corrected
    client.force_login(tech)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse("reports:version", args=[version.pk]))
    assert response.status_code == 200
    # Only the released copies are read, never the instruction's private before/after record.
    assert not any('"details"' in query["sql"] for query in queries.captured_queries)
    html = response.content.decode()
    section = html.split('id="version-amendment-heading"', 1)[1].split("</section>", 1)[0]
    assert section.index(REASON) < section.index("What changed") < section.index("<table")
    rows = cells(what_changed(html))
    code = reviewed_order.specimen.display_code
    by_field = {row[1]: row for row in rows}
    earlier = json.loads(original.content)["accession"]["client_reference"] or "Not given"
    assert by_field["Client's reference"] == [
        f"Accession {version.accession.number}",
        "Client's reference",
        earlier,
        "CORR-12",
        "Detail",
    ]
    assert by_field["Sex"] == [
        f"Animal {rex.number} Rex",
        "Sex",
        "Castrated male",
        "Female",
        "Detail Changes the interval basis",
    ]
    albumin = next(row for row in rows if row[1].startswith("Albumin") or "(ALB)" in row[1])
    assert albumin[0].startswith(f"Specimen {code}") and albumin[4] == "Result"
    assert albumin[2].startswith("31.5") and albumin[3].startswith("32.0")
    labels = json.loads(version.content)["amendment"]["changes"]
    assert len(rows) == len(labels)
    # The PDF and the downloads keep the labels alone.
    text = " ".join(" ".join(pdf_text(version.pdf)).split())
    assert "Accession — Client's reference" in text and "Changes the interval basis" not in text
    data = client.get(reverse("reports:version-json", args=[version.pk])).json()
    assert data["report"]["amendment"]["changes"] == labels
    # The earlier version and an unamended page keep no table of changes.
    assert (
        'id="version-changes-heading"'
        not in client.get(reverse("reports:version", args=[original.pk])).content.decode()
    )


def test_the_release_preview_keeps_the_list_of_labels(
    client, accession, reviewed_order, releaser, sup, tech
):
    release(releaser, accession)
    amend(sup, accession, line(reviewed_order))
    enter(tech, reviewed_order, {"ALB": "32.0"}, reason="Transposed digits on the worksheet")
    complete(tech, reviewed_order)
    review(releaser, reviewed_order)
    client.force_login(releaser)
    html = client.get(reverse("reports:release", args=[accession.pk])).content.decode()
    changes = html.split('id="release-changes-heading"', 1)[1].split("</section>", 1)[0]
    assert "<ul" in changes and "<table" not in changes
    assert f"{reviewed_order.specimen.display_code} — BIOPANEL / ALB" in changes


def page_rows(client, reader, version):
    client.force_login(reader)
    response = client.get(reverse("reports:version", args=[version.pk]))
    assert response.status_code == 200
    return cells(what_changed(response.content.decode()))


def test_a_version_amended_twice_compares_with_the_version_it_corrects(
    client, corrected, accession, sup, releaser, tech
):
    """R3 corrects R2, so its values were R2's, not R1's."""
    _original, second = corrected
    amend(sup, accession, details={"client_reference": "CORR-13"})
    third = release(releaser, accession).version
    assert json.loads(third.content)["amendment"]["base"] == second.code
    assert amendments.amended_copy(third) == json.loads(second.content)
    rows = {row[1]: row for row in page_rows(client, tech, third)}
    assert rows["Client's reference"][2:4] == ["CORR-12", "CORR-13"]
    assert "Sex" not in rows


def test_an_earlier_version_of_another_accession_is_never_returned(
    corrected, receive, add, tech, panel, value, releaser, rex, sup
):
    from reports.models import ReportVersion
    from reports.tests.test_portal import released

    original, version = corrected
    other, other_first = released(receive, add, tech, panel, value, releaser, rex)
    amend(sup, other, details={"client_reference": "OTHER-2"})
    other_amended = release(releaser, other).version
    assert other_amended.number == version.number == 2
    assert amendments.amended_copy(version) == json.loads(original.content)
    assert amendments.amended_copy(other_amended) == json.loads(other_first.content)
    assert amendments.amended_copy(original) is None
    # Pointed at the other accession's amendment, or at the other accession, it reads nothing.
    forged = ReportVersion.objects.defer("pdf").get(pk=version.pk)
    forged.amendment_id = other_amended.amendment_id
    assert amendments.amended_copy(forged) is None
    forged = ReportVersion.objects.defer("pdf").get(pk=version.pk)
    forged.accession_id = other.pk
    assert amendments.amended_copy(forged) is None


def test_a_result_corrected_to_the_same_printed_text_is_noted_on_the_page(
    client, accession, order, tech, sup, releaser, value
):
    from reports.tests.conftest import finish
    from results.tests.conftest import FULL_PANEL

    finish(order, tech, releaser, dict(FULL_PANEL, HW=value("NEG").pk, NOTE="Not done: Missing"))
    release(releaser, accession)
    amend(sup, accession, line(order, "NOTE"))
    enter(tech, order, {"NOTE": ("not done", "Missing")}, reason=REASON)
    complete(tech, order)
    review(releaser, order)
    amended = release(releaser, accession).version
    (row,) = page_rows(client, tech, amended)
    assert row[1].endswith("(NOTE)") and row[4] == "Result"
    assert row[2] == "Not done: Missing"
    assert row[3] == "Not done: Missing Reads the same in print"


def test_readers_without_a_staff_role_are_refused(client, corrected, make_user, clinic):
    from reports.tests.test_portal import portal_account

    _original, version = corrected
    url = reverse("reports:version", args=[version.pk])
    client.force_login(portal_account(make_user, "p-values", clinic, whole=True))
    assert client.get(url).status_code == 403
