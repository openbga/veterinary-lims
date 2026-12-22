"""A released version's page opens with whom the report is about and what was found: the header's
key facts, the At a glance panel and the release record at the end, all from the version's frozen
copy (reports.display.headline and glance). Synthetic examples only."""

import json
import re

import pytest
from django.template import Context, Template
from django.urls import reverse

from accessions.tests.order_fixtures import place
from accessions.tests.pool_fixtures import set_limit, store
from clients.models import Client
from reports import display
from reports.tests.conftest import finish, release
from reports.tests.test_amendments import amend
from reports.tests.test_group_subjects import group_receipt, parent, ready, record  # noqa: F401
from results.display import NO_INTERVAL_ANIMAL, NO_INTERVAL_GROUP, NO_INTERVAL_POOL

pytest_plugins = ["accessions.tests.pool_fixtures"]
pytestmark = pytest.mark.django_db

# --- The helpers, on synthetic copies ---------------------------------------------------------


def animal(place, number="AN-100001", name="Pepper", **values):
    return {
        "place": place,
        "number": number,
        "name": name,
        "species": "Dog",
        "breed": "Beagle",
        "sex": "Spayed female",
        "age": "4 years",
        **values,
    }


def name_of(index):
    return f"Example test {index}"


def line(name, flag="", note=""):
    return {"code": name.upper(), "name": name, "value": "1", "flag": flag, "note": note}


def ordered(state, index, lines=()):
    test = {"code": f"T{index}", "name": name_of(index), "state": state}
    if state == "reviewed":
        test["lines"] = list(lines)
    return test


def copy(*specimens, animals=None, **more):
    return {
        "animals": [animal(1)] if animals is None else animals,
        "specimens": [{"code": code, "tests": tests} for code, tests in specimens],
        **more,
    }


def test_the_counts_cover_reviewed_and_pending_tests_and_flagged_lines():
    content = copy(
        (
            "26-000001-1",
            [
                ordered("reviewed", 1, [line("Albumin", flag="High"), line("Glucose")]),
                ordered("reviewed", 2, [line("Urea", flag="Low (demonstration limits)")]),
                ordered("pending", 3),
                ordered("cancelled", 4),
            ],
        ),
        ("26-000001-2", [ordered("pending", 5)]),
    )
    found = display.glance(content)
    assert (found["reviewed"], found["pending"], found["flagged"]) == (2, 2, 2)
    assert found["without_interval"] == []


def test_lines_without_an_interval_are_named_for_an_animal_a_group_and_a_pool():
    other_unit = "The reference interval is in another unit: not compared."
    content = copy(
        (
            "26-000002-1",
            [
                ordered(
                    "reviewed",
                    1,
                    [
                        line("Albumin", note=NO_INTERVAL_ANIMAL),
                        line("Glucose", note=other_unit),
                        line("Urea", note=NO_INTERVAL_ANIMAL),
                    ],
                ),
                ordered("reviewed", 2, [line("Calcium")]),
            ],
        ),
        ("26-000002-2", [ordered("reviewed", 3, [line("Copper", note=NO_INTERVAL_GROUP)])]),
        ("26-000002-3", [ordered("reviewed", 4, [line("Zinc", note=NO_INTERVAL_POOL)])]),
    )
    assert display.without_interval(content) == [
        {"specimen": "26-000002-1", "test": name_of(1), "lines": ["Albumin", "Urea"]},
        {"specimen": "26-000002-2", "test": name_of(3), "lines": ["Copper"]},
        {"specimen": "26-000002-3", "test": name_of(4), "lines": ["Zinc"]},
    ]


@pytest.mark.parametrize(
    ("count", "text"),
    [
        (0, ""),
        (1, "1 test pending: Example test 1"),
        (3, "3 tests pending: Example test 1, Example test 2, Example test 3"),
        (5, "5 tests pending: Example test 1, Example test 2, Example test 3 and 2 more"),
    ],
)
def test_the_pending_tests_are_counted_and_at_most_three_named(count, text):
    content = copy(("26-000003-1", [ordered("pending", n) for n in range(1, count + 1)]))
    assert display.pending_text(display.tests_in(content, "pending")) == text
    assert display.glance(content)["pending_text"] == text


def test_one_animal_is_named_and_several_are_counted():
    one = copy(animals=[animal(1)])
    assert display.headline(one) == {"kind": "animal", "row": animal(1)}
    several = copy(animals=[animal(1), animal(2, "AN-100002", "Juniper"), animal(3, "", "Moss")])
    assert display.headline(several) == {
        "count": 3,
        "noun": "animals",
        "anchor": "version-animals-heading",
    }
    assert display.headline(copy(animals=[])) is None


def test_a_group_or_a_pool_is_named_and_a_mix_is_counted():
    herd = {"place": 1, "number": "GR-000007", "name": "North herd", "kind": "Herd"}
    group = copy(animals=[], groups=[{**herd, "species": "Cattle"}])
    assert display.headline(group) == {"kind": "group", "row": group["groups"][0]}
    members = [{"specimen": f"26-000004-{n}", "animal": n, "number": f"AN-{n}"} for n in (1, 2)]
    pool = {"place": 3, "number": "EXT-P1", "species": "Dog", "revision": 1, "members": members}
    pooled = copy(animals=[animal(1), animal(2, "AN-100002")], pools=[pool])
    # The members are the pool's: the pool is what was tested.
    assert display.headline(pooled) == {"kind": "pool", "row": pool}
    # A member with a tested specimen of its own is reported on as well as the pool.
    own = copy(
        ("26-000004-3", [ordered("reviewed", 1, [line("Fecal flotation")])]),
        animals=[animal(1), animal(2, "AN-100002")],
        pools=[pool],
    )
    own["specimens"][0]["animal"] = 1
    assert display.headline(own) == {
        "count": 2,
        "noun": "subjects",
        "anchor": "version-specimens-heading",
    }
    mixed = copy(animals=[animal(1)], groups=[{**herd, "place": 2, "species": "Dog"}])
    assert display.headline(mixed) == {
        "count": 2,
        "noun": "subjects",
        "anchor": "version-specimens-heading",
    }
    second = {**pool, "place": 4, "number": "EXT-P2", "members": []}
    assert display.headline(copy(animals=[], pools=[pool, second]))["noun"] == "pools"


def signalment(html):
    tags = html.split('<ul class="vr-signalment"', 1)[1].split("</ul>", 1)[0]
    return [part.split("</li>", 1)[0].rsplit(">", 1)[-1] for part in tags.split("<li")[1:]]


def render_row(row):
    return Template("{% load ui %}{% signalment row=row %}").render(Context({"row": row}))


def test_a_copy_row_renders_the_shared_signalment_tags():
    html = render_row(animal(1))
    assert signalment(html) == ["Dog", "Beagle", "Spayed female", "4 years"]
    assert '<li class="vr-signalment-species">Dog</li>' in html
    assert signalment(render_row(animal(1, breed="", sex="Unknown", age=""))) == [
        "Dog",
        "Sex unknown",
    ]
    group = {"place": 1, "number": "GR-1", "name": "Pen", "kind": "Pen", "species": "Pig"}
    assert signalment(render_row(group)) == ["Pig", "Pen"]
    assert signalment(render_row({"place": 2, "number": "EXT", "species": "Pig"})) == ["Pig"]


# --- The page --------------------------------------------------------------------------------


def page_of(client, reader, version):
    client.force_login(reader)
    response = client.get(reverse("reports:version", args=[version.pk]))
    assert response.status_code == 200
    return response.content.decode()


def header(html):
    return html.split('<ul class="vr-page-meta">', 1)[1].split("</ul>\n", 1)[0]


def glance(html):
    return html.split('id="version-glance-heading"', 1)[1].split('id="version-content-heading"')[0]


def release_record(html):
    return html.split('id="version-release-heading"', 1)[1].split("</section>", 1)[0]


def facts(html):
    """{dt: dd text} of the facts in `html`, tags dropped and white space joined."""
    rows = re.findall(r"<dt>(.*?)</dt><dd[^>]*>(.*?)</dd>", html, re.S)
    return {label: " ".join(re.sub(r"<[^>]+>", "", value).split()) for label, value in rows}


def test_a_preliminary_version_opens_with_the_animal_and_what_was_found(
    client, accession, reviewed_order, second, releaser, tech
):
    version = release(releaser, accession).version
    content = json.loads(version.content)
    pet = content["animals"][0]
    html = page_of(client, tech, version)
    top = header(html)
    assert "Preliminary" in top and "Current" in top and "Amended" not in top
    assert f'Accession <span class="vr-id">{accession.number}</span>' in top
    assert content["submitter"]["organization"] in top
    assert f'<span class="vr-id">{pet["number"]}</span> {pet["name"]}' in top
    assert signalment(top) == [pet["species"], pet["breed"], pet["sex"], pet["age"]]

    seen = facts(glance(html))
    assert (seen["Tests reviewed"], seen["Tests pending"], seen["Lines flagged"]) == ("1", "1", "0")
    # No interval is set up for the panel's numbers: each is named under its test.
    code = content["specimens"][0]["code"]
    assert seen["No reference interval"] == (
        f"Biochemistry panel on {code}: Alb line, Glu line, Ratio line"
    )
    released = display.moment(json.loads(version.release)["released_at"])
    assert seen["Release"].startswith(
        f"Preliminary report released {released} by {releaser.username}."
    )
    assert "This is the first version of this report." in seen["Release"]
    assert seen["Release"].endswith("1 test pending: Antibody titre.")
    detail = reverse("accessions:detail", args=[accession.pk])
    for href in (f"{detail}#results-heading", f"{detail}#specimens-heading", detail):
        assert f'href="{href}"' in glance(html)
    assert 'href="#version-release-heading"' in glance(html)

    # The release facts come last, after the copy and the versions.
    assert html.index('id="version-content-heading"') < html.index('id="versions-heading"')
    assert html.index('id="versions-heading"') < html.index('id="version-release-heading"')
    kept = facts(release_record(html))
    assert kept["Report number"] == version.code and kept["Kind"] == "Preliminary report"
    assert kept["Version"] == "1" and kept["Released by"] == releaser.username
    assert kept["Replaces"] == "Nothing"
    assert kept["Replaced by"] == "Nothing: this is the current version"
    assert version.pdf_sha256 in kept["PDF"]
    assert "Amendment opened by" not in kept
    assert "At least one test is awaiting review." in release_record(html)


def test_a_final_version_replaces_the_preliminary_one_which_says_so(
    client, accession, reviewed_order, second, releaser, tech
):
    first = release(releaser, accession).version
    finish(second, tech, releaser)
    final = release(releaser, accession).version
    html = page_of(client, tech, final)
    assert "Final" in header(html) and "Current" in header(html)
    seen = facts(glance(html))
    assert (seen["Tests reviewed"], seen["Tests pending"]) == ("2", "0")
    assert seen["Release"].endswith(
        f"This final report replaces the preliminary version {first.code}."
    )
    assert "pending" not in seen["Release"]
    assert facts(release_record(html))["Replaces"] == first.code

    earlier = page_of(client, tech, first)
    assert "Replaced" in header(earlier) and "Preliminary" in header(earlier)
    assert facts(release_record(earlier))["Replaced by"] == final.code
    # What the earlier version found is still what it held when it was released.
    assert facts(glance(earlier))["Tests pending"] == "1"


def test_an_amended_version_keeps_what_it_released_and_not_the_live_records(
    client, accession, reviewed_order, releaser, sup, tech, clinic
):
    release(releaser, accession)
    amend(sup, accession, details={"client_reference": "Synthetic corrected reference"})
    amended = release(releaser, accession).version
    Client.objects.filter(pk=clinic.pk).update(name="Renamed Example Clinic")
    html = page_of(client, tech, amended)
    top = header(html)
    assert top.index("Amended") < top.index("Final") < top.index("Current")
    assert "Example Clinic" in top and "Renamed Example Clinic" not in html
    kept = facts(release_record(html))
    assert kept["Version"] == "2" and "Amendment opened by" in kept


def test_several_animals_are_counted_with_a_link_to_the_animals_table(
    client, sources, tech, titre, releaser
):
    finish(place(tech, sources[0], titre)[0], tech, releaser)
    version = release(releaser, sources[0].accession).version
    html = page_of(client, tech, version)
    assert '<a href="#version-animals-heading">3 animals</a>' in header(html)
    assert 'id="version-animals-heading"' in html
    assert "vr-signalment" not in header(html)


def test_a_group_shows_its_number_species_and_kind(client, record, ready, releaser, tech):  # noqa: F811
    version = release(releaser, record).version
    group = json.loads(version.content)["groups"][0]
    html = page_of(client, tech, version)
    top = header(html)
    assert f'<span class="vr-id">{group["number"]}</span> {group["name"]}' in top
    assert signalment(top) == [group["species"], group["kind"]]
    seen = facts(glance(html))
    assert seen["No reference interval"].endswith("Alb line, Glu line, Ratio line")


def test_a_pool_shows_its_identifier_and_species_not_its_members(
    client, sources, cs, sup, tech, titre, releaser
):
    target = store(cs, list(sources))
    finish(place(cs, target, set_limit(sup, titre, list(sources)))[0], tech, releaser)
    version = release(releaser, target.accession).version
    pool = json.loads(version.content)["pools"][0]
    top = header(page_of(client, tech, version))
    assert f'Pool <span class="vr-id">{pool["number"]}</span>' in top
    assert signalment(top) == [pool["species"]]
    assert all(specimen.subject.number not in top for specimen in sources)
