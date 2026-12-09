"""Read the returned HTML after the real keep, expired POST and post-sign-in replay paths."""

import json
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from django.test import Client as BrowserClient
from django.urls import reverse
from test_verify_labels_forms import PrintControls

from accessions.tests.conftest import PASSWORD
from accounts.models import KeptDraft
from accounts.sessions import sign_in_url
from animals.services import update_animal
from core.models import AuditEvent
from labels.models import LabelPrint
from labels.tests.conftest import *  # noqa: F403
from labels.tests.test_kept import past_the_limit

pytestmark = pytest.mark.django_db
SCRIPT = Path(__file__).resolve().parents[1] / "static/js/kept-typing.js"


class PrintInputs(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.active = False
        self.fields = []
        self.feed(page.content.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.active = attrs.get("id") == "label-print-form"
        elif self.active and tag == "input":
            self.fields.append(attrs)

    def handle_endtag(self, tag):
        if tag == "form":
            self.active = False


def collected_after_edit(page, chosen, copies):
    """Run the shipped collector on the controls from this response, with two user edits."""
    harness = """
const fs = require('node:fs');
const vm = require('node:vm');
const {fields, chosen, copies} = JSON.parse(fs.readFileSync(0, 'utf8'));
const elements = fields.map(attrs => ({
    tagName: 'INPUT', name: attrs.name, value: attrs.value || '', type: attrs.type,
    checked: 'checked' in attrs, matches: s => s === ':disabled' && 'disabled' in attrs,
    hasAttribute: k => k in attrs, getAttribute: k => attrs[k], closest: () => null
}));
const form = {elements, closest: () => null, querySelector: () => null};
const marker = elements.find(e => e.hasAttribute('data-vr-kept'));
marker.form = form;
const win = {location: {hash: ''}, addEventListener() {}};
const doc = {
    readyState: 'complete', addEventListener() {},
    querySelectorAll(selector) {
        if (selector === 'input[data-vr-kept]') return [marker];
        if (selector === 'input[data-vr-kept][data-vr-kept-bound]')
            return marker.hasAttribute('data-vr-kept-bound') ? [marker] : [];
        throw Error(selector);
    }
};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'),
    {document: doc, window: win, setTimeout: fn => fn()});
for (const element of elements) {
    if (element.name === 'specimens') element.checked = element.value === chosen;
    if (element.name === 'copies') element.value = copies;
}
process.stdout.write(JSON.stringify(win.vrKeptTyping.collect({commit: true})));
"""
    result = subprocess.check_output(
        ["node", "-e", harness, str(SCRIPT)],
        text=True,
        input=json.dumps(
            {"fields": PrintInputs(page).fields, "chosen": str(chosen), "copies": copies}
        ),
    )
    return json.loads(result)


def login_at(browser, url, user):
    page = browser.get(url)
    assert page.status_code == 200
    response = browser.post(
        url,
        {
            "login": user.username,
            "password": PASSWORD,
            "csrfmiddlewaretoken": browser.cookies["csrftoken"].value,
        },
    )
    assert response.status_code == 302
    return response.url


@pytest.mark.parametrize(
    ("delivery", "copies"),
    [
        ("collector", "3"),
        ("collector", "1"),
        ("expired-post", "3"),
        ("expired-post", ""),
        ("replay", "3"),
    ],
    ids=[
        "keep-changed-copies",
        "keep-checkbox-only",
        "expired-post",
        "expired-post-empty-copies",
        "replay-original-post-with-csrf",
    ],
)
def test_no_ticks_after_sign_in(delivery, copies, cs, sup, rex, accession, add):
    first, second = add(), add()
    browser = BrowserClient(enforce_csrf_checks=True)
    browser.force_login(cs)
    url = reverse("labels:accession", args=[accession.pk])
    # Also exercise the normal single-specimen entry on the successful keep path.
    if delivery == "collector" and copies == "3":
        url += f"?specimen={first.pk}"
    page = browser.get(url)
    original = PrintControls(page).values
    # Ruled (recovered print): nothing is ticked by default, not even the specimen a link names
    assert str(first.pk) not in original["specimens"] and not original["specimens"]
    original.update(specimens=[str(second.pk)], copies=copies)
    past_the_limit(cs)
    if delivery == "expired-post":
        stopped = browser.post(url, original, HTTP_REFERER=f"http://testserver{url}")
        assert stopped.status_code == 302 and reverse("account_login") in stopped.url
        sign_in = stopped.url
    else:
        assert not browser.get(reverse("account-session")).json()["signed_in"]
        sign_in = sign_in_url(url)
    sent = None
    if delivery == "collector":
        sent = collected_after_edit(page, second.pk, copies)
        if sent:
            kept = browser.post(
                reverse("account-session-keep"), {"forms": sent}, content_type="application/json"
            )
            assert kept.json() == {"held": [True], "kept": 1}
    update_animal(
        actor=sup,
        animal_id=rex.pk,
        expected_revision=rex.revision,
        name="Clover",
        reason="Synthetic correction during sign-in",
    )
    assert login_at(browser, sign_in, cs) == url
    if delivery == "replay":
        # The pre-limit tab sends exactly its old successful controls after sign-in.
        # Django rotates the CSRF secret. Its 403 handler offers the typing for recovery.
        replayed = browser.post(url, original, HTTP_REFERER=f"http://testserver{url}")
        assert replayed.status_code == 403 and replayed.context["kept"]
    draft = KeptDraft.objects.filter(user=cs, form=f"labels-print-{accession.pk}").first()
    if draft is not None:
        assert draft.values == {"copies": copies}
    returned = browser.get(url)
    assert returned.status_code == 200 and "Clover" in returned.content.decode()
    drawn = PrintControls(returned).values
    assert drawn["shown"] != original["shown"]
    assert not LabelPrint.objects.exists()
    submitted = browser.post(url, drawn)
    issued = list(
        AuditEvent.objects.filter(action="labels.printed").values_list("after", flat=True)
    )
    assert not drawn["specimens"] and not issued, (
        f"Originally chose only {second.code} with copies={copies!r}. "
        f"Keep collector sent {None if sent is None else len(sent)} form(s). "
        f"Returned ticks={drawn['specimens']}, copies={drawn['copies']}, "
        f"reselection notice={b'tick the specimens again' in returned.content}. "
        f"Submitting without touching a checkbox gave {submitted['Content-Type']}, audit={issued}"
    )
    assert submitted.status_code == 200 and submitted["Content-Type"].startswith("text/html")
    assert b"tick the specimens again" in returned.content
    if copies:
        assert drawn["copies"] == copies
    assert not LabelPrint.objects.exists()
    # Selecting only the second specimen again prints the fresh contents, in the retained quantity.
    if copies:
        chosen = browser.post(url, {**drawn, "specimens": [str(second.pk)]})
        assert chosen["Content-Type"] == "application/pdf"
        audit = AuditEvent.objects.get(action="labels.printed").after
        assert audit["specimens"] == [second.code] and audit["labels"] == int(copies)
