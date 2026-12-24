"""Acceptance of the adopted evidence and the notices shipped with the PDF library."""

import difflib
import hashlib
import re
from importlib.metadata import distribution
from pathlib import Path

import pytest

from labels.tests.review_evidence import ROOT, verified_original

# Ruled (CI review evidence): verify the adoption bytes in shallow and squashed checkouts.
FILES = ("access", "camera", "history", "packaging", "pdf", "upgrade")


@pytest.mark.parametrize("part", FILES)
def test_adoption_matches_archive_and_every_changed_hunk_carries_a_ruling(part):
    filename = f"test_independent_labels_{part}.py"
    original = verified_original("122df77", filename)
    new = (ROOT / "tests" / filename).read_bytes()
    hunks = []
    for line in difflib.unified_diff(original.decode().splitlines(), new.decode().splitlines()):
        if line.startswith("@@"):
            hunks.append([line])
        elif hunks:
            hunks[-1].append(line)
    # Ruled (26): only the exact deployment test with its scoped predecessor schemas may
    # carry this additional ruling. The assertions and archived originals are retained.
    # Ruled (26, enter results): the same test, also scoped away from the results app.
    # Ruled (26, reports): the same test, also seeded without the reports example.
    # Ruled (26, submission requests): the same test, also scoped away from submissions.
    # Ruled (34): the same test, also scoped away from the custody app.
    # Ruled (26, billing): the same test, also seeded without the billing app.
    # Ruled (26, runs): the same test, also scoped away from the runs app.
    scoped_upgrade = part == "upgrade" and hashlib.sha256(new).hexdigest() == (
        "68c6c70fbb5f4b05e2e502c28a654ee31e2ed1ec8fcbb75148ea8abe360f6d34"
    )
    # Ruled (scan card): a scan shows the specimen as a card instead of redirecting to its page, so
    # the access checks read the card's Open specimen link. No other part may carry this ruling.
    rulings = r"L12|Question 1|revision 0" + (r"|scan card" if part == "access" else "")
    unmarked = [
        "\n".join(hunk)
        for hunk in hunks
        # Ruled (revision 0): the adopted cases that posted 0 for the default carry this marker too.
        if not any(
            re.search(rf"Ruled \((?:{rulings})\)", line)
            or (scoped_upgrade and line.startswith("+") and "Ruled (26)" in line)
            for line in hunk
        )
    ]
    assert not unmarked, "\n".join(unmarked)


def test_reportlab_font_families_have_project_notices():
    package = distribution("reportlab")
    fonts = Path(package.locate_file("reportlab/fonts"))
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text().casefold()
    for filename in (
        "bitstream-vera-license.txt",
        "DarkGarden-copying.txt",
        "DarkGarden-copying-gpl.txt",
    ):
        assert (fonts / filename).stat().st_size and filename.casefold() in notices
    assert "bitstream vera" in notices and "darkgarden" in notices
    missing = []
    for afm in sorted(fonts.glob("*.afm")):
        metrics = afm.read_text(encoding="latin-1")
        family = re.search(r"^FamilyName (.+)$", metrics, re.MULTILINE)[1].strip()
        assert re.search(r"^Notice .+", metrics, re.MULTILINE), afm.name
        if not any(
            re.search(r"\b" + re.escape(name) + r"\b", notices)
            for name in (family.casefold(), family.replace(" ", "").casefold(), afm.name.casefold())
        ):
            missing.append(family)
    assert not missing, f"Wheel families unnamed in notices: {sorted(set(missing))}"
