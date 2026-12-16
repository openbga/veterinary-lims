"""Read the actual PDF and check signature binding, private delivery and download accounting."""

import pytest
from django.db import DatabaseError

from core import access, signoffs
from core.models import AccessKind, AccessRecord, SignOff
from custody import pdf
from custody.chain import INVALID
from reports.tests.conftest import pdf_text

from .examples import signed, url

pytestmark = [pytest.mark.django_db, pytest.mark.confirmation]


def downloads():
    return AccessRecord.objects.filter(kind=AccessKind.FILE, object_type="custody.legalcase")


def test_multipage_private_file_lists_every_signature_and_preserves_original(
    client, marked, specimen, cs, add
):
    cs.first_name = "Signed"
    cs.save(update_fields=["first_name"])
    client.force_login(cs)
    record = url("record", marked, specimen)
    extra = add()
    event = signed(client, record, seal="EX<01> & 嵐")
    signatures = [event.signature]
    for number in range(2, 7):
        event = signed(
            client,
            url("correct", marked, specimen, event),
            seal=f"EX-{number}",
            reason=f"Correction {number} " + "Synthetic reason. " * 40,
        )
        signatures.append(event.signature)
    cs.first_name = "Renamed"
    cs.save(update_fields=["first_name"])
    path = url("pdf", marked)
    assert client.head(path).status_code == 405
    assert not downloads().exists()
    response = client.get(path)
    assert response.status_code == 200 and response["Content-Type"] == "application/pdf"
    assert f"custody-{marked.accession.number}.pdf" in response["Content-Disposition"]
    assert response["Content-Disposition"].startswith("attachment")
    assert "private" in response["Cache-Control"] and "no-store" in response["Cache-Control"]
    assert "sandbox" in response["Content-Security-Policy"]
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Cross-Origin-Resource-Policy"] == "same-origin"
    assert downloads().get().account == cs and downloads().get().object_id == str(marked.pk)
    pages = pdf_text(response.content)
    assert len(pages) >= 2
    for number, page in enumerate(pages, 1):
        assert marked.accession.number in page and f"Page {number} of {len(pages)}" in page
    text = "\n".join(pages)
    for part in (
        "Sky Example",
        "Lee Example",
        "Signed (cs)",
        "Client services",
        "EX<01> & [U+5D50]",
        "Corrects entry 1",
        "Correction 6",
        "EX-6",
        "Transfer time",
        "Signed:",
        extra.code,
        "No transfers recorded.",
        specimen.code,
    ):
        assert part in text
    assert "Renamed" not in text
    assert "End of custody record" in pages[-1]
    for sig in signatures:
        assert sig.checksum in text


@pytest.mark.parametrize("mismatch", ["checksum", "facts", "event", "signer", "meaning"])
def test_no_history_form_or_file_when_signature_not_intact_or_bound(
    client, marked, specimen, cs, monkeypatch, mismatch
):
    client.force_login(cs)
    path = url("record", marked, specimen)
    event = signed(client, path)
    original = SignOff.from_db

    def damaged(*args):
        row = original(*args)
        if mismatch == "checksum":
            row.checksum = "f" * 64
            assert not signoffs.intact(row)
            return row
        facts = signoffs.signed(row)["record"]
        if mismatch == "facts":
            facts["seal"] = "Changed after signing"
        if mismatch == "event":
            row.record_id += 1
        if mismatch == "signer":
            row.signed_by_id += 1
        if mismatch == "meaning":
            row.meaning = "reviewed"
        row.content = signoffs._content(
            record_type=row.record_type,
            record_id=row.record_id,
            facts=facts,
            meaning=row.meaning,
            signer={
                "id": row.signed_by_id,
                "name": row.signer_name,
                "username": row.signer_username,
                "roles": row.signer_roles,
            },
            signed_at=row.signed_at,
        )
        row.checksum = signoffs.checksum_of(row.content)
        assert signoffs.intact(row)
        return row

    monkeypatch.setattr(SignOff, "from_db", staticmethod(damaged))
    monkeypatch.setattr(
        pdf, "render", lambda *_: pytest.fail("unverified history reached renderer")
    )
    for target in (
        url("detail", marked),
        path,
        url("correct", marked, specimen, event),
        url("pdf", marked),
    ):
        response = client.get(target)
        assert response.status_code == 409 and INVALID in response.content.decode()
        assert "Sky Example" not in response.content.decode()
    assert not downloads().exists()


def test_refused_pdf_and_access_write_failure_send_no_file(client, marked, cs, monkeypatch):
    client.force_login(cs)
    with monkeypatch.context() as patch:
        patch.setattr(pdf, "MAX_PDF_BYTES", 1)
        result = client.get(url("pdf", marked))
        assert result.status_code == 409 and pdf.FAILED in result.content.decode()
    assert not downloads().exists()

    def fail(*args):
        raise DatabaseError("Access record unavailable")

    monkeypatch.setattr(access, "write", fail)
    with pytest.raises(DatabaseError, match="Access record unavailable"):
        client.get(url("pdf", marked))


def test_adjacent_spaces_in_parties_and_seals_stay_distinct_on_page_and_pdf(
    client, marked, specimen, cs
):
    import pypdfium2

    client.force_login(cs)
    entries = {"handed_by": "Sky  Example", "handed_to": "Lee  Example"}
    first = signed(client, url("record", marked, specimen), seal="SYN A Z", **entries)
    signed(
        client,
        url("correct", marked, specimen, first),
        seal="SYN  A Z",
        reason="Missing space",
        **entries,
    )
    html = client.get(url("detail", marked)).content.decode()
    for literal in (*entries.values(), "SYN A Z", "SYN  A Z"):
        assert f'class="vr-verbatim">{literal}<' in html
    # Text extraction alone may normalize spacing. The final Z must actually be farther right.
    with pypdfium2.PdfDocument(client.get(url("pdf", marked)).content) as pdf:
        page = pdf[0]
        text = page.get_textpage()
        try:
            first_x, second_x = [
                text.get_charbox(i)[0]
                for i in range(text.count_chars())
                if text.get_text_range(i, 1) == "Z"
            ]
        finally:
            text.close()
            page.close()
        assert second_x - first_x > 1
