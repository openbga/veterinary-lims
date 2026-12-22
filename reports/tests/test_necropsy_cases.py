"""Synthetic administrative cases. No clients can read drafts or private disposition history."""

import datetime
import json
from functools import partial

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.test import Client
from django.urls import reverse

from accessions.days import laboratory_date, laboratory_today
from accessions.order_models import OrderedTest
from accessions.services import cancel_accession
from accessions.tests.conftest import PASSWORD
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_concurrency import race
from authorizations.tests.helpers import authorize
from catalog.models import Coolant, SpecimenType
from core import signoffs
from core.models import AccessRecord, AuditEvent, SignOff
from reports import amendments, report_data
from reports.content import read_accession
from reports.models import Kind, ReportVersion
from reports.tests.conftest import claim_now, finish, pdf_text, release
from reports.tests.test_amendment_pages import post_data
from reports.tests.test_amendment_withdrawal import INSERT
from reports.tests.test_amendments import amend
from reports.tests.test_database import refused
from reports.tests.test_order_images_upgrade import downloads
from reports.tests.test_portal import portal_account
from reports.tests.test_report_data_downloads import csv_rows, route
from results import case_selectors, cases, signout
from results.case_models import CaseApproval, CaseDisposition, CaseSummary, NecropsyCase
from results.tests import test_derived_specimens
from results.tests.conftest import complete, enter, grant_review, review
from results.tests.test_narrative import approve
from results.tests.test_order_images import add_image
from results.tests.test_review_forms import Controls

derive = test_derived_specimens.derive
pytestmark = pytest.mark.django_db
GROSS = "Supplied wording Alder"
SUMMARY = "Summary marker Oak"
SECTION = "Section marker Elm"
PRIVATE = "Staff reason Cedar"


@pytest.fixture
def body_type():
    return SpecimenType.objects.create(
        code="BODY", name="Example record", coolant=Coolant.AMBIENT, divisible=True
    )


@pytest.fixture
def body(body_type, add):
    return add(specimen_type=body_type, decision="accepted")


@pytest.fixture
def body_order(tech, body, body_type, make_test, clinpath):
    test = make_test("CASE", "Case record", clinpath, [], [body_type])
    return place(tech, body, test)[0]


def open_now(actor, order):
    order = OrderedTest.objects.get(pk=order.pk)
    return cases.open_case(
        actor=actor,
        order_id=order.pk,
        shown=case_selectors.opening_claim(actor, order),
        gross=GROSS,
    )


@pytest.fixture
def case(body_order, tech):
    return open_now(tech, body_order)


@pytest.fixture
def approved(case, client, reviewer, tech):
    complete(tech, case.order)
    approve(client, case.order, reviewer)
    return case


def read(case):
    return case_selectors.case_reading(OrderedTest.objects.get(pk=case.order_id))


def draft(actor, case, text=SUMMARY, **kwargs):
    return cases.save_summary(
        actor=actor,
        order_id=case.order_id,
        text=text,
        shown=kwargs.pop("shown", None) or read(case).claim(actor, "summary"),
        **kwargs,
    )


def disposition(actor, case, **kwargs):
    return cases.save_disposition(
        actor=actor,
        order_id=case.order_id,
        shown=kwargs.pop("shown", None) or read(case).claim(actor, "disposition"),
        date=kwargs.pop("date", laboratory_today()),
        disposition=kwargs.pop("disposition", "Return"),
        **kwargs,
    )


def url(case, action=""):
    return reverse(f"results:case{action}", args=[case.order_id])


def signing(client, case, reviewer):
    client.force_login(reviewer)
    response = client.get(url(case, "-sign"))
    assert response.status_code == 200
    return {"approval": Controls(response).inputs["approval"], signout.FIELD: PASSWORD}


def sign(client, case, reviewer):
    data = signing(client, case, reviewer)
    response = client.post(url(case, "-sign"), data)
    assert response.status_code == 302 and response.url == url(case)
    return CaseApproval.objects.filter(summary__case=case).latest("pk")


def test_gross_first_preliminary_and_independently_signed_final(
    client, approved, tech, reviewer, accession, releaser, make_user, clinic, farm, site
):
    case = approved
    first = case.first_recorded_at
    assert first == case.order.results.get().entered_at
    assert first == case.first_finding.changed_at and case.first_finding.changed_by == tech
    assert signoffs.signed(case.order.reviews.get().sign_off)["record"]["case"] == case.pk
    draft(tech, case)
    disposition(tech, case)
    assert read(case).refusal(tech) == case_selectors.AUTHOR
    assert OrderedTest.objects.filter(case_selectors.awaiting_summary()).get() == case.order
    preliminary = release(releaser, accession).version
    assert preliminary.kind == Kind.PRELIMINARY
    original = downloads(preliminary)
    assert GROSS in "".join(pdf_text(original[0]))
    assert GROSS.encode() in original[1] and SUMMARY.encode() not in original[1]
    assert b"disposition" not in original[1] and "Return" not in preliminary.content
    assert GROSS in csv_rows(original[2])[0]["result"]
    assert json.loads(original[1])["schema"] == report_data.CASE_SCHEMA
    stale = claim_now(accession)
    signed = sign(client, case, reviewer)
    assert not OrderedTest.objects.filter(case_selectors.awaiting_summary()).exists()
    assert signoffs.intact(signed.sign_off)
    assert signoffs.signed(signed.sign_off)["record"]["text"] == SUMMARY
    with pytest.raises(ValidationError, match="changed"):
        release(releaser, accession, shown=stale)
    final = release(releaser, accession).version
    assert final.kind == Kind.FINAL
    assert final.reported_orders.get().case_approval_id == signed.pk
    assert json.loads(final.release)["replaces"] == [preliminary.code]
    disposition(tech, case, disposition="Cremation", reason=PRIVATE)
    assert case.first_recorded_at == first
    assert downloads(ReportVersion.objects.get(pk=preliminary.pk)) == original
    document, data, csv_file = downloads(final)
    assert SUMMARY in "".join(pdf_text(document))
    assert [row["result"] for row in csv_rows(csv_file)] == [GROSS, SUMMARY]
    public = json.loads(data)["specimens"][0]["tests"][0]["case"]
    assert set(public) == {"first_recorded_at", "summary"}
    assert set(public["summary"]) == {"text", "signed_by", "signed_at"}
    assert public["summary"]["text"] == SUMMARY
    assert b"disposition" not in data and b"Cremation" not in data
    assert PRIVATE not in final.content and PRIVATE.encode() not in csv_file
    assert PRIVATE in client.get(url(case)).content.decode()
    assert AccessRecord.objects.filter(object_type="results.necropsycase", kind="history").exists()
    for user, status in (
        (portal_account(make_user, "owner", clinic, whole=True), 200),
        (portal_account(make_user, "foreign", farm, whole=True), 404),
        (portal_account(make_user, "scoped", clinic, sites=[site]), 404),
    ):
        client.force_login(user)
        assert client.get(url(case)).status_code == 403
        for extension, value in (("json", data), ("csv", csv_file)):
            response = client.get(route("portal", extension, final.pk))
            assert response.status_code == status
            if status == 200:
                assert response.content == value
    with pytest.raises(ValidationError):
        release(releaser, accession)


def test_signed_section_set_is_exact_and_a_new_order_invalidates_it(
    client,
    approved,
    reviewer,
    tech,
    accession,
    derive,
    titre,
    specimen,
    clinpath,
    serum,
    make_test,
    releaser,
    sup,
    serology,
):
    case = approved
    authorize(sup, reviewer, serology, action="review")  # the serology orders linked below
    draft(tech, case)
    child = derive(derive(case.order.specimen))
    elsewhere = place(tech, derive(specimen), titre)[0]
    same = place(tech, child, make_test("NOTE", "Local", clinpath, [], [serum]))[0]
    first = sign(client, case, reviewer)
    assert [row[0] for row in signoffs.signed(first.sign_off)["record"]["reviews"]] == [
        case.order_id
    ]
    order = place(tech, child, titre)[0]
    assert not read(case).signed
    assert read(case).refusal(reviewer) == case_selectors.WAITING
    assert client.get(url(case, "-sign")).status_code == 302
    image = add_image(tech, order)
    finish(order, tech, reviewer, {"RESULT": SECTION})
    finish(same, tech, reviewer)
    finish(elsewhere, tech, reviewer)
    assert read_accession(accession.pk).kind == Kind.PRELIMINARY
    preview = client.get(url(case, "-sign"))
    assert preview.status_code == 200 and b"data:image/jpeg;base64," in preview.content
    assert image.caption in preview.content.decode()
    second = sign(client, case, reviewer)
    assert first.summary_id == second.summary_id
    assert '"jpeg":' not in second.sign_off.content
    facts = signoffs.signed(second.sign_off)["record"]
    assert [row[-1] for row in facts["reviews"]] == [
        case.order.reviews.get().pk,
        order.reviews.get().pk,
    ]
    assert facts["sections"][-1]["images"][0]["revision"] == image.pk
    assert read_accession(accession.pk).kind == Kind.FINAL
    version = release(releaser, accession).version
    assert SECTION in version.content and SUMMARY in version.content
    assert b"vl.report-data/7" in downloads(version)[1]


def test_released_summary_amendment_requires_new_wording_and_a_new_signature(
    client, approved, reviewer, tech, sup, accession, releaser
):
    first = draft(tech, approved)
    sign(client, approved, reviewer)
    base = release(releaser, accession).version
    original = downloads(base)
    with pytest.raises(ValidationError, match="amendment"):
        draft(tech, approved, "Replacement", reason=PRIVATE)
    with pytest.raises(ValidationError):
        amend(sup, accession, case_summaries=[first.pk + 1])
    client.force_login(sup)
    edit = reverse("reports:amend", args=[accession.pk])
    response = client.get(edit)
    posted = post_data(
        response, accession, case_summaries=[first.pk], reason="Correct supplied wording"
    )
    response = client.post(edit, posted)
    assert response.status_code == 302
    assert amendments.open_instruction(accession.pk).case_summaries == [first.pk]
    with pytest.raises(ValidationError, match="Correct"):
        release(releaser, accession)
    second = draft(tech, approved, "Replacement", reason=PRIVATE)
    assert second.number == 2 and not read(approved).signed
    with pytest.raises(ValidationError, match="Correct"):
        release(releaser, accession)
    sign(client, approved, reviewer)
    amended = release(releaser, accession).version
    assert amended.kind == Kind.FINAL and amended.amendment_id
    assert "Replacement" in amended.content and SUMMARY not in amended.content
    assert "Case summary" in amended.content and PRIVATE not in amended.content
    assert downloads(ReportVersion.objects.get(pk=base.pk)) == original


def test_an_unused_summary_amendment_withdraws_and_a_corrected_one_stays_open(
    client, approved, reviewer, tech, sup, accession, releaser
):
    first = draft(tech, approved)
    sign(client, approved, reviewer)
    release(releaser, accession)
    withdraw = partial(amendments.withdraw_amendment, actor=sup, accession_id=accession.pk)
    unused = amend(sup, accession, case_summaries=[first.pk])
    withdraw(amendment_id=unused.pk, reason="Opened on the wrong accession.")
    assert not amendments.open_instruction(accession.pk)
    # A withdrawn amendment no longer allows the released wording to change.
    with pytest.raises(ValidationError, match="amendment"):
        draft(tech, approved, "Replacement", reason=PRIVATE)
    instruction = amend(sup, accession, case_summaries=[first.pk])
    draft(tech, approved, "Replacement", reason=PRIVATE)
    assert amendments.withdrawal_refusal(instruction) == amendments.CORRECTED
    with pytest.raises(ValidationError, match="corrected"):
        withdraw(amendment_id=instruction.pk, reason="Opened in error.")
    refused(INSERT, [instruction.pk, sup.pk], match="release it instead")
    assert amendments.open_instruction(accession.pk).pk == instruction.pk


def test_opening_scope_credentials_and_preserved_input(
    client, body_order, order, tech, cs, make_user, clinic, accession, reviewer, authorize_review
):
    opening = reverse("results:case-open", args=[body_order.pk])
    claim = case_selectors.opening_claim(tech, body_order)
    for person in (cs, portal_account(make_user, "portal-user", clinic, whole=True)):
        client.force_login(person)
        assert client.get(opening).status_code == 403
        assert client.post(opening, {"shown": claim, "gross": GROSS}).status_code == 403
        with pytest.raises(PermissionDenied):
            open_now(person, body_order)
    with pytest.raises(ValidationError):
        open_now(tech, order)
    client.force_login(tech)
    page = client.get(reverse("accessions:order-detail", args=[body_order.pk]))
    assert opening in page.content.decode()
    assert opening in client.get(reverse("results:order", args=[body_order.pk])).content.decode()
    failed = client.post(opening, {"shown": "bad", "gross": GROSS})
    assert failed.status_code == 200 and GROSS in failed.content.decode()
    assert not NecropsyCase.objects.exists() and not body_order.results.exists()
    assert not AuditEvent.objects.filter(action="necropsycase.opened").exists()
    response = client.post(opening, {"shown": Controls(failed).inputs["shown"], "gross": GROSS})
    case = NecropsyCase.objects.get()
    assert response.url == url(case)
    assert client.post(opening, {"shown": claim, "gross": GROSS}).status_code == 200
    assert case.order.results.count() == 1
    assert not read_accession(accession.pk).reviewed and GROSS not in str(
        read_accession(accession.pk).content
    )
    complete(tech, case.order)
    with pytest.raises(ValidationError, match="password"):
        review(reviewer, case.order)
    # With the capability and a review grant, someone outside the Pathologist role still
    # cannot sign the findings out, and can return them.
    with pytest.raises(PermissionDenied, match="Pathologist"):
        review(authorize_review(cs), case.order)
    review(cs, case.order, "returned", PRIVATE)
    assert case.order.reviews.get().reason == PRIVATE
    with pytest.raises(ValidationError, match="gross findings"):
        enter(tech, case.order, {"RESULT": ("not done", "Example")}, reason=PRIVATE)
    with pytest.raises(ValidationError, match="why"):
        enter(tech, case.order, {"RESULT": "Revised text"})
    enter(tech, case.order, {"RESULT": "Revised text"}, reason=PRIVATE)
    assert case.first_finding.changed_at == case.order.results.get().entered_at
    assert case.order.results.get().revisions.latest("number").reason == PRIVATE
    complete(tech, case.order)
    approval = approve(client, case.order, reviewer)
    assert signoffs.signed(approval.sign_off)["record"]["lines"][0]["value"] == "Revised text"
    assert all(PRIVATE not in str((e.before, e.after, e.reason)) for e in AuditEvent.objects.all())


def test_disposition_and_summary_history_refuse_stale_foreign_and_invalid_changes(
    client, case, tech, cs, sup, make_user, clinic, accession
):
    first = read(case)
    day = laboratory_today()
    for invalid in (
        day + datetime.timedelta(days=1),
        laboratory_date(accession.received_at) - datetime.timedelta(days=1),
        "bad",
    ):
        with pytest.raises(ValidationError):
            disposition(tech, case, date=invalid)
    for invalid in ("", "   ", "Two\nlines", "x" * 81, None):
        with pytest.raises(ValidationError, match="Other"):
            disposition(tech, case, disposition=invalid)
    with pytest.raises(ValidationError):
        disposition(tech, case, reason=PRIVATE)
    entry = disposition(tech, case)
    with pytest.raises(ValidationError, match="changed"):
        disposition(tech, case, shown=first.claim(tech, "disposition"))
    with pytest.raises(ValidationError, match="reason"):
        disposition(sup, case, disposition="Disposal")
    corrected = disposition(sup, case, disposition="Disposal", reason=PRIVATE)
    assert corrected.recorded_by == sup and corrected.number == 2
    assert entry.disposition == "Return" and entry.number == 1
    with pytest.raises(ValidationError, match="changed"):
        draft(sup, case, shown=first.claim(tech, "summary"))
    saved = draft(tech, case)
    with pytest.raises(ValidationError, match="reason"):
        draft(sup, case, "Replacement")
    with pytest.raises(ValidationError, match="changed"):
        draft(tech, case, "New", shown=first.claim(tech, "summary"), reason=PRIVATE)
    replaced = draft(tech, case, "Replacement", reason=PRIVATE)
    assert replaced.number == 2 and saved.text == SUMMARY
    for model in (CaseDisposition, CaseSummary, NecropsyCase):
        with pytest.raises(DatabaseError), transaction.atomic():
            model.objects.update(id=999)
    portal = portal_account(make_user, "reader", clinic, whole=True)
    for actor in (cs, portal):
        client.force_login(actor)
        for action in ("-summary", "-disposition", "-sign"):
            assert client.get(url(case, action)).status_code == 403
            assert client.post(url(case, action), {}).status_code == 403
    client.force_login(cs)
    assert client.get(url(case)).status_code == 200
    with pytest.raises(PermissionDenied):
        draft(cs, case, "Example", reason=PRIVATE)
    with pytest.raises(PermissionDenied):
        disposition(cs, case, disposition="Return", reason=PRIVATE)
    assert CaseSummary.objects.count() == CaseDisposition.objects.count() == 2
    assert all(
        marker not in str((e.before, e.after, e.reason))
        for e in AuditEvent.objects.all()
        for marker in (PRIVATE, SUMMARY, GROSS)
    )


def test_case_signing_confirms_fresh_password_actor_draft_and_approval(
    client, approved, reviewer, tech, make_user, sup, monkeypatch, authorize_review
):
    draft(tech, approved)
    posted = signing(client, approved, reviewer)
    path = url(approved, "-sign")
    for password in ("", "incorrect-example"):
        refused = client.post(path, {**posted, signout.FIELD: password})
        assert refused.status_code == 200 and Controls(refused).inputs[signout.FIELD] == ""
        assert "incorrect-example" not in refused.content.decode()
    # Another authorized signer cannot use the approval the first one was shown.
    client.force_login(authorize_review(make_user("second-signer", "pathologist")))
    assert case_selectors.STALE in client.post(path, posted).content.decode()
    client.force_login(reviewer)
    draft(sup, approved, "New wording", reason=PRIVATE)
    assert case_selectors.STALE in client.post(path, posted).content.decode()
    assert not CaseApproval.objects.exists()
    posted = signing(client, approved, reviewer)
    reviewer.user_permissions.clear()
    assert client.post(path, posted).status_code == 403
    reviewer = grant_review(reviewer)
    checked = signout.confirm

    def change_password(*args):
        proof = checked(*args)
        reviewer.set_unusable_password()
        reviewer.save(update_fields=["password"])
        return proof

    monkeypatch.setattr(signout, "confirm", change_password)
    assert client.post(path, posted).status_code in (200, 302)
    assert not CaseApproval.objects.exists() and SignOff.objects.count() == 1


def test_previous_summary_and_other_section_authors_cannot_sign(
    client,
    approved,
    reviewer,
    tech,
    derive,
    titre,
    releaser,
    make_user,
    sup,
    serology,
    authorize_review,
):
    draft(reviewer, approved)
    draft(tech, approved, "Second version", reason=PRIVATE)
    order = place(tech, derive(approved.order.specimen), titre)[0]
    # Each holds the grants the work below needs, so only authorship refuses the signature.
    image_editor = authorize_review(make_user("image-editor", "pathologist"))
    authorize(sup, image_editor, serology)
    authorize(sup, releaser, serology)
    authorize(sup, reviewer, serology, action="review")
    add_image(image_editor, order)
    finish(order, releaser, reviewer)
    for actor in (reviewer, releaser, image_editor):
        page = read(approved)
        assert page.refusal(actor) == case_selectors.AUTHOR
        client.force_login(actor)
        response = client.post(
            url(approved, "-sign"),
            {
                signout.FIELD: PASSWORD,
                "approval": page.claim(actor, "sign"),
            },
        )
        assert case_selectors.AUTHOR in response.content.decode()
    assert not CaseApproval.objects.exists()


def test_gross_correction_invalidates_the_exact_earlier_summary(
    client, approved, reviewer, tech, sup, releaser, accession
):
    draft(tech, approved)
    first = sign(client, approved, reviewer)
    version = release(releaser, accession).version
    original = downloads(version)
    amend(sup, accession, approved.order.results.get())
    assert not read(approved).signed
    enter(tech, approved.order, {"RESULT": "Corrected gross marker"}, reason=PRIVATE)
    complete(tech, approved.order)
    approve(client, approved.order, reviewer)
    assert read_accession(accession.pk).kind == Kind.PRELIMINARY
    assert SUMMARY not in str(read_accession(accession.pk).content)
    second = sign(client, approved, reviewer)
    assert second.summary_id == first.summary_id
    assert second.sign_off_id != first.sign_off_id
    updated = release(releaser, accession).version
    assert updated.is_final and updated.amendment_id
    assert updated.reported_orders.get().case_approval == second
    assert downloads(ReportVersion.objects.get(pk=version.pk)) == original


def test_another_disposition_is_typed_and_a_cancelled_case_still_records_one(
    client, case, tech, cs, accession
):
    client.force_login(tech)
    page = client.get(url(case, "-disposition"))
    assert page.status_code == 200
    data = {
        "shown": Controls(page).inputs["shown"],
        "disposition": "__other__",
        "disposition_other": "  Released to the owner's veterinarian  ",
        "date": laboratory_today().isoformat(),
    }
    assert client.post(url(case, "-disposition"), data).status_code == 302
    typed = CaseDisposition.objects.get(case=case)
    assert typed.disposition == "Released to the owner's veterinarian"
    assert "Released to the owner&#x27;s veterinarian" in client.get(url(case)).content.decode()
    accession.refresh_from_db()
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Submitted on the wrong accession.",
    )
    detail = client.get(url(case)).content.decode()
    assert f'href="{url(case, "-disposition")}"' in detail
    assert f'href="{url(case, "-summary")}"' not in detail
    corrected = disposition(tech, case, disposition="Cremation", reason=PRIVATE)
    assert corrected.number == 2
    with pytest.raises(ValidationError):
        draft(tech, case)
    response = client.get(url(case, "-summary"))
    assert response.status_code == 302


@pytest.mark.django_db(transaction=True)
def test_concurrent_opening_and_disposition_each_keep_one_entry(body_order, tech, sup):
    shown = case_selectors.opening_claim(tech, body_order)
    call = partial(cases.open_case, actor=tech, order_id=body_order.pk, shown=shown, gross=GROSS)
    case, refused = race(call, call)
    assert isinstance(refused, ValidationError) and NecropsyCase.objects.count() == 1
    before = read(case)
    entry, refused = race(
        partial(disposition, tech, case, shown=before.claim(tech, "disposition")),
        partial(disposition, sup, case, shown=before.claim(sup, "disposition")),
    )
    assert isinstance(refused, ValidationError)
    assert CaseDisposition.objects.get() == entry


@pytest.mark.django_db(transaction=True)
def test_concurrent_signing_or_a_new_section_order_cannot_be_missed(
    client, approved, tech, reviewer, releaser, derive, titre, accession, sup, serology
):
    authorize(sup, reviewer, serology, action="review")  # the serology order placed below
    draft(tech, approved)
    child = derive(approved.order.specimen)
    data = signing(client, approved, reviewer)
    path = url(approved, "-sign")
    orders, refused = race(partial(place, tech, child, titre), partial(client.post, path, data))
    assert refused.status_code == 200 and not CaseApproval.objects.exists()
    finish(orders[0], tech, reviewer)
    other = Client()
    other_data = signing(other, approved, releaser)
    data = signing(client, approved, reviewer)
    saved, refused = race(partial(client.post, path, data), partial(other.post, path, other_data))
    assert saved.status_code == 302 and refused.status_code == 200
    assert CaseApproval.objects.count() == 1 and read_accession(accession.pk).kind == Kind.FINAL


def test_each_body_order_requires_its_own_signed_summary(
    client, approved, add, body_type, tech, reviewer, releaser, accession
):
    another = add(specimen_type=body_type, decision="accepted")
    second = open_now(tech, place(tech, another, approved.order.test)[0])
    complete(tech, second.order)
    approve(client, second.order, reviewer)
    draft(tech, approved)
    draft(tech, second, "Another signed summary")
    first_approval = sign(client, approved, reviewer)
    assert list(OrderedTest.objects.filter(case_selectors.awaiting_summary())) == [second.order]
    version = release(releaser, accession).version
    assert version.kind == Kind.PRELIMINARY
    assert SUMMARY in version.content and "Another signed summary" not in version.content
    second_approval = sign(client, second, reviewer)
    version = release(releaser, accession).version
    assert version.kind == Kind.FINAL
    assert dict(version.reported_orders.values_list("order_id", "case_approval_id")) == {
        approved.order_id: first_approval.pk,
        second.order_id: second_approval.pk,
    }
    rows = [r for r in csv_rows(downloads(version)[2]) if r["component_name"] == "Case summary"]
    assert [r["result"] for r in rows] == [SUMMARY, "Another signed summary"]


def test_report_and_signature_rules_reject_incomplete_or_substituted_records(
    client, approved, tech, reviewer, accession, releaser
):
    from core.models import SignOffMeaning
    from reports.content import canonical
    from reports.tests.test_database import next_row, refused, sha

    summary = draft(tech, approved)
    preliminary = release(releaser, accession).version
    refused(next_row(preliminary, kind="final"), match="final exactly when")
    for key, value in (
        ("reviewed_by", "Substitution"),
        ("reviewed_at", "2020-09-02T10:00:00+00:00"),
        ("signed_out", False),
        ("state", "pending"),
        ("lines", []),
    ):
        original = json.loads(preliminary.content)
        test = next(t for s in original["specimens"] for t in s["tests"] if t.get("case"))
        test[key] = value
        tampered = canonical(original)
        refused(
            next_row(preliminary, content=tampered, content_sha256=sha(tampered)),
            match="exact approved",
        )
    with pytest.raises(DatabaseError, match="independent approval"), transaction.atomic():
        signature = signoffs.sign(
            signer=reviewer,
            meaning=SignOffMeaning.APPROVED,
            record_id=summary.pk,
            record_type=summary._meta.label_lower,
            facts={**read(approved).facts(), "reviews": []},
        )
        CaseApproval.objects.create(summary=summary, sign_off=signature)
    assert not CaseApproval.objects.exists()
    sign(client, approved, reviewer)
    refused(next_row(preliminary, kind="final"), match="exact approved")
    copy = read_accession(accession.pk).content
    test = next(t for s in copy["specimens"] for t in s["tests"] if t.get("case"))
    test["case"]["summary"]["text"] = "Substitution"
    tampered = canonical(copy)
    refused(
        next_row(preliminary, kind="final", content=tampered, content_sha256=sha(tampered)),
        match="exact approved",
    )
    assert release(releaser, accession).version.kind == Kind.FINAL


def test_opening_finding_rolls_back_with_failed_audit(monkeypatch, body_order, tech):
    def refused(*args, **kwargs):
        raise RuntimeError("Unavailable audit")

    monkeypatch.setattr(cases, "record_event", refused)
    with pytest.raises(RuntimeError, match="Unavailable audit"):
        open_now(tech, body_order)
    body_order.refresh_from_db()
    assert not body_order.results.exists() and not NecropsyCase.objects.exists()
    assert body_order.status == "ordered"


def test_posted_crlf_is_not_a_gross_correction(
    client, body_order, tech, reviewer, sup, accession, releaser
):
    from results.models import TEXT_MAX
    from results.tests.test_review_forms import field

    wording = "Alder\n" + "B" * (TEXT_MAX - len("Alder\n"))
    case = cases.open_case(
        actor=tech,
        order_id=body_order.pk,
        shown=case_selectors.opening_claim(tech, body_order),
        gross=wording,
    )
    complete(tech, case.order)
    client.force_login(reviewer)
    assert (
        "Alder<br>B" in client.get(reverse("results:review", args=[body_order.pk])).content.decode()
    )
    approve(client, case.order, reviewer)
    preview = client.get(reverse("reports:release", args=[accession.pk]))
    assert "Alder<br>B" in preview.content.decode()
    release(releaser, accession)
    amend(sup, accession, case.order.results.get())
    client.force_login(tech)
    path = reverse("results:enter", args=[case.order_id])
    claim = Controls(client.get(path)).claim()
    browser = wording.replace("\n", "\r\n")
    posted = {**claim, field(case.order, "RESULT"): browser, "reason": PRIVATE}
    response = client.post(path, posted)
    assert response.status_code == 200 and "Nothing changed" in response.content.decode()
    with pytest.raises(ValidationError, match="Nothing changed"):
        enter(tech, case.order, {"RESULT": browser}, reason=PRIVATE)
    assert case.order.results.get().revision == 1


@pytest.mark.parametrize("released", [False, True])
def test_receipt_corrections_check_only_the_current_disposition(
    released, body_type, receive, rex, add, make_test, clinpath, cs, tech, reviewer, client, sup
):
    from django.utils import timezone

    from accessions.services import correct_accession

    earlier = timezone.now() - datetime.timedelta(days=2)
    later = earlier + datetime.timedelta(days=1)
    accession = receive(animals=[rex], received_at=earlier, collected_on=laboratory_date(earlier))
    specimen = add(
        accession_id=accession.pk,
        subject=accession.subjects.get(),
        specimen_type=body_type,
        decision="accepted",
    )
    test = make_test("TESTCASE", "Example case record", clinpath, [], [body_type])
    case = open_now(tech, place(tech, specimen, test)[0])
    disposition(tech, case, date=laboratory_date(earlier))
    if released:
        complete(tech, case.order)
        approve(client, case.order, reviewer)
        release(reviewer, accession)
    accession.refresh_from_db()
    if released:
        correct = partial(amend, sup, accession, details={"received_at": later})
    else:
        correct = partial(
            correct_accession,
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Correct receipt day",
            received_at=later,
        )
    with pytest.raises(ValidationError, match="disposition"):
        correct()
    accession.refresh_from_db()
    assert accession.received_at == earlier
    assert not amendments.open_instruction(accession.pk)
    disposition(tech, case, date=laboratory_date(later), reason=PRIVATE)
    correct()
    accession.refresh_from_db()
    assert accession.received_at == later
    assert CaseDisposition.objects.filter(case=case).count() == 2


@pytest.mark.django_db(transaction=True)
def test_regular_first_entry_wins_against_a_stale_case_opening(body_order, tech, sup):
    ordinary = partial(enter, sup, body_order, {"RESULT": "Ordinary text"})
    opening = partial(
        cases.open_case,
        actor=tech,
        order_id=body_order.pk,
        shown=case_selectors.opening_claim(tech, body_order),
        gross=GROSS,
    )
    _, refused = race(ordinary, opening)
    assert isinstance(refused, ValidationError)
    assert body_order.results.get().value_text == "Ordinary text"
    assert not NecropsyCase.objects.exists()


def test_a_corrected_disposition_is_filed_under_corrections_in_the_case_history(client, case, tech):
    """Both revisions record casedisposition.recorded; the correction (number 2, with a reason)
    is filed under Corrections, the first under Decisions (core.history.kind_of)."""
    import re

    disposition(tech, case)
    disposition(tech, case, disposition="Cremation", reason="Owner asked for cremation")
    client.force_login(tech)
    html = client.get(url(case)).content.decode()
    entries = re.findall(r"<li class=\"vr-history-item\"[^>]*>.*?</li>", html, re.S)
    corrected = [entry for entry in entries if "Disposition corrected" in entry]
    first = [entry for entry in entries if "Disposition recorded" in entry]
    assert len(corrected) == 1 and 'data-vr-history-kind="corrections"' in corrected[0]
    assert len(first) == 1 and 'data-vr-history-kind="decisions"' in first[0]
    assert html.index("Disposition corrected") < html.index("Disposition recorded")
