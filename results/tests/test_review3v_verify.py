"""Verification of ERM-01 and ERM-02 at 8ec56f9 (2026-12-10), with synthetic data.

ERM-01: a page drawn again after a refusal shows no message decided from saved state that its own
final reading contradicts, and says from its own reading that the record changed or closed; when
nothing changed in between, the refusal's own message is still shown (rule 30, ER-08 ruling).
ERM-02: every link and control the accession page's Results panel adds has a name nothing else on
that page has (AGENTS.md 5, docs/ui-standards.md section 3).
"""

from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import ValidationError
from django.db import connections
from django.urls import reverse

from accessions.order_models import OrderedTest, OrderStatus
from accessions.services import cancel_accession
from accessions.tests.order_fixtures import place
from catalog.lab_tests import add_component, create_test
from catalog.models import ResultKind
from catalog.tests.method_helpers import approve_for_orders
from results import services, views
from results.models import OrderComment, Result
from results.tests.conftest import complete, enter, write_comment
from results.tests.test_review3_merge import Names, clashes, region_clashes, results_link
from results.tests.test_verify2_claims import EntryControls, submit

pytestmark = pytest.mark.django_db

FILLED = {"ALB": "4.0", "GLU": "5.00", "RATIO": "1", "NOTE": "Synthetic note."}


def messages_of(response):
    form = response.context["form"]
    return [m for errors in form.errors.as_data().values() for e in errors for m in e.messages]


def line_name(data, index=0):
    return [key for key in data if key.startswith("line-") and key.count("-") == 1][index]


def refusing_then(monkeypatch, name, change):
    """Patch views.<name> to run the real service and, when it refuses, run `change` on a second
    connection before the refusal reaches the view (so the page is drawn after it)."""
    real = getattr(views, name)
    seen = []

    def run_change():
        try:
            change()
        finally:
            connections.close_all()

    def patched(**kwargs):
        try:
            return real(**kwargs)
        except ValidationError as exc:
            seen.extend(exc.messages)
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(run_change).result(timeout=60)
            raise

    monkeypatch.setattr(views, name, patched)
    return seen


# --- ERM-01: the entry page ---------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_entry_reason_needed_is_not_kept_when_a_colleague_saved_the_same_value(
    client, tech, sup, order, monkeypatch
):
    enter(tech, order, {"ALB": "4.0"})
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    alb = line_name(data)
    data[alb] = "4.5"  # a change of a saved value, without a reason
    seen = refusing_then(
        monkeypatch,
        "save_results",
        lambda: enter(sup, order, {"ALB": "4.5"}, reason="Synthetic recheck by a colleague."),
    )
    refused = submit(client, url, data)
    assert services.REASON_NEEDED in seen
    assert refused.status_code == 200
    assert Result.objects.get(order=order).value_text == "4.5"
    shown = messages_of(refused)
    assert services.ORDER_CHANGED in shown
    assert services.REASON_NEEDED not in shown, shown  # 4.5 is what is saved now
    assert EntryControls(refused).inputs[alb] == "4.5"


@pytest.mark.parametrize(
    "refusal", ["nothing-changed", "reason-needed", "reason-unused", "keep-line"]
)
def test_entry_refusal_is_still_said_when_nothing_changed_in_between(client, tech, order, refusal):
    enter(tech, order, {"ALB": "4.0"})
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    alb, glu = line_name(data, 0), line_name(data, 1)
    expected = {
        "nothing-changed": services.NOTHING_CHANGED,
        "reason-needed": services.REASON_NEEDED,
        "reason-unused": services.REASON_UNUSED,
        "keep-line": services.KEEP_LINE,
    }[refusal]
    if refusal == "reason-needed":
        data[alb] = "4.5"
    elif refusal == "reason-unused":
        data[glu] = "5.00"
        data["reason"] = "Synthetic reason where none is asked."
    elif refusal == "keep-line":
        data[alb] = ""
        data[glu] = "5.00"
    refused = submit(client, url, data)
    assert refused.status_code == 200
    shown = messages_of(refused)
    assert expected in shown, shown
    assert services.ORDER_CHANGED not in shown


# --- ERM-01: the comment page -------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_comment_reason_needed_is_not_kept_when_a_colleague_wrote_the_same_text(
    client, tech, sup, order, monkeypatch
):
    write_comment(sup, order, "Synthetic comment A.")
    client.force_login(tech)
    url = reverse("results:comment", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    data["text"] = "Synthetic comment B."  # a change, without a reason
    seen = refusing_then(
        monkeypatch,
        "save_comment",
        lambda: write_comment(sup, order, "Synthetic comment B.", reason="Synthetic change."),
    )
    refused = submit(client, url, data)
    assert services.COMMENT_REASON_NEEDED in seen
    assert refused.status_code == 200
    shown = messages_of(refused)
    assert services.COMMENT_CHANGED in shown
    assert services.COMMENT_REASON_NEEDED not in shown, shown
    redrawn = EntryControls(refused)
    assert redrawn.inputs["text"] == "Synthetic comment B."
    assert redrawn.inputs["expected_revision"] == "2"


@pytest.mark.parametrize("refusal", ["unchanged", "reason-needed"])
def test_comment_refusal_is_still_said_when_nothing_changed_in_between(
    client, tech, sup, order, refusal
):
    write_comment(sup, order, "Synthetic comment A.")
    client.force_login(tech)
    url = reverse("results:comment", args=[order.pk])
    data = EntryControls(client.get(url)).submission()
    if refusal == "unchanged":
        data["reason"] = "Synthetic: posted unchanged."
        expected = services.COMMENT_UNCHANGED
    else:
        data["text"] = "Synthetic comment B."
        expected = services.COMMENT_REASON_NEEDED
    refused = submit(client, url, data)
    assert refused.status_code == 200
    shown = messages_of(refused)
    assert expected in shown, shown
    assert services.COMMENT_CHANGED not in shown


def test_comment_reason_unused_cannot_be_posted_from_the_page(client, tech, order):
    """COMMENT_REASON_UNUSED is the service's alone: the page drawn without a comment has no
    reason field and does not read one, so a first comment posted with a reason is saved."""
    client.force_login(tech)
    url = reverse("results:comment", args=[order.pk])
    page = client.get(url)
    assert 'name="reason"' not in page.content.decode()
    data = {"expected_revision": "0", "text": "Synthetic first comment.", "reason": "Not asked."}
    assert client.post(url, data).status_code == 302
    assert OrderComment.objects.get(order=order).text == "Synthetic first comment."


# --- ERM-01: the completion page ----------------------------------------------------------------


def fill(tech, order, value):
    enter(tech, order, {**FILLED, "HW": value("NEG").pk})


def test_completion_after_a_colleague_completes_says_changed_then_already_complete(
    client, tech, sup, order, value
):
    fill(tech, order, value)
    client.force_login(tech)
    url = reverse("results:complete", args=[order.pk])
    drawn = EntryControls(client.get(url)).submission()
    complete(sup, order)
    refused = submit(client, url, drawn)
    assert refused.status_code == 200
    shown = messages_of(refused)
    assert services.ORDER_CHANGED in shown, shown
    assert not [m for m in shown if m.startswith("Every line needs a value")]
    redrawn = EntryControls(refused)
    order.refresh_from_db()
    assert redrawn.inputs["expected_revision"] == str(order.revision)
    # The retry, nothing changed in between: the refusal says why.
    again = submit(client, url, redrawn.submission())
    assert again.status_code == 200
    shown = messages_of(again)
    assert services.ALREADY_COMPLETE in shown, shown
    assert services.ORDER_CHANGED not in shown
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.COMPLETE


@pytest.mark.django_db(transaction=True)
def test_already_complete_refusal_then_a_colleague_change_says_changed(
    client, tech, sup, order, value, monkeypatch
):
    fill(tech, order, value)
    complete(tech, order)
    client.force_login(tech)
    url = reverse("results:complete", args=[order.pk])
    drawn = EntryControls(client.get(url)).submission()
    seen = refusing_then(
        monkeypatch,
        "complete_order",
        lambda: enter(sup, order, {"ALB": "4.4"}, reason="Synthetic recheck after completion."),
    )
    refused = submit(client, url, drawn)
    assert services.ALREADY_COMPLETE in seen
    assert refused.status_code == 200
    shown = messages_of(refused)
    assert services.ORDER_CHANGED in shown, shown
    order.refresh_from_db()
    assert EntryControls(refused).inputs["expected_revision"] == str(order.revision)


def test_completion_incomplete_is_still_said_when_nothing_changed_in_between(client, tech, order):
    enter(tech, order, FILLED)
    client.force_login(tech)
    url = reverse("results:complete", args=[order.pk])
    refused = submit(client, url, EntryControls(client.get(url)).submission())
    assert refused.status_code == 200
    shown = messages_of(refused)
    assert [m for m in shown if m.startswith("Every line needs a value") and "HW" in m], shown
    assert services.ORDER_CHANGED not in shown


@pytest.mark.django_db(transaction=True)
def test_completion_says_a_closure_from_its_own_reading(client, tech, cs, order, monkeypatch):
    enter(tech, order, FILLED)
    client.force_login(tech)
    url = reverse("results:complete", args=[order.pk])
    drawn = EntryControls(client.get(url)).submission()

    def cancel_the_accession():
        accession = OrderedTest.objects.get(pk=order.pk).accession
        cancel_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Synthetic duplicate accession.",
        )

    seen = refusing_then(monkeypatch, "complete_order", cancel_the_accession)
    refused = submit(client, url, drawn)
    assert [m for m in seen if m.startswith("Every line needs a value")]
    assert services.CANCELLED_ACCESSION not in seen  # the refusal read it open
    shown = messages_of(refused)
    assert services.CANCELLED_ACCESSION in shown, shown  # said from the page's own reading


# --- ERM-02: names on the accession page --------------------------------------------------------


@pytest.fixture
def admin(make_result_user):
    return make_result_user("review3v-admin", "admin")


def accession_names(client, user, accession_id):
    client.force_login(user)
    page = client.get(reverse("accessions:detail", args=[accession_id]))
    assert page.status_code == 200
    return Names(page.content.decode())


def assert_unique(names):
    assert region_clashes(names, {"results-heading"}) == []
    found = clashes(names, results_link)
    assert found == [], "\n".join(repr(entry) for entry in found)


def test_one_order(client, admin, tech, order, value):
    fill(tech, order, value)
    assert_unique(accession_names(client, admin, order.accession_id))


def test_two_tests_on_one_specimen(client, admin, tech, specimen, order, chem):
    place(tech, specimen, chem)
    assert_unique(accession_names(client, admin, order.accession_id))


def test_one_test_on_two_specimens(client, admin, tech, add, order, panel):
    second = add(decision="accepted")
    place(tech, second, panel)
    assert OrderedTest.objects.filter(accession_id=order.accession_id).count() == 2
    names = accession_names(client, admin, order.accession_id)
    assert_unique(names)
    enter_names = [n for kind, n, href in names.controls() if href.endswith("/enter/")]
    assert len(enter_names) == 2 and len(set(enter_names)) == 2


def test_two_orders_of_one_name_on_one_specimen(
    client, admin, tech, sup, specimen, order, panel, clinpath, dog, serum
):
    """Active tests have unique names, and an order keeps the name its revision froze. The ordered
    test is renamed and a new test takes its old name: both orders on the one specimen are named
    "Biochemistry panel", told apart on the page only by their codes."""
    from catalog.lab_tests import update_test
    from catalog.models import Test

    update_test(
        actor=sup,
        test_id=panel.pk,
        expected_revision=Test.objects.get(pk=panel.pk).revision,
        reason="Synthetic rename.",
        name="Biochemistry profile",
    )
    twin = create_test(
        actor=sup,
        code="BIOPANEL2",
        name="Biochemistry panel",
        section=clinpath,
        species=[dog],
        specimen_types=[serum],
    )
    add_component(
        actor=sup, test_id=twin.pk, code="NOTE2", name="Note line", kind=ResultKind.TEXT, order=1
    )
    approve_for_orders(sup, twin)
    place(tech, specimen, twin)
    names = {o.test_name for o in OrderedTest.objects.filter(accession_id=order.accession_id)}
    assert names == {"Biochemistry panel"}
    assert_unique(accession_names(client, admin, order.accession_id))


def test_a_reader_without_entry_sees_unique_names_too(
    client, make_user, tech, specimen, order, chem
):
    place(tech, specimen, chem)
    billing = make_user("review3v-billing", "billing")
    names = accession_names(client, billing, order.accession_id)
    assert_unique(names)
    assert not [h for _, _, h in names.controls() if h.endswith("/enter/")]


def test_the_order_page_is_unchanged(client, admin, tech, specimen, order, chem, value):
    place(tech, specimen, chem)
    fill(tech, order, value)
    client.force_login(admin)
    page = client.get(reverse("accessions:order-detail", args=[order.pk]))
    names = Names(page.content.decode())
    assert region_clashes(names, {"order-results-heading"}) == []
    assert clashes(names, results_link) == []
    results = [(n, h) for _, n, h in names.controls() if results_link(h)]
    assert ("Results and history", reverse("results:order", args=[order.pk])) in results
