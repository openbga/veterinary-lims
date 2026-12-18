"""Order files and necropsy case records need the same dated evidence as entry and review.

Every person here starts with a role and no grant (authorizations/tests/conftest.py).
"""

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import place
from accessions.tests.test_official_forms import POLICY, later
from attachments.models import Attachment
from authorizations.permissions import NOT_AUTHORIZED
from authorizations.services import withdraw as withdraw_grant
from authorizations.tests.helpers import authorize
from catalog.lab_tests import add_component, create_test
from catalog.tests.method_helpers import approve_for_orders
from core.models import AuditEvent, SignOff
from reports.tests.test_necropsy_cases import (  # noqa: F401  the body fixtures
    body,
    body_order,
    body_type,
    draft,
    open_now,
    signing,
    url,
)
from results.case_models import CaseApproval, CaseSummary
from results.order_image_models import OrderFile, OrderFileRevision
from results.tests.conftest import complete, grant_review
from results.tests.test_narrative import approve
from results.tests.test_order_images import REASON, add_image, edit, withdraw

pytestmark = pytest.mark.django_db
FILE_EVENTS = ("orderedtest.file_added", "orderedtest.image_changed", "orderedtest.file_withdrawn")


def revision_of(order):
    return OrderedTest.objects.get(pk=order.pk).revision


def proof(action):
    """What the latest audit event of `action` keeps of the person's authority."""
    after = AuditEvent.objects.filter(action=action).latest("pk").after
    return {key: after[key] for key in ("authorization", "certification") if key in after}


def test_every_file_change_needs_entry_evidence(make_user, sup, tech, clinpath, order):
    # The role alone adds nothing, and nothing of the attempt is kept.
    with pytest.raises(PermissionDenied):
        add_image(tech, order)
    assert not OrderFile.objects.exists() and not Attachment.objects.exists()
    assert revision_of(order) == order.revision
    author = make_user("author", "technologist")
    held = authorize(sup, author, clinpath)
    first = add_image(author, order)
    assert proof("orderedtest.file_added") == {"authorization": held.pk}
    saved = revision_of(order)
    # Nor does it change a caption, and a supervisor's role does not withdraw the file.
    with pytest.raises(PermissionDenied):
        edit(tech, order, first)
    with pytest.raises(PermissionDenied):
        withdraw(sup, order, first)
    assert OrderFileRevision.objects.get() == first and revision_of(order) == saved
    assert not Attachment.objects.get().is_withdrawn
    assert AuditEvent.objects.filter(action__in=FILE_EVENTS).count() == 1
    changing = authorize(sup, tech, clinpath)
    second = edit(tech, order, first)
    assert proof("orderedtest.image_changed") == {"authorization": changing.pk}
    withdrawing = authorize(sup, sup, clinpath)
    withdraw(sup, order, second)
    assert proof("orderedtest.file_withdrawn") == {"authorization": withdrawing.pk}
    assert Attachment.objects.get().is_withdrawn


def test_an_official_order_needs_the_certification_for_its_files(
    sup, tech, clinpath, official, official_order, day
):
    held = authorize(sup, tech, clinpath)
    with pytest.raises(PermissionDenied):
        add_image(tech, official_order)
    assert not OrderFile.objects.exists()
    certificate = authorize(sup, tech, test=official, action="certification", ends_on=day)
    first = add_image(tech, official_order)
    assert proof("orderedtest.file_added") == {
        "authorization": held.pk,
        "certification": certificate.pk,
    }
    withdraw_grant(actor=sup, authorization=certificate, reason="Certificate lapsed")
    with pytest.raises(PermissionDenied):
        edit(tech, official_order, first)
    assert OrderFileRevision.objects.get() == first


def test_file_pages_say_why_instead_of_offering_a_form(client, sup, tech, clinpath, order):
    client.force_login(tech)
    page = reverse("results:order", args=[order.pk])
    refused = client.get(reverse("results:file-add", args=[order.pk]), follow=True)
    assert refused.redirect_chain == [(page, 302)]
    assert NOT_AUTHORIZED in refused.content.decode()
    held = authorize(sup, tech, clinpath)
    first = add_image(tech, order)
    # A supervisor may withdraw files, and without the grant is told the same.
    client.force_login(sup)
    removal = reverse("results:file-withdraw", args=[order.pk, first.file_id])
    refused = client.get(removal, follow=True)
    assert refused.redirect_chain == [(page, 302)]
    assert NOT_AUTHORIZED in refused.content.decode()
    client.force_login(tech)
    change = reverse("results:image-edit", args=[order.pk, first.file_id])
    drawn = client.get(change)
    assert drawn.status_code == 200
    # The grant ends while the page is open: the form keeps what was typed and says why.
    withdraw_grant(actor=sup, authorization=held, reason="Assignment ended")
    typed = {
        "shown": drawn.context["form"].initial["shown"],
        "caption": "Typed caption",
        "reason": REASON,
    }
    answer = client.post(change, typed)
    assert answer.status_code == 200
    assert NOT_AUTHORIZED in answer.content.decode() and "Typed caption" in answer.content.decode()
    assert OrderFileRevision.objects.get() == first


@pytest.fixture
def grants(sup, tech, reviewer, clinpath):
    """An entry grant for the technologist and a review grant for the pathologist."""
    return {
        tech: authorize(sup, tech, clinpath),
        reviewer: authorize(sup, reviewer, clinpath, action="review"),
    }


def signed_out(client, order, tech, reviewer):
    """The case of `order`: its gross findings recorded, marked complete and signed out."""
    case = open_now(tech, order)
    complete(tech, order)
    approve(client, order, reviewer)
    return case


@pytest.fixture
def case(client, grants, tech, reviewer, body_order):  # noqa: F811  pytest fixture
    return signed_out(client, body_order, tech, reviewer)


def test_a_case_summary_needs_entry_evidence(client, make_user, case, grants, tech):
    bench = make_user("bench", "technologist")
    with pytest.raises(PermissionDenied):
        draft(bench, case)
    assert not CaseSummary.objects.exists()
    assert not AuditEvent.objects.filter(action="casesummary.recorded").exists()
    client.force_login(bench)
    refused = client.get(url(case, "-summary"), follow=True)
    assert refused.redirect_chain == [(url(case), 302)]
    assert NOT_AUTHORIZED in refused.content.decode()
    draft(tech, case)
    assert proof("casesummary.recorded") == {"authorization": grants[tech].pk}


def test_a_case_sign_out_needs_review_evidence(
    client, monkeypatch, make_user, case, grants, tech, reviewer
):
    draft(tech, case)
    second = grant_review(make_user("second", "pathologist"))  # the capability, no review grant
    client.force_login(second)
    detail = client.get(url(case))
    assert detail.context["blocked"] == NOT_AUTHORIZED
    assert NOT_AUTHORIZED in detail.content.decode()
    refused = client.get(url(case, "-sign"), follow=True)
    assert refused.redirect_chain == [(url(case), 302)]
    # The service decides again under the order's lock, whatever the page let through.
    with monkeypatch.context() as patch:
        patch.setattr("results.case_views.evidence", lambda *args: {})
        answer = client.post(url(case, "-sign"), signing(client, case, second))
    assert answer.status_code == 403
    assert not CaseApproval.objects.exists()
    assert SignOff.objects.count() == 1  # the gross findings' own
    assert client.post(url(case, "-sign"), signing(client, case, reviewer)).status_code == 302
    assert proof("casesummary.signed") == {"authorization": grants[reviewer].pk}


@pytest.fixture
def official_case(cs, sup, clinpath, accession, body, body_type):  # noqa: F811
    """An order of an official test that can become a necropsy case."""
    test = create_test(
        actor=sup,
        code="OFFCASE",
        name="Example office case",
        section=clinpath,
        specimen_types=[body_type],
        official_form=POLICY,
    )
    add_component(actor=sup, test_id=test.pk, code="GROSS", name="Gross findings", kind="text")
    approve_for_orders(sup, test)
    test.refresh_from_db()
    declaration = later(cs, accession, test)
    return place(cs, body, test, official_shown={test.pk: declaration.pk})[0]


def test_an_official_case_needs_the_certification_too(
    client, grants, sup, tech, reviewer, official_case, day
):
    test = official_case.test
    certificates = {
        person: authorize(sup, person, test=test, action="certification", ends_on=day)
        for person in (tech, reviewer)
    }
    case = signed_out(client, official_case, tech, reviewer)
    withdraw_grant(actor=sup, authorization=certificates[tech], reason="Certificate lapsed")
    with pytest.raises(PermissionDenied):
        draft(tech, case)
    assert not CaseSummary.objects.exists()
    renewed = authorize(sup, tech, test=test, action="certification", ends_on=day)
    draft(tech, case)
    assert proof("casesummary.recorded") == {
        "authorization": grants[tech].pk,
        "certification": renewed.pk,
    }
    withdraw_grant(actor=sup, authorization=certificates[reviewer], reason="Certificate lapsed")
    client.force_login(reviewer)
    refused = client.get(url(case, "-sign"), follow=True)
    assert NOT_AUTHORIZED in refused.content.decode() and not CaseApproval.objects.exists()
    again = authorize(sup, reviewer, test=test, action="certification", ends_on=day)
    assert client.post(url(case, "-sign"), signing(client, case, reviewer)).status_code == 302
    assert proof("casesummary.signed") == {
        "authorization": grants[reviewer].pk,
        "certification": again.pk,
    }
