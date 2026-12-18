"""Order file history, role checks, page claims and independent review."""

from dataclasses import replace

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, transaction
from django.urls import reverse
from django.utils import timezone

from accessions.order_models import OrderedTest
from accessions.services import cancel_accession
from accessions.tests.order_fixtures import cancel, place
from accounts import kept
from attachments.inspection import inspect_bytes
from attachments.models import Attachment, AttachmentBlob
from attachments.services import attach, withdraw_attachment
from attachments.templatetags.attachment_files import record_files
from authorizations.tests.helpers import authorize
from core.models import AccessRecord, AuditEvent
from results import order_images as files
from results.order_image_models import OrderFile, OrderFileRevision
from results.review_selectors import review_queue
from results.tests.conftest import complete, review
from results.tests.test_order_images_rendering import diagram, inspected
from results.tests.test_review_concurrency import race, reviewing

pytestmark = pytest.mark.django_db

CAPTION = "A blue square beside a yellow circle"
REASON = "Correct the diagram label"


def shown(actor, order, action="add", revision=None):
    return files.claim(actor, OrderedTest.objects.get(pk=order.pk), action, revision)


def add_image(actor, order, **fields):
    fields.setdefault("caption", CAPTION)
    fields.setdefault("selected", True)
    fields.setdefault("upload", inspected())
    fields.setdefault("shown", shown(actor, order))
    return files.add_file(actor=actor, order_id=order.pk, **fields)


def edit(actor, order, revision, **fields):
    fields.setdefault("caption", revision.caption)
    fields.setdefault("selected", not revision.selected)
    fields.setdefault("reason", REASON)
    fields.setdefault("shown", shown(actor, order, "change", revision))
    return files.change_image(actor=actor, order_id=order.pk, file_id=revision.file_id, **fields)


def withdraw(actor, order, revision, **fields):
    fields.setdefault("reason", REASON)
    fields.setdefault("shown", shown(actor, order, "withdraw", revision))
    return files.withdraw_file(actor=actor, order_id=order.pk, file_id=revision.file_id, **fields)


def test_inspected_original_and_attributed_image_revisions(order, tech, sup):
    raw = inspected()
    fake = replace(raw, sha256="0" * 64, size=2, content_type="text/plain", extension="txt")
    first = add_image(tech, order, upload=fake, selected=False)
    original = Attachment.objects.get()
    assert original.sha256 == raw.sha256 and original.size == len(raw.data)
    assert original.content_type == "image/png" and bytes(original.blob.data) == raw.data
    assert original.owner_id == str(order.pk) and original.uploaded_by == tech
    second = edit(sup, order, first, caption="Square and circle")
    assert files.manifest(order.pk) == [
        {
            "file": original.pk,
            "revision": second.pk,
            "caption": second.caption,
            "source_sha256": raw.sha256,
            "sha256": first.file.sha256,
        }
    ]
    assert first.file.sha256 != original.sha256
    assert second.selected and second.changed_by == sup and second.number == 2
    assert second.reason == REASON and second.order_revision == order.revision + 2
    first.refresh_from_db()
    assert not first.selected and first.caption == CAPTION and first.changed_by == tech
    audit = AuditEvent.objects.get(action="orderedtest.image_changed")
    assert audit.actor == sup and audit.after["file_revision"] == second.pk
    assert CAPTION not in str(audit.after) and raw.name not in str(audit.after)
    assert str(original.pk) == str(first.file.pk)


@pytest.mark.parametrize(
    "changes",
    [
        {"caption": "   "},
        {"caption": "A\nB"},
        {"caption": "x" * 241},
        {"caption": "\x00"},
        {"selected": "yes"},
        {"selected": 1},
        {"shown": "expired"},
    ],
)
def test_rejected_change_keeps_nothing(order, tech, changes):
    with pytest.raises(ValidationError):
        add_image(tech, order, **changes)
    assert not Attachment.objects.exists() and not OrderFile.objects.exists()
    assert not AuditEvent.objects.filter(action="attachment.added").exists()
    assert OrderedTest.objects.get(pk=order.pk).revision == order.revision


def test_files_are_inspected_again_and_nonimages_stay_private(order, tech):
    memo = inspect_bytes("memo.txt", b"Staff only memo")
    for upload in (replace(inspected(), data=b"broken"), memo):
        with pytest.raises(ValidationError):
            add_image(tech, order, upload=upload)
    row = add_image(tech, order, upload=memo, selected=False, caption="")
    assert row.file.rendition is None
    assert files.manifest(order.pk) == []
    with pytest.raises(ValidationError):
        edit(tech, order, row, caption="Pretend image")


def test_service_checks_actor_scope_ownership_and_change_reason(
    order, tech, sup, cs, titre, serology
):
    with pytest.raises(PermissionDenied):
        add_image(cs, order)
    first = add_image(tech, order)
    other = place(tech, order.specimen, titre)[0]
    authorize(sup, sup, serology)  # entry on the other order too: only the file's owner refuses
    for operation in (edit, withdraw):
        with pytest.raises(ValidationError):
            operation(sup, other, first)
        with pytest.raises(ValidationError):
            operation(sup, order, first, reason=" ")
    with pytest.raises(PermissionDenied):
        withdraw(tech, order, first)
    with pytest.raises(ValidationError):
        edit(sup, order, first, selected=first.selected)
    with pytest.raises(PermissionDenied):
        attach(actor=tech, owner=order, files=[inspected()])
    with pytest.raises(PermissionDenied):
        withdraw_attachment(actor=sup, attachment_id=first.file_id, reason=REASON)
    assert OrderFileRevision.objects.count() == 1
    tech.groups.clear()
    with pytest.raises(PermissionDenied):
        edit(tech, order, first)


@pytest.mark.parametrize("cancel_whole", [True, False])
def test_cancelled_orders_keep_files_and_take_no_changes(order, tech, cs, sup, cancel_whole):
    first = add_image(tech, order)
    if cancel_whole:
        order.accession.refresh_from_db()
        cancel_accession(
            actor=cs,
            accession_id=order.accession_id,
            expected_revision=order.accession.revision,
            reason=REASON,
        )
    else:
        cancel(cs, order)
    with pytest.raises(ValidationError, match="cancelled"):
        add_image(tech, order)
    with pytest.raises(ValidationError, match="cancelled"):
        withdraw(sup, order, first)


def test_private_downloads_and_withdrawal(client, order, tech, sup, make_user, clinic):
    from reports.tests.test_portal import portal_account

    image = add_image(tech, order)
    portal = portal_account(make_user, "portal-reader", clinic, whole=True)
    url = reverse("attachments:download", args=[image.file_id])
    assert not record_files(order, "portal", portal)["files"]
    client.force_login(portal)
    assert client.get(url).status_code == 404
    assert client.get(reverse("results:file-add", args=[order.pk])).status_code == 403
    assert not AccessRecord.objects.filter(kind="file").exists()
    client.force_login(tech)
    original = client.get(url)
    assert original.content == inspected().data
    assert original["Content-Disposition"].startswith("attachment;")
    assert inspected().name not in original["Content-Disposition"]
    assert "no-store" in original["Cache-Control"]
    assert AccessRecord.objects.get(kind="file").object_id == str(image.file_id)
    withdrawn = withdraw(sup, order, image)
    assert withdrawn.withdrawn and not withdrawn.selected and files.manifest(order.pk) == []
    assert client.get(url).status_code == 403
    assert b"data:image/jpeg" not in client.get(reverse("results:order", args=[order.pk])).content
    client.force_login(sup)
    assert client.get(url).content == original.content
    assert AccessRecord.objects.filter(kind="file").count() == 2
    with pytest.raises(ValidationError):
        edit(sup, order, withdrawn)
    assert Attachment.objects.get().withdrawal_reason == REASON


def test_staff_listing_skips_withdrawn_bytes_and_loads_live_previews_together(
    order, tech, sup, django_assert_num_queries
):
    first = add_image(tech, order)
    withdrawn = add_image(tech, order, caption="Retired square")
    withdraw(sup, order, withdrawn)
    last = add_image(tech, order, selected=False, caption="Staff copy")
    with django_assert_num_queries(1):
        rows = files.staff_files(order)
        assert [item["picture"]["caption"] if item["picture"] else None for item in rows] == [
            first.caption,
            None,
            last.caption,
        ]
        assert rows[1]["revision"].preview is None
        assert "rendition" in rows[1]["revision"].file.get_deferred_fields()


def test_completion_review_and_withdrawal_have_fresh_claims(
    order, tech, sup, reviewer, complete_order_of, authorize_review
):
    image = add_image(sup, order)
    done = complete_order_of(order)
    before = reviewing(reviewer, done)
    older = shown(sup, done, "withdraw", image)
    with pytest.raises(ValidationError):
        add_image(tech, done)
    image = edit(tech, done, image, caption="New label", selected=True)
    with pytest.raises(ValidationError, match="order changed"):
        before()
    with pytest.raises(ValidationError, match="changed"):
        withdraw(sup, done, image, shown=older)
    # The image's author holds a review grant too, so only independence refuses the review.
    author = authorize_review(sup)
    assert not review_queue(author, mine=True).exists()
    with pytest.raises(ValidationError, match="someone else"):
        review(author, done)
    first = review(reviewer, done, "returned", "Check the caption.").review
    assert first.image_manifest == files.manifest(done.pk)
    image = edit(tech, done, image)
    complete(tech, done)
    approved = review(reviewer, done).review
    assert not approved.image_manifest
    with pytest.raises(ValidationError, match="reviewed"):
        withdraw(sup, done, image)


def test_limits_include_other_orders_but_release_a_slot_on_withdrawal(
    order, tech, sup, titre, serology, monkeypatch
):
    monkeypatch.setattr(files, "MAX_SELECTED", 1)
    other = place(tech, order.specimen, titre)[0]
    authorize(sup, tech, serology)  # entry on both orders: only the accession's limit refuses
    first = add_image(tech, order)
    with pytest.raises(ValidationError, match="images for this accession"):
        add_image(tech, other)
    withdraw(sup, order, first)
    add_image(tech, other)
    monkeypatch.setattr(files, "MAX_FILES", 1)
    with pytest.raises(ValidationError, match="current files"):
        add_image(tech, other, selected=False)


def test_audit_failure_rolls_back_the_whole_change(order, tech, monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("synthetic audit refusal")

    monkeypatch.setattr("results.services.record_event", fail)
    with pytest.raises(RuntimeError):
        add_image(tech, order)
    assert not OrderFile.objects.exists() and not Attachment.objects.exists()
    assert not AuditEvent.objects.filter(action="attachment.added").exists()


def test_original_copy_and_history_are_immutable(order, tech):
    first = add_image(tech, order)
    for action in (
        lambda: OrderFileRevision.objects.all().update(caption="Changed"),
        lambda: OrderFileRevision.objects.all().delete(),
        lambda: OrderFile.objects.all().update(width=2),
        lambda: AttachmentBlob.objects.all().update(data=b"x"),
        lambda: Attachment.objects.all().update(original_name="replacement.png"),
        lambda: OrderFileRevision.objects.create(
            file=first.file,
            number=3,
            caption="Gap",
            selected=True,
            changed_by=tech,
            reason=REASON,
            order_revision=first.order_revision + 1,
        ),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            action()


@pytest.mark.parametrize("selected", ["0", "off", "no", "true", ["false", "on"], ["on", "on"]])
def test_only_one_checked_box_can_select_an_image(client, tech, order, selected):
    client.force_login(tech)
    url = reverse("results:file-add", args=[order.pk])
    data = {
        "shown": client.get(url).context["form"].initial["shown"],
        "caption": CAPTION,
        "upload": SimpleUploadedFile("example.png", diagram()),
        "selected": selected,
    }
    result = client.post(url, data)
    assert result.status_code == 200
    form = result.context["form"]
    assert "selected" in form.errors and form["selected"].value() is False
    assert not OrderFileRevision.objects.exists()


def test_ambiguous_edit_refuses_to_change_an_existing_print_choice(client, tech, order):
    row = add_image(tech, order)
    client.force_login(tech)
    url = reverse("results:image-edit", args=[order.pk, row.file_id])
    data = {
        "shown": client.get(url).context["form"].initial["shown"],
        "caption": "Revised label",
        "selected": ["on", "off"],
        "reason": REASON,
    }
    result = client.post(url, data)
    form = result.context["form"]
    assert "selected" in form.errors and form["selected"].value() is False
    assert OrderFileRevision.objects.get() == row
    assert files.manifest(order.pk)[0]["caption"] == CAPTION


def test_form_keeps_caption_and_shows_current_choice_after_stale_post(order, tech, sup, client):
    client.force_login(tech)
    add = reverse("results:file-add", args=[order.pk])
    page = client.get(add)
    data = {"shown": page.context["form"].initial["shown"], "caption": CAPTION}
    bad = client.post(add, {**data, "upload": SimpleUploadedFile("bad.png", b"bad")})
    assert CAPTION in bad.content.decode() and "Choose your file again" in bad.content.decode()
    good = client.post(add, {**data, "upload": SimpleUploadedFile("good.png", diagram())})
    assert good.status_code == 302
    row = OrderFileRevision.objects.get()
    url = reverse("results:image-edit", args=[order.pk, row.file_id])
    old = client.get(url).context["form"].initial["shown"]
    edit(sup, order, row, caption="Recent caption")
    stale = client.post(url, {"shown": old, "caption": "My edits", "reason": REASON})
    assert files.STALE in stale.content.decode()
    assert "Recent caption" in stale.content.decode() and "My edits" in stale.content.decode()
    assert OrderFileRevision.objects.count() == 2


@pytest.mark.parametrize("changed", [False, True])
def test_recovered_caption_carries_the_reading_and_choice_it_was_typed_against(
    client, order, tech, sup, rf, changed
):
    image = add_image(tech, order, selected=False)
    client.force_login(tech)
    url = reverse("results:image-edit", args=[order.pk, image.file_id])
    original = client.get(url).context["form"]
    draft = {"caption": "Draft heading", "selected": "on", "reason": REASON}
    saved = kept.Taken(
        {**draft, "shown": original.initial["shown"]},
        timezone.now(),
        kept.controls_of(original),
        False,
        kept.drawn_revision(original),
    )
    if changed:
        edit(sup, order, image, caption="Current heading", selected=False)
    current = client.get(url).context["form"]
    notice = kept.prepare(rf.get(url), current, f"results-file-change-{image.file_id}", taken=saved)
    assert notice["restored"] and not notice["missed"]
    assert bool(notice["changed"]) == changed
    assert current["selected"].value() is True and current["caption"].value() == draft["caption"]
    hidden = {
        field.name: field.field.widget.format_value(field.value())
        for field in current.hidden_fields()
    }
    assert hidden["shown"] == original.initial["shown"]
    response = client.post(url, {**draft, **hidden})
    if changed:
        assert response.status_code == 200 and files.STALE in response.content.decode()
        assert "Current heading" in response.content.decode()
        assert response.context["form"]["selected"].value() is False
        assert not files.manifest(order.pk)
    else:
        assert response.status_code == 302
        assert files.manifest(order.pk)[0]["caption"] == draft["caption"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("review_first", [True, False])
def test_review_racing_withdrawal(order, tech, sup, reviewer, complete_order_of, review_first):
    image = add_image(tech, order)
    done = complete_order_of(order)
    check = reviewing(reviewer, done)
    before = shown(sup, done, "withdraw", image)

    def remove():
        return withdraw(sup, done, image, shown=before)

    first, second = race(check, remove) if review_first else race(remove, check)
    assert not isinstance(first, Exception)
    assert isinstance(second, ValidationError)
    assert ("reviewed" if review_first else "order changed") in str(second)
    assert Attachment.objects.get().is_withdrawn is not review_first


@pytest.mark.django_db(transaction=True)
def test_concurrent_selections_on_two_orders_share_the_accession_limit(
    order, tech, sup, titre, serology, monkeypatch
):
    monkeypatch.setattr(files, "MAX_SELECTED", 1)
    other = place(tech, order.specimen, titre)[0]
    authorize(sup, sup, serology)  # entry on the other order: only the shared limit refuses
    first_claim, second_claim = shown(tech, order), shown(sup, other)
    first, second = race(
        lambda: add_image(tech, order, shown=first_claim),
        lambda: add_image(sup, other, shown=second_claim),
    )
    assert isinstance(first, OrderFileRevision)
    assert isinstance(second, ValidationError)
    assert files.manifest(order.pk)[0]["revision"] == first.pk
    assert not files.manifest(other.pk)
    assert Attachment.objects.count() == 1
