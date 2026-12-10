"""A fresh choice for every submitted drawing, including a refused form."""

import json
import subprocess
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from django.test import Client as FormClient
from django.urls import reverse
from test_verify2_labels_recovery import PrintInputs, collected_after_edit, login_at
from test_verify_labels_forms import PrintControls

from accounts.models import KeptDraft
from accounts.sessions import sign_in_url
from core.models import AuditEvent
from labels.models import LabelPrint, PrintedSpecimen
from labels.services import update_label_size
from labels.tests.conftest import *  # noqa: F403
from labels.tests.test_kept import past_the_limit
from labels.tests.test_views import nothing_printed, print_button

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("error", ["copies", "changed-stock"])
def test_refused_print_requires_a_new_tick_even_after_correcting_the_error(
    error, cs, sup, accession, add
):
    first, second = add(), add()
    browser = FormClient(enforce_csrf_checks=True)
    browser.force_login(cs)
    url = reverse("labels:accession", args=[accession.pk]) + f"?specimen={first.pk}"
    original = PrintControls(browser.get(url)).values
    assert original["specimens"] == []
    data = {**original, "specimens": [str(second.pk)], "copies": "2"}
    if error == "copies":
        data["copies"] = "11"
    else:
        update_label_size(
            actor=sup, expected_revision=1, width_mm="70", height_mm="35", reason="Synthetic stock"
        )
    refused = browser.post(url, data)
    assert refused.status_code == 200 and nothing_printed()
    if error == "copies":
        assert "copies" in refused.context["form"].errors
    else:
        assert "The label size changed" in str(refused.context["form"].non_field_errors())
    redrawn = PrintControls(refused).values
    # Ruled (redraw keeps the submitted ticks): a page drawn again after the person's own refused
    # submission shows the ticks just submitted and no others, with the refusal and the fresh
    # preview above them (rule 7); a first drawing and a page after sign-in tick nothing.
    assert redrawn["specimens"] == [str(second.pk)]
    page = refused.content.decode()
    if error == "copies":
        assert "Give a number of copies from 1 to" in page
    else:
        assert "The label size changed" in page
        stock = refused.context["stock"]
        assert (stock.width, stock.height) == (70, 35) and stock.text in page  # the new preview
        assert redrawn["shown"] != original["shown"]  # the claim of the page drawn again
    if error == "copies":
        redrawn["copies"] = "2"
    # Submit exactly the successful controls: the ticks are the ones the person submitted.
    retry = browser.post(url, redrawn)
    issued = list(
        AuditEvent.objects.filter(action="labels.printed").values_list("after", flat=True)
    )
    observed = (
        retry["Content-Type"].split(";")[0],
        LabelPrint.objects.count(),
        list(PrintedSpecimen.objects.values_list("code", flat=True)),
        [(event["specimens"], event["labels"]) for event in issued],
    )
    assert observed == ("application/pdf", 1, [second.code], [([second.code], 2)]), (
        f"Response and history: {observed}"
    )


def test_without_scripts_prints_only_the_manually_ticked_specimen(cs, accession, add):
    add()
    chosen = add()
    browser = FormClient(enforce_csrf_checks=True)
    browser.force_login(cs)
    url = reverse("labels:accession", args=[accession.pk])
    page = browser.get(url)
    assert b'method="post"' in page.content and print_button(page.content.decode())
    fields = PrintInputs(page).fields
    assert any(f.get("name") == "specimens" and f["value"] == str(chosen.pk) for f in fields)
    initial = PrintControls(page).values
    assert not initial["specimens"]
    assert nothing_printed()
    response = browser.post(url, {**initial, "specimens": [str(chosen.pk)], "copies": "2"})
    assert response["Content-Type"] == "application/pdf"
    with pdfium.PdfDocument(response.content) as doc:
        assert [p.get_textpage().get_text_range().splitlines()[0] for p in doc] == [chosen.code] * 2
    event = AuditEvent.objects.get(action="labels.printed").after
    assert (event["specimens"], event["labels"]) == ([chosen.code], 2)


def test_select_all_load_and_two_toggles(client, cs, accession, add, leaked):
    first, second = add(), add(decision="accepted")
    add(decision="rejected", rejection_reason=leaked, rejection_note="Empty synthetic container")
    client.force_login(cs)
    page = client.get(reverse("labels:accession", args=[accession.pk]))
    fields = PrintInputs(page).fields
    assert len([f for f in fields if f.get("data-vr-select-all") == "specimens"]) == 1
    assert len([f for f in fields if f.get("type") == "checkbox" and "disabled" in f]) == 1
    # Execute the shipped document listeners on the served inputs with a small DOM adapter.
    harness = """
const fs = require('node:fs'), vm = require('node:vm');
const fields = JSON.parse(fs.readFileSync(0, 'utf8'));
const form = {tagName: 'FORM', querySelectorAll: () => []};
form.elements = fields.map(attrs => ({
    form, type: attrs.type, name: attrs.name, value: attrs.value,
    checked: 'checked' in attrs, disabled: 'disabled' in attrs,
    getAttribute: name => attrs[name],
    closest(selector) {
        return selector === '[data-vr-select-all]' && 'data-vr-select-all' in attrs ? this : null;
    }
}));
const listeners = {};
const masters = form.elements.filter(e => e.getAttribute('data-vr-select-all') === 'specimens');
const doc = {
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    querySelectorAll(selector) {
        if (['[data-vr-select-all]', '[data-vr-select-all="specimens"]'].includes(selector))
            return masters;
        return [];
    },
    querySelector: () => null, getElementById: () => null, documentElement: {setAttribute() {}}
};
const win = {addEventListener() {}, setTimeout: fn => fn()};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {document: doc, window: win});
const master = masters[0];
const state = () => [master.checked, form.elements.filter(e => e !== master && e.checked)
    .map(e => e.value ?? 'disabled-row')];
const observed = [state()];
listeners.DOMContentLoaded.forEach(fn => fn({target: doc}));
observed.push(state());
for (const checked of [true, false]) {
    master.checked = checked;
    listeners.change.forEach(fn => fn({target: master}));
    observed.push(state());
}
process.stdout.write(JSON.stringify(observed));
"""
    script = Path(__file__).resolve().parents[1] / "static/js/app.js"
    result = subprocess.check_output(
        ["node", "-e", harness, str(script)], input=json.dumps(fields), text=True
    )
    assert json.loads(result) == [
        [False, []],
        [False, []],
        [True, [str(first.pk), str(second.pk)]],
        [False, []],
    ]


@pytest.mark.parametrize("use_keep", [False, True], ids=["no-kept-typing", "keep-address"])
def test_sign_in_return_and_later_revisit_both_require_reselection(use_keep, cs, accession, add):
    first, second = add(), add()
    url = reverse("labels:accession", args=[accession.pk]) + f"?specimen={first.pk}"
    browser = FormClient(enforce_csrf_checks=True)
    browser.force_login(cs)
    initial = browser.get(url)
    assert PrintControls(initial).values["specimens"] == []
    past_the_limit(cs)
    assert not browser.get(reverse("account-session")).json()["signed_in"]
    if use_keep:
        collected = collected_after_edit(initial, second.pk, "3")
        kept = browser.post(
            reverse("account-session-keep"), {"forms": collected}, content_type="application/json"
        )
        assert kept.json() == {"held": [True], "kept": 1}
        assert KeptDraft.objects.get(user=cs).values == {"copies": "3"}
    else:
        assert not KeptDraft.objects.filter(user=cs).exists()
    assert login_at(browser, sign_in_url(url), cs) == url
    for expected_copies in ("3" if use_keep else "1", "1"):
        page = browser.get(url)
        controls = PrintControls(page).values
        assert controls["copies"] == expected_copies and controls["specimens"] == []
        assert b"tick the specimens again" in page.content
        blank = browser.post(url, controls)
        assert blank.status_code == 200 and "specimens" in blank.context["form"].errors
        assert nothing_printed()
    assert not KeptDraft.objects.filter(user=cs, taken_at__isnull=True).exists()
