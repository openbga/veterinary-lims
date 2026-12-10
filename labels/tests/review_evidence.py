"""Read the reviewer's evidence in a checkout of any depth, including after a squash merge."""

import hashlib
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = Path(__file__).with_name("review_originals")


def verified_original(revision, name):
    """Verify the adoption against its digest and any original Git and archive bytes available."""
    digests = {
        entry: digest
        for digest, entry in (
            line.split() for line in (ARCHIVE / "adopted.sha256").read_text().splitlines()
        )
    }
    entry = f"{revision}:tests/{name}"
    path = ARCHIVE / (name + ".txt")
    if not path.exists():
        # An unchanged adoption is already shipped verbatim in the collected suite.
        path = ROOT / "tests" / name
    data = path.read_bytes()
    assert hashlib.sha256(data).hexdigest() == digests[entry], name

    external = os.environ.get("LABEL_REVIEW_ORIGINALS")
    if (ROOT / ".git").exists():
        known = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}"],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
        )
        if known.returncode == 0:
            assert subprocess.check_output(["git", "show", entry], cwd=ROOT) == data
        if not external:
            common = subprocess.check_output(
                ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                cwd=ROOT,
                text=True,
            )
            folder = Path(common.strip()).parent / ".local/review-history/2026-12-08-labels"
            if folder.is_dir():
                external = folder
    if external:
        assert (Path(external) / name).read_bytes() == data
    return data
