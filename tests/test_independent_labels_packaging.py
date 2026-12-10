"""Check the specimen label assets and package metadata without a database or network."""

import tomllib
from hashlib import file_digest
from importlib.metadata import distribution
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LABEL_RENDERING_PACKAGES = {"reportlab", "segno", "python-barcode"}
LABEL_TEST_TOOLS = {"zxing-cpp", "pypdfium2"}

# Hashes of the files inside the official TrueType release, independently verified against
# the release archive's SHA-256 at https://dejavu-fonts.github.io/Download.html.
DEJAVU_FILES = [
    ("DejaVuSansCondensed.ttf", "8550cd5ca1acb65a8fc7877c46939cd0b4d909f8e7bc1e24716873d918c5e549"),
    (
        "DejaVuSansCondensed-Bold.ttf",
        "38098d0b8edd8430a0f53fb2831b5d36037563a998a620d3c87a4d7591766d20",
    ),
    ("LICENSE", "7a083b136e64d064794c3419751e5c7dd10d2f64c108fe5ba161eae5e5958a93"),
]


@pytest.fixture(scope="module")
def locked_packages():
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    return {package["name"]: package for package in lock["package"]}


@pytest.mark.parametrize(("filename", "expected"), DEJAVU_FILES)
def test_label_font_files_match_the_upstream_release(filename, expected):
    with (ROOT / "labels" / "fonts" / filename).open("rb") as asset:
        assert file_digest(asset, "sha256").hexdigest() == expected


def test_label_dependencies_are_in_the_intended_installation_groups(locked_packages):
    application = locked_packages["veterinary-lims"]
    runtime = {package["name"]: package for package in application["dependencies"]}
    assert LABEL_RENDERING_PACKAGES <= runtime.keys()
    assert all(not runtime[name].get("extra") for name in LABEL_RENDERING_PACKAGES)
    assert LABEL_TEST_TOOLS.isdisjoint(runtime)

    dev = {package["name"] for package in application["dev-dependencies"]["dev"]}
    assert LABEL_TEST_TOOLS <= dev

    reportlab_dependencies = {item["name"] for item in locked_packages["reportlab"]["dependencies"]}
    assert {"charset-normalizer", "pillow"} <= reportlab_dependencies


@pytest.mark.parametrize("name", sorted(LABEL_RENDERING_PACKAGES))
def test_label_rendering_packages_use_platform_independent_wheels(name):
    wheel = distribution(name).read_text("WHEEL")
    assert wheel is not None
    assert "Root-Is-Purelib: true" in wheel.splitlines()
    assert "Tag: py3-none-any" in wheel.splitlines()


@pytest.mark.parametrize(
    ("name", "license_name"),
    [
        ("reportlab", "LICENSE"),
        ("segno", "LICENSE"),
        ("python-barcode", "LICENCE"),
        ("charset-normalizer", "LICENSE"),
        ("zxing-cpp", "LICENSE"),
        ("pypdfium2", "LICENSES/BSD-3-Clause.txt"),
        ("pypdfium2", "LICENSES/Apache-2.0.txt"),
        ("pypdfium2", "BUILD_LICENSES/pdfium.txt"),
    ],
)
def test_label_wheels_keep_their_license_files(name, license_name, locked_packages):
    package = distribution(name)
    assert package.version == locked_packages[name]["version"]
    entry = next(
        (
            path
            for path in package.files or ()
            if path.parts[0].endswith(".dist-info")
            and "/".join(path.parts[1:]) == f"licenses/{license_name}"
        ),
        None,
    )
    assert entry is not None, f"{name} does not list its {license_name}"
    assert package.locate_file(entry).stat().st_size > 0


def test_container_includes_the_label_fonts_and_redistribution_notices():
    rules = set((ROOT / ".dockerignore").read_text().splitlines())
    assert {"!labels/fonts/*.ttf", "!labels/fonts/LICENSE", "!THIRD_PARTY_NOTICES.md"} <= rules

    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text().lower()
    expected = (
        LABEL_RENDERING_PACKAGES | LABEL_TEST_TOOLS | {"charset-normalizer", "labels/fonts/license"}
    )
    assert all(name in notices for name in expected)
