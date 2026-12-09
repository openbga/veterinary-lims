"""A second PostgreSQL connection changes the offer between its two groups of choices."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core import signing
from django.db import connection, connections, transaction

from accessions import order_forms
from accessions.order_models import OrderedTest
from accessions.specimens import correct_specimen
from accessions.tests.test_order_views import (
    drawn,
    hidden,
    is_checked,
    offered_boxes,
    order_data,
    order_url,
    other_options,
    selected_options,
)
from catalog.lab_tests import update_component, update_test
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.order_fixtures"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("drawing", ["first", "after_validation"])
@pytest.mark.parametrize("change", ["specimen", "catalog"])
def test_order_claim_matches_both_choice_lists_when_a_change_commits_between_reads(
    client, cs, sup, specimen, chem, cow_pcr, edta, monkeypatch, drawing, change
):
    client.force_login(cs)
    url = order_url(specimen)
    reason = "Synthetic referral request for the additional test."
    choices = dict(tests=[chem], other=[cow_pcr], priority="stat", by="laboratory", reason=reason)
    original_claim = drawn(client, specimen) if drawing == "after_validation" else None
    original_number = chem.current_revision.number
    sodium = chem.components.get(code="NA")
    new_name = "Synthetic potassium panel"
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        reader_pid = cursor.fetchone()[0]

    def commit_change():
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    assert cursor.fetchone()[0] != reader_pid
                if change == "specimen":
                    correct_specimen(
                        actor=sup,
                        specimen_id=specimen.pk,
                        expected_revision=specimen.revision,
                        reason="Correct the synthetic specimen type.",
                        specimen_type=edta.pk,
                        type_shown=edta.name,
                    )
                else:
                    update_component(
                        actor=sup,
                        component_id=sodium.pk,
                        expected_revision=sodium.revision,
                        is_active=False,
                        reason="Report sodium separately.",
                    )
                    update_test(
                        actor=sup,
                        test_id=chem.pk,
                        expected_revision=chem.revision,
                        specimen_types=[edta],
                        name=new_name,
                        reason="Change the synthetic panel.",
                    )
        finally:
            connections.close_all()

    offer = order_forms.offered_tests
    commits = []

    def split_offer(sample):
        inside, outside = offer(sample)

        def outside_after_commit():
            # The first group has already been read. Let the writer finish before the
            # second group issues its query. Both querysets still read the real database.
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(commit_change).result()
            commits.append(change)
            yield from outside

        return inside, outside_after_commit()

    with monkeypatch.context() as patch:
        patch.setattr(order_forms, "offered_tests", split_offer)
        if original_claim is None:
            response = client.get(url)
        else:
            data = order_data(original_claim, **choices)
            del data["priority"]
            response = client.post(url, data)
            assert "priority" in response.context["form"].errors
    assert response.status_code == 200
    assert commits == [change]
    page = response.content.decode()
    assert f", {specimen.specimen_type.name}, of " in page
    assert f"{chem.name} ({chem.code})" in page and new_name not in page
    assert chem.pk in offered_boxes(page) and chem.pk not in other_options(page)
    assert cow_pcr.pk in other_options(page)
    if original_claim:
        assert is_checked(page, "tests", chem.pk) and selected_options(page) == {cow_pcr.pk}
        assert reason in page

    fields = {key: hidden(page, key) for key in ("shown", "expected_revision")}
    claim = signing.loads(fields["shown"], salt=order_forms.SHOWN_SALT)
    assert claim["s"] == specimen.revision
    assert claim["t"][str(chem.pk)] == original_number
    assert int(fields["expected_revision"]) == order_forms.claim_digest(claim)

    refused = client.post(url, order_data(fields, **choices))
    assert refused.status_code == 200
    assert "changed" in str(refused.context["form"].errors)
    kept = refused.content.decode()
    assert is_checked(kept, "tests", chem.pk) and selected_options(kept) == {cow_pcr.pk}
    assert is_checked(kept, "priority", "stat") and reason in kept
    assert not OrderedTest.objects.exists()
    assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()
