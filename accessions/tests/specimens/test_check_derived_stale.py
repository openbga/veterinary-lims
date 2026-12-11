"""Independent check (2026-12-10) of ruling Q4: after a "record changed" refusal the preparation
forms say the record changed and show the current values of what changed beside the kept form,
also when it is the parent that changed (the Add form's parent, or the corrected child's parent).
Synthetic data only."""

import pytest
from django.urls import reverse

from accessions.specimen_models import Specimen
from accessions.specimens import SPECIMEN_CHANGED, correct_specimen

from .test_derived_forms import DIALOG, child, form_values, parent, values  # noqa: F401

pytestmark = pytest.mark.django_db


def summary_of(page):
    assert "Current specimen details" in page, page[:3000]
    return page.split("Current specimen details", 1)[1].split("</dl>", 1)[0]


@pytest.mark.parametrize("headers", [{}, DIALOG])
def test_a_stale_add_form_shows_the_parents_current_values(client, cs, parent, edta, headers):  # noqa: F811
    client.force_login(cs)
    url = reverse("accessions:derived-add", args=[parent.pk])
    draft = form_values(client, url) | values(edta)
    current = correct_specimen(
        actor=cs,
        specimen_id=parent.pk,
        expected_revision=parent.revision,
        reason="Three tubes came in",
        containers=3,
    )
    refused = client.post(url, draft, **headers)
    page = refused.content.decode()
    assert SPECIMEN_CHANGED in page
    summary = summary_of(page)
    assert current.display_code in summary and ">3<" in summary.replace(" ", "")
    assert not Specimen.objects.filter(parent=parent).exists()


@pytest.mark.parametrize("headers", [{}, DIALOG])
def test_a_stale_correction_after_the_parent_changed_shows_the_parents_current_values(
    client,
    cs,
    child,  # noqa: F811
    edta,
    headers,
):
    client.force_login(cs)
    url = reverse("accessions:derived-correct", args=[child.pk])
    draft = form_values(client, url) | values(edta) | {"reason": "Checked the preparation."}
    parent_row = Specimen.objects.get(pk=child.parent_id)
    correct_specimen(
        actor=cs,
        specimen_id=parent_row.pk,
        expected_revision=parent_row.revision,
        reason="Three tubes came in",
        containers=3,
    )
    refused = client.post(url, draft, **headers)
    page = refused.content.decode()
    assert SPECIMEN_CHANGED in page
    summary = summary_of(page)
    assert parent_row.display_code in summary
    child.refresh_from_db()
    assert child.revision == 1
