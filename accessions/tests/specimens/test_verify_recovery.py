"""Recover an expired operator's draft and submit the controls returned by the real page."""

from datetime import timedelta
from html.parser import HTMLParser

import pytest
from django.db.models.functions import Now
from django.urls import reverse

from accessions.services import correct_accession
from accessions.specimen_models import RejectionReason, Specimen
from accessions.specimens import correct_specimen, create_rejection_reason, update_rejection_reason
from accessions.tests.conftest import PASSWORD
from accounts.kept import FIELD
from accounts.models import AccountSession, KeptDraft
from catalog.services import update_specimen_type


class RecordForm(HTMLParser):
    """Successful controls of the form carrying the recovery marker; retain repeated checkboxes."""

    def __init__(self, page):
        super().__init__()
        self.forms = []
        self.controls = None
        self.select = self.textarea = None
        self.feed(page)
        (self.values,) = [form for form in self.forms if FIELD in form]

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        name = attrs.get("name")
        if tag == "form":
            self.controls = {}
            self.forms.append(self.controls)
        elif self.controls is None or "disabled" in attrs:
            return
        elif tag == "input" and name:
            kind = attrs.get("type", "text")
            if kind in {"checkbox", "radio"} and "checked" not in attrs:
                return
            value = attrs.get("value", "on" if kind == "checkbox" else "")
            if kind == "checkbox":
                self.controls.setdefault(name, []).append(value)
            elif kind != "submit":
                self.controls[name] = value
        elif tag == "select":
            self.select = name
        elif tag == "option" and self.select:
            if self.select not in self.controls or "selected" in attrs:
                self.controls[self.select] = attrs.get("value", "")
        elif tag == "textarea" and name:
            self.textarea = name
            self.controls[name] = ""

    def handle_endtag(self, tag):
        if tag == "form":
            self.controls = None
        elif tag == "select":
            self.select = None
        elif tag == "textarea" and self.textarea is not None:
            # HTML discards a single leading newline in a textarea.
            self.controls[self.textarea] = self.controls[self.textarea].removeprefix("\n")
            self.textarea = None

    def handle_data(self, data):
        if self.textarea:
            self.controls[self.textarea] += data


def sign_in(client, user):
    result = client.post(reverse("account_login"), {"login": user.username, "password": PASSWORD})
    assert result.status_code == 302
    return AccountSession.objects.get(user=user, ended_at__isnull=True)


def recover(client, user, url, edits, intervening_save):
    original_session = sign_in(client, user)
    original = client.get(url)
    assert original.status_code == 200
    draft = RecordForm(original.content.decode()).values | edits
    # Session limits use the PostgreSQL clock, including when the accession clock is pinned.
    AccountSession.objects.filter(pk=original_session.pk).update(
        last_active_at=Now() - timedelta(hours=2)
    )
    expired = client.post(url, draft)
    assert expired.status_code == 302 and reverse("account_login") in expired.url
    original_session.refresh_from_db()
    assert original_session.ending == AccountSession.Ending.INACTIVITY
    assert KeptDraft.objects.get(user=user, session=original_session).values
    intervening_save()
    assert sign_in(client, user).pk != original_session.pk
    page = client.get(url)
    assert page.status_code == 200 and b"data-vr-kept-restored" in page.content
    return RecordForm(page.content.decode()).values


@pytest.mark.django_db
@pytest.mark.parametrize("changed", ["date", "type"])
def test_add_after_sign_in_keeps_the_claim_used_when_typing(
    client, cs, sup, accession, subject, serum, changed
):
    url = reverse("accessions:specimen-add", args=[accession.pk])
    edits = {
        "subject": str(subject.pk),
        "specimen_type": str(serum.pk),
        "containers": "7",
        "coolant_state": "cold",
        "container_problems": ["leaked", "unlabelled"],
        "decision": "accepted",
    }

    def change():
        if changed == "date":
            correct_accession(
                actor=sup,
                accession_id=accession.pk,
                expected_revision=1,
                reason="Receipt slip rechecked",
                collected_on=accession.collected_on - timedelta(days=2),
            )
        else:
            update_specimen_type(
                actor=sup,
                specimen_type_id=serum.pk,
                expected_revision=1,
                reason="Label rechecked",
                name="Revised serum description",
            )

    recovered = recover(client, cs, url, edits, change)
    assert recovered["containers"] == "7"
    assert recovered["container_problems"] == edits["container_problems"]
    result = client.post(url, recovered)
    assert not Specimen.objects.filter(accession=accession).exists(), (
        changed,
        list(Specimen.objects.values("collected_on", "specimen_type__name", "containers")),
    )
    assert result.status_code == 200 and result.context["form"].errors
    assert RecordForm(result.content.decode()).values["containers"] == "7"


@pytest.mark.django_db
@pytest.mark.parametrize("page", ["correct", "decide"])
def test_recovered_specimen_change_keeps_the_original_revision(client, cs, sup, add, leaked, page):
    row = add()
    url = reverse(f"accessions:specimen-{page}", args=[row.pk])
    edits = {
        "decision": "rejected",
        "rejection_reason": str(leaked.pk),
        "rejection_note": "Leak observed at receipt",
    }
    if page == "correct":
        edits.update(containers="3", reason="Count from intake slip")

    def change():
        correct_specimen(
            actor=sup,
            specimen_id=row.pk,
            expected_revision=row.revision,
            containers=4,
            reason="Checked tube count",
        )

    recovered = recover(client, cs, url, edits, change)
    assert recovered["rejection_note"] == edits["rejection_note"]
    result = client.post(url, recovered)
    row.refresh_from_db()
    assert (row.containers, row.revision, row.decision) == (4, 2, "pending")
    assert result.status_code == 200 and result.context["form"].non_field_errors()
    assert RecordForm(result.content.decode()).values["rejection_note"] == edits["rejection_note"]


@pytest.mark.django_db
def test_recovered_reason_edit_keeps_the_original_revision(client, sup, make_user, leaked):
    other = make_user("reason-keeper", "supervisor")
    url = reverse("accessions:rejection-reason-edit", args=[leaked.pk])
    edits = {"label": "Seal broken on arrival", "reason": "Intake wording"}

    def change():
        update_rejection_reason(
            actor=other,
            reason_id=leaked.pk,
            expected_revision=1,
            reason="Checked in the laboratory",
            label="Tube leaked during transport",
        )

    recovered = recover(client, sup, url, edits, change)
    assert recovered["label"] == edits["label"]
    result = client.post(url, recovered)
    leaked.refresh_from_db()
    assert (leaked.label, leaked.revision) == ("Tube leaked during transport", 2)
    assert result.status_code == 200 and result.context["form"].non_field_errors()
    assert RecordForm(result.content.decode()).values["label"] == edits["label"]


@pytest.mark.django_db
def test_recovered_new_reason_respects_a_code_taken_in_the_meantime(client, sup, make_user):
    other = make_user("reason-keeper", "supervisor")
    url = reverse("accessions:rejection-reason-create")
    edits = {"label": "Seal broken on arrival", "code": "BROKEN"}

    def change():
        create_rejection_reason(actor=other, code="BROKEN", label="Tube broken in transit")

    recovered = recover(client, sup, url, edits, change)
    assert recovered["label"] == edits["label"] and recovered["code"] == edits["code"]
    result = client.post(url, recovered)
    assert result.status_code == 200 and result.context["form"].errors
    assert RejectionReason.objects.get(code="BROKEN").label == "Tube broken in transit"
    assert RecordForm(result.content.decode()).values["label"] == edits["label"]


@pytest.mark.django_db
@pytest.mark.parametrize("page", ["decide", "correct"])
def test_recovered_rejection_still_checks_the_wording_chosen_before_expiry(
    client, cs, sup, add, leaked, page
):
    row = add()
    url = reverse(f"accessions:specimen-{page}", args=[row.pk])
    edits = {
        "decision": "rejected",
        "rejection_reason": str(leaked.pk),
        "rejection_note": "Leak at the cap",
    }
    if page == "correct":
        edits["reason"] = "Intake slip checked"

    def change():
        update_rejection_reason(
            actor=sup,
            reason_id=leaked.pk,
            expected_revision=1,
            label="Insufficient volume",
            reason="Use the revised wording",
        )

    recovered = recover(client, cs, url, edits, change)
    result = client.post(url, recovered)
    row.refresh_from_db()
    assert (row.decision, row.revision, row.rejection_reason_id) == ("pending", 1, None)
    assert result.status_code == 200 and result.context["form"].errors
    assert RecordForm(result.content.decode()).values["rejection_note"] == edits["rejection_note"]


@pytest.mark.django_db
def test_recovered_add_restores_all_choice_widget_kinds(client, cs, sup, accession, subject, edta):
    url = reverse("accessions:specimen-add", args=[accession.pk])
    edits = {
        "subject": str(subject.pk),
        "specimen_type": str(edta.pk),
        "containers": "3",
        "coolant_state": "warm",
        "container_problems": ["broken", "wrong_tube"],
        "decision": "deviation",
        "deviation": "Warm packs on arrival",
        "client_consulted": ["on"],
        "client_asked": ["on"],
        "report_statement": "Interpret temperature-sensitive measurements with care",
    }

    def change_unrelated_record():
        create_rejection_reason(actor=sup, code="EMPTY", label="Empty container")

    recovered = recover(client, cs, url, edits, change_unrelated_record)
    assert {key: recovered.get(key) for key in edits} == edits
    assert client.post(url, recovered).status_code == 302
    row = Specimen.objects.get(accession=accession)
    assert (row.decision, row.specimen_type_id, row.coolant_state) == ("deviation", edta.pk, "warm")
    assert row.client_consulted and row.client_asked
    assert set(row.container_problems) == {"broken", "wrong_tube"}
