"""Bound the register and evidence queries across pages and evidence records."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from attachments.inspection import inspect_bytes
from attachments.models import Attachment
from attachments.selectors import prefetch_files
from attachments.services import withdraw_attachment
from attachments.templatetags.attachment_files import record_files

from . import method_helpers as h

reg = h.reg
pytestmark = pytest.mark.django_db


def query_page(client, path, page=1):
    with CaptureQueriesContext(connection) as queries:
        response = client.get(path, {"page": page})
        assert response.status_code == 200 and response.content
    return response, [q["sql"] for q in queries]


def test_more_than_one_page_of_methods_keeps_a_fixed_query_count(reg, client):
    h.retired(reg)
    client.force_login(reg.keeper)
    path = reverse("catalog:method-list")
    query_page(client, path)
    _, baseline = query_page(client, path)
    for index in range(25):
        method = h.record(reg.keeper, reg.test, name=f"Synthetic record {index}")
        h.retire(reg.keeper, method)
    h.developing(reg)
    for page, count in ((1, 25), (2, 2)):
        response, queries = query_page(client, path, page)
        assert len(response.context["page_obj"]) == count
        assert len(queries) <= len(baseline) + 1


def test_one_metadata_query_for_every_evidence_record_and_no_file_bytes(reg, client):
    method = h.record(reg.keeper, reg.test)
    h.add_evidence(
        reg.keeper, method, files=[inspect_bytes("first.txt", b"First synthetic record.")]
    )
    client.force_login(reg.keeper)
    path = reverse("catalog:method-detail", args=[method.pk])
    _, baseline = query_page(client, path)
    for index in range(10):
        h.add_evidence(
            reg.keeper,
            method,
            title=f"Synthetic evidence {index}",
            files=[inspect_bytes("last.txt", b"Last synthetic record.")] if index == 9 else [],
        )
    response, queries = query_page(client, path)
    assert len(queries) <= len(baseline) + 1
    assert sum('FROM "attachments_attachment"' in query for query in queries) == 1
    assert not any("attachments_attachmentblob" in query for query in queries)
    page = response.content.decode()
    assert page.count("first.txt") >= 1 and page.count("last.txt") >= 1
    rows = response.context["evidence"]
    assert len(rows) == 11
    assert [file.original_name for file in rows[0]._vr_file_metadata] == ["last.txt"]
    assert [file.original_name for file in rows[-1]._vr_file_metadata] == ["first.txt"]
    assert not any(row._vr_file_metadata for row in rows[1:-1])


def test_preloaded_metadata_keeps_the_same_withdrawal_filter_for_each_audience(reg):
    method = h.record(reg.keeper, reg.test)
    evidence = h.add_evidence(
        reg.keeper,
        method,
        files=[inspect_bytes(f"{name}.txt", b"Synthetic record.") for name in ("old", "current")],
    )
    withdrawn = Attachment.objects.get(original_name="old.txt")
    withdraw_attachment(actor=reg.keeper, attachment_id=withdrawn.pk, reason="Superseded.")
    before = {
        audience: record_files(evidence, audience, reg.keeper) for audience in ("staff", "portal")
    }
    prefetch_files([evidence])
    for audience, expected in before.items():
        assert record_files(evidence, audience, reg.keeper) == expected
    assert not before["portal"]["files"]  # Staff-only evidence, even when preloaded.
    assert {item.original_name for item in before["staff"]["files"]} == {"current.txt", "old.txt"}
    assert before["staff"]["supervisor"] and not before["portal"]["supervisor"]
