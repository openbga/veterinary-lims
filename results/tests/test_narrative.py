"""Narrative entry, privacy and exact approvals on a mixed synthetic order."""

import re
from dataclasses import replace
from functools import partial

import pytest
from allauth.account.internal.flows.login import AUTHENTICATION_METHODS_SESSION_KEY
from allauth.mfa.models import Authenticator
from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, connection, transaction
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse
from django.utils.html import strip_tags

from accessions.order_models import OrderStatus
from accessions.tests.conftest import PASSWORD
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_concurrency import race
from accounts.tests.test_confirm_identity import code_for, with_authenticator
from catalog.lab_tests import add_component, create_test
from catalog.models import ResultKind
from catalog.tests.method_helpers import approve_for_orders
from core import signoffs
from core.models import AuditEvent, SignOff, SignOffMeaning
from results import reviews, signout
from results.models import Review
from results.narrative import Narrative, PrintMode, printed, read_narrative
from results.selectors import order_results
from results.tests.conftest import complete, enter, grant_review, review, write_comment
from results.tests.test_review_forms import Controls

pytestmark = pytest.mark.django_db

PRIVATE = ("GrossMarker", "MicroMarker", "NoteMarker")
DRAFT = Narrative(
    diagnoses="Maple\nRiver",
    print_mode=PrintMode.DIAGNOSIS,
    gross=PRIVATE[0],
    microscopic=PRIVATE[1],
    comment=PRIVATE[2],
)
REASON = "Correct the transcription of the supplied text."


@pytest.fixture
def pathology(sup, clinpath, dog, serum, tech, specimen):
    test = create_test(
        actor=sup,
        code="NARRATIVE",
        name="Example pathology",
        section=clinpath,
        species=[dog],
        specimen_types=[serum],
    )
    for i, (code, kind) in enumerate(
        (("NAR", ResultKind.NARRATIVE), ("NOTE", ResultKind.TEXT)), start=1
    ):
        add_component(actor=sup, test_id=test.pk, code=code, name=code, kind=kind, order=i)
    approve_for_orders(sup, test)
    return place(tech, specimen, test)[0]


@pytest.fixture
def waiting(pathology, tech):
    enter(tech, pathology, {"NAR": DRAFT, "NOTE": "Additional line."})
    complete(tech, pathology)
    pathology.refresh_from_db()
    return pathology


def page(order):
    return reverse("results:review", args=[order.pk])


def approval(client, order, actor):
    client.force_login(actor)
    response = client.get(page(order))
    assert response.status_code == 200
    controls = Controls(response)
    return {
        **controls.claim(),
        "approval": controls.inputs["approval"],
        "decision": "accepted",
        signout.FIELD: PASSWORD,
    }


def approve(client, order, actor):
    submitted = approval(client, order, actor)
    response = client.post(page(order), submitted)
    assert response.status_code == 302 and response.url == reverse("results:review-queue")
    return order.reviews.latest("number")


def test_sections_preserve_the_diagnosis_order_and_project_only_printable_text():
    given = replace(DRAFT, diagnoses="  Maple\r\n\r\nRiver  \n Maple ", gross=" A\r\nB ")
    parsed = read_narrative(given)
    assert parsed["diagnoses"] == ["Maple", "River", "Maple"]
    assert parsed["gross"] == "A\nB"
    assert printed(parsed) == "Diagnoses\nMaple\nRiver\nMaple"
    full = printed(read_narrative(replace(DRAFT, print_mode=PrintMode.FULL)))
    assert all(marker in full for marker in (*PRIVATE, "Maple\nRiver"))


@pytest.mark.parametrize(
    "value",
    [
        "free text",
        {"diagnoses": "Example"},
        replace(DRAFT, diagnoses=" \n\u2003"),
        replace(DRAFT, print_mode=""),
        replace(DRAFT, print_mode="other"),
        replace(DRAFT, diagnoses=3),
        replace(DRAFT, microscopic="Bad\0text"),
        replace(DRAFT, gross="G" * 2001),
        replace(DRAFT, comment="\ud800"),
    ],
)
def test_invalid_narrative_refuses_the_whole_save(pathology, tech, value):
    with pytest.raises(ValidationError):
        enter(tech, pathology, {"NOTE": "Other line", "NAR": value})
    assert not pathology.results.exists()


def test_description_only_edit_needs_a_reason_and_retains_all_staff_versions(
    client, pathology, tech, sup
):
    enter(tech, pathology, {"NAR": DRAFT})
    changed = replace(DRAFT, microscopic="RevisedMarker")
    with pytest.raises(ValidationError, match="why"):
        enter(sup, pathology, {"NAR": changed})
    enter(sup, pathology, {"NAR": changed}, reason=REASON)
    row = pathology.results.get()
    assert row.value_text == "Maple\nRiver" and row.revision == 2
    assert row.narrative == read_narrative(changed)
    assert row.revisions.get(number=1).narrative == read_narrative(DRAFT)
    assert row.revisions.get(number=2).reason == REASON
    client.force_login(tech)
    history = client.get(reverse("results:order", args=[pathology.pk])).content.decode()
    assert all(marker in history for marker in (*PRIVATE, "RevisedMarker", REASON))
    enter(sup, pathology, {"NAR": ("not done", "No findings supplied")}, reason=REASON)
    row.refresh_from_db()
    assert row.narrative is None and not row.value_text and row.not_done_reason
    assert row.revisions.get(number=3).narrative is None


def test_entry_form_keeps_invalid_fields_and_refuses_both_values(client, pathology, tech):
    client.force_login(tech)
    url = reverse("results:enter", args=[pathology.pk])
    name = f"line-{pathology.test.components.get(code='NAR').pk}"
    data = {
        **Controls(client.get(url)).claim(),
        f"{name}-gross": "Typed <text>",
        f"{name}-print": "diagnosis",
    }
    response = client.post(url, data)
    assert "at least one diagnosis" in response.content.decode()
    assert "Typed &lt;text&gt;" in response.content.decode()
    both = client.post(url, {**data, name: "Maple", f"{name}-not-done": "Unused"})
    assert both.status_code == 200 and not pathology.results.exists()
    assert client.post(url, {**data, name: "Maple"}).status_code == 302
    assert pathology.results.get().narrative["gross"] == "Typed <text>"


def test_only_an_independent_authorized_pathologist_can_approve(
    client, waiting, reviewer, sup, tech, authorize_review
):
    with pytest.raises(ValidationError, match="password"):
        review(reviewer, waiting)
    # Each holds the capability and a review grant, so the role and independence decide.
    with pytest.raises(PermissionDenied, match="Pathologist"):
        review(authorize_review(sup), waiting)
    client.force_login(sup)
    page_read = client.get(page(waiting))
    assert signout.FIELD not in Controls(page_read).inputs
    assert dict(page_read.context["form"].fields["decision"].choices) == {
        "returned": "Return them to the entrant"
    }
    with pytest.raises(ValidationError, match="entered or changed"):
        review(authorize_review(tech), waiting)
    assert not SignOff.objects.exists()
    review(sup, waiting, "returned", "Please check the transcription.")
    assert waiting.reviews.get().sign_off_id is None
    complete(tech, waiting)
    signed = approve(client, waiting, reviewer)
    assert signed.number == 2 and signed.is_accepted


def test_previous_author_of_another_line_stays_excluded(client, waiting, reviewer, tech):
    enter(reviewer, waiting, {"NOTE": "Revised"}, reason=REASON)
    enter(tech, waiting, {"NOTE": "Final"}, reason=REASON)
    client.force_login(reviewer)
    assert client.get(page(waiting)).status_code == 302
    with pytest.raises(ValidationError, match="entered or changed"):
        review(reviewer, waiting)
    assert not SignOff.objects.exists()


def test_not_done_still_requires_pathologist_approval(client, pathology, tech, reviewer):
    enter(tech, pathology, {"NAR": ("not done", "No text supplied"), "NOTE": "Complete."})
    complete(tech, pathology)
    with pytest.raises(ValidationError, match="password"):
        review(reviewer, pathology)
    assert approve(client, pathology, reviewer).sign_off_id


def test_signed_facts_are_exact_and_the_audit_keeps_only_the_link(client, waiting, reviewer, tech):
    write_comment(tech, waiting, "Printable test note.")
    signed = approve(client, waiting, reviewer)
    signature = signed.sign_off
    assert signoffs.intact(signature)
    assert signature.meaning == SignOffMeaning.APPROVED
    assert signature.signed_by == signed.reviewed_by == reviewer
    assert signature.signed_at == signed.reviewed_at
    assert signature.record_id == waiting.pk and signature.record_type == "accessions.orderedtest"
    data = signoffs.signed(signature)["record"]
    assert data["order_revision"] == signed.order_revision == waiting.revision
    assert data["comment"] == "Printable test note." and data["comment_revision"] == 1
    assert [line["code"] for line in data["lines"]] == ["NAR", "NOTE"]
    assert data["lines"][0]["narrative"] == read_narrative(DRAFT)
    assert data["lines"][0]["revision"] == 1 and data["lines"][0]["author"] == tech.pk
    event = AuditEvent.objects.get(action="orderedtest.reviewed")
    assert event.actor == reviewer and event.after["sign_off"] == signature.pk
    for audit in AuditEvent.objects.all():
        assert all(word not in str([audit.before, audit.after, audit.reason]) for word in PRIVATE)
    waiting.refresh_from_db()
    assert waiting.status == OrderStatus.REVIEWED


def test_password_required_each_time_and_never_redisplayed(client, waiting, reviewer, monkeypatch):
    posted = approval(client, waiting, reviewer)
    for password in ("", "incorrect-example"):
        response = client.post(page(waiting), {**posted, signout.FIELD: password})
        assert response.status_code == 200 and not SignOff.objects.exists()
        assert Controls(response).inputs[signout.FIELD] == ""
        assert "incorrect-example" not in response.content.decode()
    monkeypatch.setattr(signout.ratelimit, "consume", lambda *a, **k: False)
    response = client.post(page(waiting), posted)
    assert response.status_code == 200 and signout.LIMIT in response.content.decode()
    assert not SignOff.objects.exists() and not Review.objects.exists()


@pytest.mark.parametrize(
    "change", ["actor", "comment", "result", "grant", "role", "password", "app", "time"]
)
def test_stale_or_foreign_approval_saves_nothing(
    client, waiting, tech, reviewer, make_user, monkeypatch, change
):
    posted = approval(client, waiting, reviewer)
    if change == "actor":
        client.force_login(grant_review(make_user("other-reader", "pathologist")))
    elif change == "comment":
        write_comment(tech, waiting, "Changed after reading.")
        posted["shown"] = Controls(client.get(page(waiting))).inputs["shown"]
    elif change == "result":
        enter(tech, waiting, {"NAR": replace(DRAFT, gross="Only this changed.")}, reason=REASON)
        waiting.refresh_from_db()
        posted["expected_revision"] = waiting.revision
    elif change == "grant":
        reviewer.user_permissions.clear()
    elif change == "role":
        reviewer.groups.clear()
    elif change == "password":
        original = signout.confirm

        def changed_between_check_and_approval(*args, **kwargs):
            checked = original(*args, **kwargs)
            reviewer.set_unusable_password()
            reviewer.save(update_fields=["password"])
            return checked

        monkeypatch.setattr(signout, "confirm", changed_between_check_and_approval)
    elif change == "app":
        original = signout.confirm

        def app_added_between_check_and_approval(*args, **kwargs):
            checked = original(*args, **kwargs)
            TOTP.activate(reviewer, generate_totp_secret())
            return checked

        monkeypatch.setattr(signout, "confirm", app_added_between_check_and_approval)
    elif change == "time":
        ticks = iter([0, signout.confirmation.window() + 1])
        monkeypatch.setattr(signout, "monotonic", lambda: next(ticks))
    response = client.post(page(waiting), posted)
    assert response.status_code in (200, 302, 403)
    assert not SignOff.objects.exists() and not Review.objects.exists()
    waiting.refresh_from_db()
    assert waiting.status == OrderStatus.COMPLETE


def test_approval_and_review_rollback_together(client, waiting, reviewer, monkeypatch):
    posted = approval(client, waiting, reviewer)

    def fail(*args, **kwargs):
        assert SignOff.objects.exists() and Review.objects.exists()
        raise RuntimeError("Audit unavailable")

    monkeypatch.setattr("results.services.record_event", fail)
    with pytest.raises(RuntimeError, match="Audit unavailable"):
        client.post(page(waiting), posted)
    waiting.refresh_from_db()
    assert not SignOff.objects.exists() and not Review.objects.exists()
    assert waiting.status == OrderStatus.COMPLETE


def test_database_requires_the_signature_even_for_a_raw_acceptance(waiting, reviewer):
    with pytest.raises(DatabaseError, match="sign-off"), transaction.atomic():
        Review.objects.create(
            order=waiting,
            number=1,
            order_revision=waiting.revision,
            decision="accepted",
            reviewed_by=reviewer,
        )


@pytest.mark.django_db(transaction=True)
def test_concurrent_text_change_fails_approval_of_the_old_reading(client, waiting, tech, reviewer):
    posted = approval(client, waiting, reviewer)
    change = partial(
        enter, tech, waiting, {"NAR": replace(DRAFT, gross="Changed while open.")}, reason=REASON
    )
    _, response = race(change, partial(client.post, page(waiting), posted))
    assert response.status_code == 200
    assert reviews.ORDER_CHANGED in response.content.decode().replace("&#x27;", "'")
    assert not SignOff.objects.exists()


def test_signing_needs_an_active_account_and_a_separate_grant(
    client, waiting, make_user, authorize_review
):
    signer = make_user("candidate", "pathologist")
    client.force_login(signer)
    assert client.get(page(waiting)).status_code == 403
    with pytest.raises(PermissionDenied):
        review(signer, waiting)
    # The capability alone is not enough: the order also needs the person's own review grant.
    signer = grant_review(signer)
    assert client.get(page(waiting)).status_code == 403
    signer = authorize_review(signer)
    posted = approval(client, waiting, signer)
    signer.is_active = False
    signer.save(update_fields=["is_active"])
    assert client.post(page(waiting), posted).status_code in (302, 403)
    assert not SignOff.objects.exists()
    signer.is_active = True
    signer.save(update_fields=["is_active"])
    assert approve(client, waiting, signer).sign_off.signed_by == signer


def test_admin_role_alone_returns_but_does_not_sign_out(
    client, waiting, make_user, authorize_review
):
    admin = authorize_review(make_user("lab-admin", "admin"))
    client.force_login(admin)
    drawn = client.get(page(waiting))
    assert drawn.status_code == 200
    assert signout.FIELD not in Controls(drawn).inputs
    assert dict(drawn.context["form"].fields["decision"].choices) == {
        "returned": "Return them to the entrant"
    }
    forged = {**Controls(drawn).claim(), "decision": "accepted", signout.FIELD: PASSWORD}
    assert client.post(page(waiting), forged).status_code == 403
    with pytest.raises(PermissionDenied, match="Pathologist role"):
        review(admin, waiting)
    assert not SignOff.objects.exists() and not Review.objects.exists()
    admin.groups.add(Group.objects.get_or_create(name="pathologist")[0])
    signature = approve(client, waiting, admin).sign_off
    assert signature.signed_by == admin
    assert signature.signer_roles == "Administrator, Pathologist"


def test_an_account_with_an_authenticator_app_also_gives_a_code(client, waiting, reviewer):
    client.force_login(reviewer)
    assert signout.CODE_FIELD not in Controls(client.get(page(waiting))).inputs
    secret = with_authenticator(reviewer)
    posted = approval(client, waiting, reviewer)
    assert Controls(client.get(page(waiting))).inputs[signout.CODE_FIELD] == ""
    code = code_for(secret)
    wrong = f"{(int(code) + 1) % 10**6:06d}"
    for password, typed in ((PASSWORD, ""), (PASSWORD, wrong), ("incorrect-example", code)):
        response = client.post(
            page(waiting), {**posted, signout.FIELD: password, signout.CODE_FIELD: typed}
        )
        assert response.status_code == 200 and not SignOff.objects.exists()
        assert Controls(response).inputs[signout.CODE_FIELD] == ""
    # The refused password left the code unused, so it still signs out.
    response = client.post(page(waiting), {**posted, signout.CODE_FIELD: code})
    assert response.status_code == 302 and SignOff.objects.count() == 1
    assert Authenticator.objects.get(user=reviewer).last_used_at is not None
    # Sign-out records no confirmation in the session that a later change could reuse.
    assert not client.session.get(AUTHENTICATION_METHODS_SESSION_KEY)


def test_diagnoses_on_distinct_lines_stay_distinct_in_history(client, pathology, tech):
    enter(tech, pathology, {"NAR": replace(DRAFT, diagnoses="Maple\nRiver <example>")})
    changed = replace(DRAFT, diagnoses="Maple River <example>")
    enter(tech, pathology, {"NAR": changed}, reason=REASON)
    client.force_login(tech)
    html = client.get(reverse("results:order", args=[pathology.pk])).content.decode()
    assert html.count("Maple<br>River &lt;example&gt;") == 2
    assert "Maple River &lt;example&gt;" in html
    assert "River <example>" not in html


def _signature(waiting, reviewer, facts):
    return signoffs.sign(
        signer=reviewer,
        meaning=SignOffMeaning.APPROVED,
        record_type=waiting._meta.label_lower,
        record_id=waiting.pk,
        facts=facts,
    )


def _approval_row(waiting, reviewer, signature):
    return Review.objects.create(
        order=waiting,
        number=1,
        order_revision=waiting.revision,
        decision="accepted",
        reviewed_by=reviewer,
        reviewed_at=signature.signed_at,
        sign_off=signature,
    )


def test_database_requires_matching_private_inputs_and_review(waiting, reviewer):
    reading = signout.facts(waiting, None, order_results(waiting))
    with pytest.raises(DatabaseError, match="together"), transaction.atomic():
        _signature(waiting, reviewer, reading)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS results_signout_link IMMEDIATE")
    reading["lines"][0]["narrative"]["gross"] = "Changed text"
    with pytest.raises(DatabaseError, match="current result revisions"), transaction.atomic():
        _approval_row(waiting, reviewer, _signature(waiting, reviewer, reading))
    assert not Review.objects.exists() and not SignOff.objects.exists()


def test_database_keeps_the_review_reading_until_the_order_is_locked(waiting, reviewer, tech):
    reading = signout.facts(waiting, None, order_results(waiting))
    with pytest.raises(DatabaseError, match="current result revisions"), transaction.atomic():
        _approval_row(waiting, reviewer, _signature(waiting, reviewer, reading))
        write_comment(tech, waiting, "Supplied later.")
        waiting.status = OrderStatus.REVIEWED
        waiting.revision += 1
        waiting.save(update_fields=["status", "revision"])
    assert not Review.objects.exists() and not SignOff.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_two_independent_signers_cannot_both_approve_the_same_reading(
    waiting, reviewer, make_user, client, authorize_review
):
    second = authorize_review(make_user("other-signer", "pathologist"))
    other = Client()
    first_post = approval(client, waiting, reviewer)
    second_post = approval(other, waiting, second)
    first, later = race(
        partial(client.post, page(waiting), first_post),
        partial(other.post, page(waiting), second_post),
    )
    assert first.status_code == 302 and later.status_code == 200
    assert SignOff.objects.get().signed_by == reviewer
    assert Review.objects.get().reviewed_by == reviewer


def test_recorded_call_and_audit_never_repeat_internal_sections(waiting, client, tech, reviewer):
    from results import calls
    from results.tests.test_critical_results import call_data

    revision = waiting.results.get(kind="narrative").revisions.get()
    calls.record_call(**call_data(tech, revision))
    client.force_login(tech)
    for name in ("call-log", "record-call"):
        response = client.get(reverse(f"results:{name}", args=[waiting.accession_id]))
        assert response.status_code == 200
        html = response.content.decode()
        assert "Maple" in html and "River" in html
        assert all(marker not in html for marker in PRIVATE)
    review(reviewer, waiting, "returned", "Check GrossMarker.")
    enter(tech, waiting, {"NAR": replace(DRAFT, gross="Updated")}, reason="Correct GrossMarker.")
    assert all(
        marker not in str([event.before, event.after, event.reason])
        for event in AuditEvent.objects.all()
        for marker in PRIVATE
    )
    history = client.get(reverse("results:order", args=[waiting.pk])).content.decode()
    assert "Check GrossMarker." in history and "Correct GrossMarker." in history


def test_an_expired_review_draft_keeps_the_decision_without_confirming_the_signer(
    waiting, client, reviewer
):
    from accessions.tests.test_premises_kept_typing import kept_token
    from accounts.models import KeptDraft
    from results.tests.test_review_kept_typing import end_session_and_keep

    client.force_login(reviewer)
    url = page(waiting)
    drawn = client.get(url)
    controls = Controls(drawn)
    end_session_and_keep(
        client,
        reviewer,
        kept_token(drawn),
        {
            "decision": "returned",
            "reason": "A draft return note.",
            "shown": controls.inputs["shown"],
            "approval": controls.inputs["approval"],
            signout.FIELD: "Example text that must never survive.",
        },
    )
    kept = KeptDraft.objects.get()
    assert kept.values["reason"] == "A draft return note."
    assert "approval" not in kept.values and signout.FIELD not in kept.values
    client.force_login(reviewer)
    refreshed = client.get(url)
    controls = Controls(refreshed)
    assert controls.inputs[signout.FIELD] == ""
    assert "Example text that must never survive." not in refreshed.content.decode()
    posted = {**controls.claim(), "decision": "accepted", "approval": controls.inputs["approval"]}
    refused = client.post(url, posted)
    assert refused.status_code == 200 and signout.PASSWORD in refused.content.decode()
    assert not SignOff.objects.exists()


@pytest.mark.parametrize(
    "invalid",
    [
        {"diagnoses": []},
        {"diagnoses": ["Maple\nRiver"]},
        {"print_mode": "all"},
        {"gross": None},
        {"private_field": "Extra"},
    ],
)
def test_database_rejects_malformed_sections_before_recording_a_revision(pathology, tech, invalid):
    from results.models import Result

    with pytest.raises(DatabaseError, match="narrative"), transaction.atomic():
        Result.objects.create(
            order=pathology,
            component=pathology.test.components.get(code="NAR"),
            kind=ResultKind.NARRATIVE,
            entered_by=tech,
            changed_by=tech,
            value_text="Maple\nRiver",
            narrative=read_narrative(DRAFT) | invalid,
        )


def _staff_narrative(html):
    """The one staff narrative on a page: the words of its status labels, its section labels and
    its numbered diagnoses, in page order, and the whole block's text (the page's Help drawer
    names the same labels, so text checks look only here)."""
    start = re.compile(r"<dl\b[^>]*\bvr-narrative-sections\b[^>]*>")
    assert len(start.findall(html)) == 1
    before, block = start.split(html, 1)
    block = block.split("</dl>", 1)[0]
    head = before.rsplit("<div>", 1)[1]  # the report choice and demonstration mark above it
    statuses = [
        strip_tags(s).strip() for s in re.findall(r"<span\b[^>]*vr-status.*?</span>", head, re.S)
    ]
    labels = [
        " ".join(strip_tags(dt).split()) for dt in re.findall(r"<dt\b[^>]*>(.*?)</dt>", block, re.S)
    ]
    numbered = re.split(r"<ol\b[^>]*\bvr-narrative-diagnoses\b[^>]*>", block, maxsplit=1)[1]
    diagnoses = re.findall(r"<li\b[^>]*>(.*?)</li>", numbered.split("</ol>", 1)[0], re.S)
    return statuses, labels, diagnoses, strip_tags(head + block)


def test_staff_pages_label_each_section_in_report_order_and_number_the_diagnoses(
    client, pathology, tech, reviewer
):
    enter(tech, pathology, {"NAR": DRAFT, "NOTE": "Additional line."})
    client.force_login(tech)
    pages = [
        client.get(reverse(name, args=[pathology.pk]))
        for name in ("results:order", "results:complete")
    ]
    complete(tech, pathology)
    client.force_login(reviewer)
    pages.append(client.get(page(pathology)))
    off = "· Not on the report"
    for response in pages:
        assert response.status_code == 200
        html = response.content.decode()
        statuses, labels, diagnoses, text = _staff_narrative(html)
        assert statuses == ["Diagnosis only"]
        assert labels == [
            f"Gross description {off}",
            f"Microscopic description {off}",
            "Diagnoses",
            f"Narrative comment {off}",
        ]
        assert diagnoses == ["Maple", "River"]
        assert "Only the diagnoses from this line" not in text


def test_a_full_report_names_only_its_filled_sections_and_escapes_each_diagnosis(
    client, pathology, tech
):
    full = Narrative(
        diagnoses="Maple\n\n  River <example>  ", print_mode=PrintMode.FULL, comment="NoteMarker"
    )
    enter(tech, pathology, {"NAR": full})
    client.force_login(tech)
    html = client.get(reverse("results:order", args=[pathology.pk])).content.decode()
    statuses, labels, diagnoses, text = _staff_narrative(html)
    assert statuses == ["Full report"]
    assert labels == ["Diagnoses", "Narrative comment"]
    assert diagnoses == ["Maple", "River &lt;example&gt;"]
    assert "Not on the report" not in text


@pytest.mark.parametrize("demo", [True, False])
def test_a_demonstration_narrative_carries_the_warning_pill_beside_its_report_choice(demo):
    html = render_to_string(
        "results/_narrative.html", {"narrative": read_narrative(DRAFT), "row": {"is_demo": demo}}
    )
    marked = 'data-tone="warning"' in html and "Demonstration value</span>" in html
    assert marked is demo
    assert html.index("Diagnosis only") < html.index("Gross description")
