"""The staff CSV entry points, downloads, preview handoff and server-enforced decisions."""

import base64

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from animals.models import Species
from catalog import csv_format, importing
from catalog.models import Unit
from core.models import AuditEvent

from .test_catalog_csv import example, file_rows, pack

pytestmark = pytest.mark.django_db


def download(kind, action="export"):
    return reverse("catalog:csv-file", args=[kind, action])


def upload(kind):
    return reverse("catalog:csv-import", args=[kind])


def post(client, kind, data):
    return client.post(upload(kind), {"file": SimpleUploadedFile("invented.csv", data)})


@pytest.mark.parametrize("role", ["admin", "supervisor"])
def test_keeper_can_reach_every_kind_and_only_the_two_file_types(client, make_user, role):
    client.force_login(make_user("csv-reader", role))
    page = client.get(reverse("catalog:csv"))
    assert page.status_code == 200
    for kind, fmt in csv_format.FORMATS.items():
        assert upload(kind).encode() in page.content
        form = client.get(upload(kind))
        assert form.status_code == 200 and fmt.schema.encode() in form.content
        for action in ("starter", "export"):
            response = client.get(download(kind, action))
            assert response.status_code == 200
            assert response["Content-Type"].startswith("text/csv")
            assert "attachment" in response["Content-Disposition"]
            assert "no-store" in response["Cache-Control"]
            assert response["X-Content-Type-Options"] == "nosniff"
            assert response.content.decode("utf-8-sig").splitlines()[0] == ",".join(fmt.columns)
            assert len(file_rows(response.content)) == int(action == "starter")
    assert client.get(download("units", "other")).status_code == 404
    assert client.get(upload("animals")).status_code == 404
    assert client.post(download("units")).status_code == 405


@pytest.mark.parametrize(
    "role", ["technologist", "billing", "client_services", "pathologist", "portal", "superuser"]
)
def test_others_cannot_read_preview_confirm_or_download(client, make_user, clinic, keeper, role):
    if role == "portal":
        actor = make_user("viewer", client=clinic)
    elif role == "superuser":
        actor = make_user("viewer", is_staff=True, is_superuser=True)
    else:
        actor = make_user("viewer", role)
    data = csv_format.write_file("units", starter=True)
    token = importing.preview_file(actor=keeper, kind="units", data=data).token
    client.force_login(actor)
    for url in (
        reverse("catalog:csv"),
        upload("units"),
        download("units"),
        download("units", "starter"),
    ):
        assert client.get(url).status_code == 403
    assert post(client, "units", data).status_code == 403
    assert (
        client.post(
            upload("units"), {"token": token, "payload": base64.b64encode(data).decode()}
        ).status_code
        == 403
    )
    assert not Unit.objects.exists()


def test_complete_file_without_script_refusals_replay_reason_and_expiry(
    client, keeper, monkeypatch
):
    client.force_login(keeper)
    bad = client.post(upload("species"), {"payload": "\u03a9", "token": "bad"})
    assert bad.status_code == 200 and b"Choose the file" in bad.content
    assert b"Split the CSV" in post(client, "species", b"a" * (csv_format.MAX_BYTES + 1)).content
    data = pack([example("species", common_name="<script>X</script>")])
    refused = post(
        client,
        "species",
        pack([example("species"), example("species", code="OTHER", group="missing")]),
    )
    assert b"Rows refused" in refused.content and b">Import file</button>" not in refused.content
    assert not refused.context["confirm"] and not refused.context["preview"].token
    assert not Species.objects.exists()
    preview = post(client, "species", data)
    assert b"Ready to import" in preview.content and b"<script>X" not in preview.content
    assert b"&lt;script&gt;X" in preview.content and not Species.objects.exists()
    fields = preview.context["form"].initial
    with monkeypatch.context() as patch:
        patch.setattr(importing, "TOKEN_MAX_AGE", -1)
        expired = client.post(upload("species"), fields)
        assert importing.STALE.encode() in expired.content and not Species.objects.exists()
    response = client.post(upload("species"), fields)
    assert response.status_code == 302 and response.url == reverse("catalog:csv")
    event = AuditEvent.objects.get(action=importing.SUMMARY_ACTION)
    assert (
        event.request_ref
        and event.request_ref == AuditEvent.objects.get(action="species.created").request_ref
    )
    assert b"No changes" in post(client, "species", data).content
    correction = post(client, "species", pack([example("species", common_name="Changed")]))
    assert b"Reason for changes" in correction.content
    form = correction.context["form"]
    required = client.post(upload("species"), form.initial)
    assert required.context["form"].errors["reason"]
    assert Species.objects.get().common_name == "<script>X</script>"
    corrected = client.post(upload("species"), {**form.initial, "reason": "Updated name"})
    assert corrected.status_code == 302 and Species.objects.get().common_name == "Changed"


def test_oversize_download_warns_and_still_exports_every_row(client, keeper, monkeypatch):
    client.force_login(keeper)
    for i in range(2):
        Unit.objects.create(code=f"U{i}", symbol=f"ex{i}")
    monkeypatch.setattr(csv_format, "MAX_ROWS", 1)
    response = client.get(download("units"), follow=True)
    assert b"Download complete export" in response.content
    assert b"Split this file between complete records" in response.content
    complete = client.get(response.context["complete_url"])
    assert [r["code"] for r in file_rows(complete.content)] == ["U0", "U1"]
    big = pack([example("tests", components="x" * 140000)])
    assert "by hand" in csv_format.export_warning("tests", big)
    assert csv_format.parse("tests", big).file_errors


def test_preview_distinguishes_same_day_intervals_and_new_component_details(client, keeper):
    import json

    from catalog.models import Section

    from .test_catalog_csv import apply, export

    client.force_login(keeper)
    Section.objects.create(code="EXAMPLE", name="Example section")
    for kind in csv_format.FORMATS:
        apply(keeper, kind, csv_format.write_file(kind, starter=True))

    row = file_rows(export(keeper, "tests"))[0]
    lines = json.loads(row["components"])
    lines.append({**lines[0], "code": "B", "name": "Next example", "order": 2})
    row["components"] = json.dumps(lines)
    preview = post(client, "tests", pack([row]))
    assert preview.context["confirm"]
    for text in ("B component", "kind = numeric", "unit = exU", "decimals = 2", "order = 2"):
        assert text.encode() in preview.content
    one = example("intervals", source="Current citation")
    two = example("intervals", occurrence=2, source="Replacement")
    preview = post(client, "intervals", pack([one, two]))
    assert preview.context["confirm"]
    assert b"Example breed" in preview.content
    assert b"Occurrence 1" in preview.content and b"Occurrence 2" in preview.content
