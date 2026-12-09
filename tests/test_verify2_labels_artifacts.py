"""Round-two evidence for adoption, the PDF environment, stock wording and font notices."""

import difflib
import hashlib
import json
import os
import subprocess
import sys
from importlib.metadata import distribution

import pypdfium2 as pdfium
import pytest
from django.urls import reverse
from test_independent_labels_pdf import PDF_SCRIPT

from labels.tests.conftest import *  # noqa: F403
from labels.tests.review_evidence import ROOT, verified_original


@pytest.mark.parametrize("part", ["camera", "forms", "history", "pdf", "round"])
def test_round_one_verification_files_adopted_with_only_ruled_changes(part):
    name = f"test_verify_labels_{part}.py"
    # Ruled (CI review evidence): the portable archive pins the first adoption.
    original = verified_original("5e03294", name)
    current = (ROOT / "tests" / name).read_bytes()
    if part not in ("forms", "history", "round"):  # Ruled (revision 0): round's marker set too
        assert current == original
        return
    diff = difflib.unified_diff(original.decode().splitlines(), current.decode().splitlines())
    hunks = []
    for line in diff:
        if line.startswith("@@"):
            hunks.append([])
        elif hunks:
            hunks[-1].append(line)
    # Ruled (revision 0): the third round adapts the cases that posted 0 for the default
    # ("Ruled (revision 0)") and the print page's default ticks ("Ruled (recovered print)").
    if part == "round":
        # Only the first hunk moves the archive lookup into the portable evidence helper.
        assert any(
            line.startswith("+") and "Ruled (CI review evidence)" in line for line in hunks.pop(0)
        )
    markers, count = {
        "forms": (("Ruled (revision 0)", "Ruled (recovered print)"), 11),
        "history": (("Ruled (L07)", "Ruled (revision 0)"), 2),
        "round": (("Ruled (revision 0)",), 1),
    }[part]
    assert len(hunks) == count
    for hunk in hunks:
        assert any(
            line.startswith("+") and any(marker in line for marker in markers) for line in hunk
        ), hunk


@pytest.mark.parametrize(
    "setting",
    ["useA85", "pageCompression", "invariant", "pdfMultiLine", "ttfAsciiReadable", "std14Embed"],
)
def test_fresh_processes_print_identical_label_bytes(setting):
    outputs = []
    for value in ("0", "1"):
        env = dict(os.environ, SOURCE_DATE_EPOCH="1700000000", **{f"RL_{setting}": value})
        data = subprocess.check_output([sys.executable, "-c", PDF_SCRIPT], env=env)
        with pdfium.PdfDocument(data) as doc:
            assert len(doc) == 2
            for page in doc:
                assert page.get_textpage().get_text_range().splitlines() == [
                    "26-000123-1",
                    "Éclair",
                    "Serum",
                ]
        outputs.append((len(data), hashlib.sha256(data).hexdigest()))
    assert outputs[0] == outputs[1], (setting, outputs)


def test_wheel_font_inventory_identifies_individual_files_and_notice_locations():
    directory = distribution("reportlab").locate_file("reportlab/fonts")
    notice = next(
        line
        for line in (ROOT / "THIRD_PARTY_NOTICES.md").read_text().splitlines()
        if line.startswith("| Fonts in the ReportLab wheel")
    )
    for file in directory.iterdir():
        if file.suffix in (".afm", ".pfb"):
            assert f"`{file.stem}`" in notice or f"`{file.name}`" in notice, file.name
        elif file.suffix in (".ttf", ".sfd"):
            assert f"`{file.name}`" in notice, file.name
    for location in (
        "bitstream-vera-license.txt",
        "DarkGarden-copying.txt",
        "DarkGarden-copying-gpl.txt",
        "header of `callig15.pfb`",
        "`Notice` line",
        "header of the outline",
    ):
        assert location in notice


@pytest.mark.django_db
def test_stock_size_page_and_help_describe_the_checked_identifier(client, sup):
    client.force_login(sup)
    page = client.get(reverse("labels:size"))
    assert page.status_code == 200
    help_text = json.loads((ROOT / "docs/pages/labels/labels-size.json").read_text())
    for text in (page.content.decode(), " ".join(help_text["good_to_know"])):
        for detail in (
            "prefix",
            "year",
            "six-digit sequence",
            "place up to 99",
            "longer identifier",
            "print is refused",
            "Choose a larger label size",
        ):
            assert detail in text
