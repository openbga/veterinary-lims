"""Acceptance of the adopted evidence and the notices shipped with the PDF library."""

import difflib
import os
import re
import subprocess
from importlib.metadata import distribution
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FILES = ("access", "camera", "history", "packaging", "pdf", "upgrade")


def original_folder():
    if folder := os.environ.get("LABEL_REVIEW_ORIGINALS"):
        return Path(folder)
    common = subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT, text=True
    )
    return Path(common.strip()).parent / ".local/review-history/2026-12-08-labels"


@pytest.mark.parametrize("part", FILES)
def test_adoption_matches_archive_and_every_changed_hunk_carries_a_ruling(part):
    filename = f"test_independent_labels_{part}.py"
    original = (original_folder() / filename).read_bytes()
    first_commit = subprocess.check_output(["git", "show", f"122df77:tests/{filename}"], cwd=ROOT)
    assert first_commit == original, filename
    new = (ROOT / "tests" / filename).read_bytes()
    hunks = []
    for line in difflib.unified_diff(original.decode().splitlines(), new.decode().splitlines()):
        if line.startswith("@@"):
            hunks.append([line])
        elif hunks:
            hunks[-1].append(line)
    unmarked = [
        "\n".join(hunk)
        for hunk in hunks
        # Ruled (revision 0): the adopted cases that posted 0 for the default carry this marker too.
        if not any(re.search(r"Ruled \((?:L12|Question 1|revision 0)\)", line) for line in hunk)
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
