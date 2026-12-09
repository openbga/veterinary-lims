"""Archive provenance, marked adaptations, and fresh-process PDF bytes."""

import ast
import difflib
import hashlib
import os
import re
import subprocess
import sys

import pypdfium2 as pdfium
import pytest
from test_independent_labels_pdf import PDF_SCRIPT
from test_verify_labels_round import ROOT, original_folder


@pytest.mark.parametrize("part", ["artifacts", "claims", "recovery", "revision"])
def test_round_two_archive_and_scope_of_adaptations(part):
    name = f"test_verify2_labels_{part}.py"
    source = (original_folder() / name).read_bytes()
    assert subprocess.check_output(["git", "show", f"b7c2661:tests/{name}"], cwd=ROOT) == source
    current = (ROOT / "tests" / name).read_bytes()

    def test_bodies(data):
        return {
            node.name: ast.dump(node)
            for node in ast.parse(data).body
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
        }

    before, after = test_bodies(source), test_bodies(current)
    assert before.keys() == after.keys()
    changed = {name for name in before if before[name] != after[name]}
    assert (
        changed
        == {
            "artifacts": {"test_round_one_verification_files_adopted_with_only_ruled_changes"},
            "claims": set(),
            "recovery": {"test_no_ticks_after_sign_in"},
            "revision": {
                "test_only_the_current_drawn_version_can_save",
                "test_notice_predicts_result_of_submitting_recovered_default",
                "test_in_flight_form_for_an_unchanged_saved_size_can_still_save",
                "test_stale_round_two_form_is_refused_if_previous_process_handles_post",
            },
        }[part]
    )
    if part == "claims":
        assert current == source
        return
    marker = "Ruled (recovered print)" if part == "recovery" else "Ruled (revision 0)"
    lines = current.decode().splitlines()
    hunks = []
    for line in difflib.unified_diff(source.decode().splitlines(), lines):
        if line.startswith("@@"):
            hunks.append([line])
        elif hunks:
            hunks[-1].append(line)
    # The revision marker immediately above the final two cases explicitly covers both.
    section = next(
        (i for i, s in enumerate(lines, 1) if marker in s and "two cross-version cases" in s), None
    )
    for header, *changes in hunks:
        first_line = int(re.search(r"[+]([0-9]+)", header)[1])
        if part == "revision" and section and first_line >= section:
            assert any(
                "test_stale_round_two_form" in line or "test_in_flight_form" in line
                for line in lines[section : first_line + 4]
            )
        else:
            assert any(line.startswith("+") and marker in line for line in changes), header


def test_identical_pdf_for_combined_host_overrides_and_distinct_epochs():
    expected = None
    # The two independent setting toggles also run in the adopted suite. Cross them here
    # with a different epoch for each process and a clean reference with all three unset.
    for ascii_readable, embed, epoch in (
        (None, None, None),
        ("0", "0", "0"),
        ("0", "1", "978307200"),
        ("1", "0", "1700000000"),
        ("1", "1", "1893456000"),
    ):
        env = os.environ.copy()
        for key, value in {
            "RL_ttfAsciiReadable": ascii_readable,
            "RL_std14Embed": embed,
            "SOURCE_DATE_EPOCH": epoch,
        }.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        data = subprocess.check_output([sys.executable, "-c", PDF_SCRIPT], env=env)
        with pdfium.PdfDocument(data) as document:
            assert len(document) == 2
            assert all(
                page.get_textpage().get_text_range().splitlines()
                == ["26-000123-1", "Éclair", "Serum"]
                for page in document
            )
        if expected is None:
            expected = data
        assert data == expected, (ascii_readable, embed, epoch, hashlib.sha256(data).hexdigest())
