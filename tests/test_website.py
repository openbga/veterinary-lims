"""The presentation website (website/, built by tools/website/build.py and published to GitHub
Pages): it builds from this branch, its roadmap page is docs/roadmap.md, and what it promises
visitors matches the repository."""

import html
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SITE_URL = "https://openbga.github.io/veterinary-lims/"
VISIT_COUNTER = "https://plausible.io/js/pa-As5SrVpCQgama4d7wsW_9.js"


def _builder():
    spec = importlib.util.spec_from_file_location("website_build", ROOT / "tools/website/build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = _builder()
FRAME = (ROOT / "website/roadmap/index.html").read_text()
OVERVIEW = (ROOT / "website/index.html").read_text()


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    return builder.build(tmp_path_factory.mktemp("website") / "site")


def test_site_builds_with_every_link_resolved(site):
    """build() checks each local address and fragment; a broken one fails the build."""
    assert (site / "index.html").is_file() and (site / "roadmap" / "index.html").is_file()


def test_site_loads_only_the_shared_visit_counter(site):
    """The site is registered with the visit counter the OpenBGA project sites share: beside its
    structured data, a page carries that counter's loader and the short script that starts it,
    and nothing else is loaded from another site."""
    counter = [f' async src="{VISIT_COUNTER}"', ""]
    for page in sorted(site.rglob("*.html")):
        markup = page.read_text()
        scripts = re.findall(r"<script\b([^>]*)>", markup)
        assert scripts in (counter, [' type="application/ld+json"', *counter]), page
        loaded = re.findall(r'(?:src|href)="((?:https?:)?//[^"]+\.js)"', markup)
        assert loaded == [VISIT_COUNTER], page
        (started,) = re.findall(r"<script>(.*?)</script>", markup, flags=re.S)
        assert "plausible.init()" in started, page


def test_no_other_product_is_named_except_as_a_link_to_it(site):
    """The site's own pages are this product's: a sibling OpenBGA product appears only as a link
    to its own site, and no sibling host or screenshot is left. (The roadmap page shows
    docs/roadmap.md, which names siblings where it ports from them.)"""
    sources = [ROOT / "website/index.html", ROOT / "website/roadmap/index.html"]
    sources += [ROOT / "website/assets/site.css", ROOT / "tools/website/build.py"]
    for source in sources:
        text = source.read_text()
        linked = re.sub(r'<a href="https://openbga\.github\.io/[a-z-]+/">[^<]*</a>', "", text)
        for name in ("Lab Ops", "QM LIMS", "Environmental LIMS", "lab-ops", "qm-lims", "Damson"):
            assert name not in linked, (source.name, name)
    shots = {path.name for path in (site / "assets" / "shots").iterdir()}
    assert {"sign-in-1440.webp", "phone-portal-780.webp"} <= shots
    assert not shots & {"queue-1440.webp", "ticket-1440.webp", "complaint-1440.webp"}


ITEMS = """# Roadmap

Planned work, without dates. See the [product scope](product.md).

## Built

| Area | What is in place |
| --- | --- |
| Clients | Organizations & sites |

## Next

### Receive an accession: its animals

- **Delivers:** an accession numbered at receipt, set with `ACCESSION_PREFIX`.
- **Depends on:** [species](#species).
- **Leaves out:** groups of animals.

### Species

- **Delivers:** species and breeds.
  Continued on a second line.

## Exploring

Not ready to build. Each waits for evidence.

- Reflex rules that order a test from a result.
- Genetics and parentage testing.
"""


def test_roadmap_items_render_as_cards_with_their_fields():
    page = builder.render_roadmap(FRAME, ITEMS)
    assert '<li id="receive-an-accession-its-animals">' in page
    assert (
        "<dt>Delivers</dt><dd>an accession numbered at receipt, set with "
        "<code>ACCESSION_PREFIX</code>.</dd>"
    ) in page
    assert '<dd><a href="#species">species</a>.</dd>' in page
    assert "<dd>species and breeds. Continued on a second line.</dd>" in page
    assert "<li>Genetics and parentage testing.</li>" in page
    assert "Organizations &amp; sites" in page
    # Links to other documents lead to the file on the main branch.
    assert 'href="https://github.com/openbga/veterinary-lims/blob/main/docs/product.md"' in page


def test_roadmap_preserves_the_column_labels_when_rows_stack_on_a_phone():
    page = builder.render_roadmap(
        FRAME,
        '## Built\n\n| ID | Title | "Decision" & reason |\n'
        "| --- | --- | --- |\n| 1 | Test | Ready |",
    )
    assert '<td data-label="Title">Test</td>' in page
    assert '<td data-label="&quot;Decision&quot; &amp; reason">Ready</td>' in page


def test_roadmap_summary_names_each_stage_and_counts_the_rest():
    many = "## Next\n\n" + "\n\n".join(f"### Item {n}\n\n- **Delivers:** x." for n in range(9))
    page = builder.render_roadmap(FRAME, ITEMS.split("## Next")[0] + many)
    board = page.split('aria-label="Roadmap at a glance">')[1].split("</nav>")[0]
    assert "<li>Clients</li>" in board  # a stage without items lists its table's first column
    assert '<li><a href="#item-5">Item 5</a></li>' in board and "Item 6" not in board
    assert '<li class="more"><a href="#next">and 3 more</a></li>' in board
    index = page.split('<details class="feature-index">')[1].split("</details>")[0]
    assert re.findall(r'href="#([^"]+)"', index) == [f"item-{n}" for n in range(9)]
    assert '<details class="feature-index">' not in builder.render_roadmap(FRAME, ITEMS)
    # A stage with neither shows its opening sentence.
    assert "<p>Not ready to build.</p>" in builder.render_roadmap(FRAME, ITEMS)


def test_built_workflows_are_reachable_from_the_roadmap_index(site):
    _, sections = builder.parse_roadmap((ROOT / "docs/roadmap.md").read_text())
    built = next(section for section in sections if section.slug == "built")
    page = (site / "roadmap" / "index.html").read_text()
    board = page.split('aria-label="Roadmap at a glance">')[1].split("</nav>")[0]
    assert built.items
    for topic in built.items:
        assert f'href="#{topic.slug}"' in board
    assert 'href="#roadmap-index"' in page


def test_roadmap_metadata_describes_the_canonical_page(site):
    page = (site / "roadmap" / "index.html").read_text()
    canonical = SITE_URL + "roadmap/"
    assert f'<link rel="canonical" href="{canonical}">' in page
    assert f'<meta property="og:url" content="{canonical}">' in page
    title = re.search(r"<title>([^<]+)</title>", page)[1]
    description = re.search(r'<meta name="description" content="([^"]+)">', page)[1]
    assert f'<meta property="og:title" content="{title}">' in page
    assert f'<meta property="og:description" content="{description}">' in page
    assert f'<meta name="description" content="{description}">' not in OVERVIEW


@pytest.mark.parametrize(
    "markdown, message",
    [
        ("## Next\n\n#### Too deep\n", "use ## for a section"),
        ("## Next\n\n- one\n  - nested\n", "keep lists flat"),
        ("## Next\n\n| A | B |\n| --- | --- |\n| only one |\n", "same number of cells"),
        ("## Next\n\nSee [the plan](missing.md).\n", "not a file in this project"),
        ("## Notes\n\nNothing staged.\n", "none of the sections"),
    ],
)
def test_roadmap_the_page_cannot_show_is_refused(markdown, message):
    with pytest.raises(builder.SiteError, match=message):
        builder.render_roadmap(FRAME, markdown)


def test_broken_local_links_fail_the_check(tmp_path):
    (tmp_path / "index.html").write_text(
        '<a href="missing/">x</a><a href="#nowhere">y</a><img src="https://example.invalid/a.png">'
    )
    with pytest.raises(builder.SiteError) as error:
        builder.check_site(tmp_path)
    assert "missing/ leads to no file" in str(error.value)
    assert "#nowhere names an id" in str(error.value)
    assert "example.invalid" not in str(error.value)


def test_overview_lists_the_next_items_in_the_roadmaps_order(site):
    """The journey built next is the roadmap's Next section, in its order, each step a link to
    its card; the overview has no list of its own to keep in step."""
    text = (ROOT / "docs/roadmap.md").read_text()
    page = (site / "index.html").read_text()
    assert page == builder.render_next(OVERVIEW, text)
    _, sections = builder.parse_roadmap(text)
    upcoming = next(section for section in sections if section.slug == "next")
    if not upcoming.items:
        assert '<ol class="journey"' not in page
        assert builder._summary(upcoming) in page
        assert "<!-- roadmap:" not in page
        # Preserve the populated roadmap contract even between development priorities.
        _, sections = builder.parse_roadmap(ITEMS)
        upcoming = next(section for section in sections if section.slug == "next")
        page = builder.render_next(OVERVIEW, ITEMS)
    journey = page.split('<ol class="journey"')[1].split("</ol>")[0]
    assert re.findall(r'href="roadmap/#([^"]+)"', journey) == [item.slug for item in upcoming.items]
    assert "<!-- roadmap:" not in page
    # The line ends at the last step of the first column.
    rows = (len(upcoming.items) + 1) // 2
    assert f'style="--rows: {rows}"' in journey and journey.count('class="column-end"') == 1
    with pytest.raises(builder.SiteError, match="Next section with items"):
        builder.render_next(OVERVIEW, ITEMS.split("## Next")[0])


def test_next_can_be_empty_or_explain_why_without_an_empty_list_or_unescaped_markup():
    base = ITEMS.split("## Next")[0] + "## Next\n\n"
    for explanation, expected in (
        ("", "No further feature has been selected yet."),
        ("Discussing checks & controls. See [Later](#later).", "Discussing checks &amp; controls."),
    ):
        page = builder.render_next(OVERVIEW, base + explanation)
        assert f"<p>{expected}</p>" in page
        assert '<ol class="journey"' not in page
        assert "<!-- roadmap:" not in page


def test_each_capability_says_built_or_planned_and_planned_ones_link_to_the_roadmap():
    tiles = re.findall(r"<li>\s*<span class=\"mark mark-(\w+)\">(.*?)</li>", OVERVIEW, re.S)
    # Every Planned tile may have shipped; each tile is still one or the other.
    kinds = {kind for kind, _ in tiles}
    assert "built" in kinds and kinds <= {"built", "planned"}
    status = {re.search(r"<h3>(.*?)</h3>", tile)[1]: kind for kind, tile in tiles}
    assert status["Versioned reports"] == "built"
    assert status["Monthly laboratory indicators"] == "built"
    assert status["Reports in the client portal"] == "built"
    for kind, tile in tiles:
        links = re.findall(r'href="roadmap/#[^"]+"', tile)
        assert (kind == "planned") == bool(links), tile


def test_overview_links_to_the_demo_and_paid_hosting():
    assert 'href="https://openbga-veterinary-lims.onrender.com/"' in OVERVIEW
    assert 'href="https://bgasoft.com/openbga/#hosting"' in OVERVIEW


def test_structured_data_says_the_software_is_free_and_agpl(site):
    block = re.search(r'<script type="application/ld\+json">(.*?)</script>', OVERVIEW, re.S)
    data = json.loads(block[1])
    assert data["@type"] == "SoftwareApplication" and data["name"] == "OpenBGA Veterinary LIMS"
    assert data["isAccessibleForFree"] is True
    description = re.search(r'<meta name="description" content="([^"]+)">', OVERVIEW)[1]
    assert data["description"] == html.unescape(description)
    assert f'<meta property="og:description" content="{description}">' in OVERVIEW
    assert data["author"] == {
        "@type": "Organization",
        "name": "BGASoft Inc.",
        "url": "https://bgasoft.com",
    }
    assert data["offers"] == {"@type": "Offer", "price": "0", "priceCurrency": "USD"}
    assert data["license"] == "https://spdx.org/licenses/AGPL-3.0-only.html"
    assert 'license = "AGPL-3.0-only"' in (ROOT / "pyproject.toml").read_text()
    assert data["url"] == SITE_URL
    for key in ("image", "screenshot"):
        assert data[key].startswith(SITE_URL)
        assert (site / data[key].removeprefix(SITE_URL)).is_file(), data[key]


def test_trial_commands_are_the_readme_commands():
    """The overview repeats the Docker trial from the README; the two must not drift apart."""
    block = re.search(r"<pre><code>(.*?)</code></pre>", OVERVIEW, re.S)[1]
    commands = html.unescape(re.sub(r"<[^>]+>", "", block)).replace("\\\n  ", "")
    readme = (ROOT / "README.md").read_text()
    for line in commands.splitlines():
        assert line in readme, line
    for account in re.findall(r"<code>(demo_\w+)</code>", OVERVIEW):
        assert f"`{account}`" in readme, account
