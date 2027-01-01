"""A specimen's own page in the person's language (core.language): a received, a derived and a
pooled specimen, their orders, lineage and history, and what the page confirms and refuses after one
of its forms (those of a received specimen are still in English, like an accession's page).
Identifiers, names, specimen types, reasons and every text staff wrote stay as entered."""

import datetime
import re
from uuid import uuid4

import pytest
from django.urls import reverse

from accessions.bulk_models import BulkReceipt, BulkRow
from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen, correct_derived_specimen
from accessions.models import Accession, Specimen
from accessions.order_views import NOT_TESTABLE
from accessions.orders import CANCELLED_ACCESSION
from accessions.pool_rules import RELEASED
from accessions.pools import HAS_RESULTS
from accessions.services import cancel_accession
from accessions.specimen_models import (
    ContainerProblem,
    CoolantState,
    Decision,
    DerivedKind,
    RejectionReason,
)
from accessions.specimen_views import CORRECTED
from accessions.specimen_wording import (
    COOLANT_NAMES,
    DERIVED_CORRECTED,
    DERIVED_RECORDED,
    EVENT_NAMES,
    FIELD_NAMES,
    KIND_NAMES,
    POOL_RECORDED,
    PROBLEM_NAMES,
)
from accessions.specimens import ALREADY_DECIDED, CANCELLED, correct_specimen, decide_specimen
from catalog.models import Panel, SpecimenType, Test

from .language_fixtures import CHOSEN, in_words, left_in_english, main_part, shown, texts
from .order_fixtures import cancel, place
from .pool_fixtures import amend, store
from .specimens.test_verify_recovery import RecordForm

pytest_plugins = [
    "accessions.tests.order_fixtures",
    "accessions.tests.language_fixtures",
    "accessions.tests.pool_fixtures",
]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
DECISION, STATUS, KIND = "specimen decision", "order status", "derived specimen"
# Written the same in these languages.
SAME = {
    "Animal": {"es", "fr", "pt"},
    "No": {"es"},
    "Routine": {"fr"},
    "Tube %(reference)s": {"fr"},
    "STAT": set(CHOSEN),
}
WRITTEN = "Tube {0} half full (2 mL)."  # what staff write is never read as a pattern


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    if code not in SAME.get(text, ()):
        assert (own == text) is (code == "en"), f"{code}: {text!r}"
    return shown(own).strip()


def url_of(specimen):
    return reverse("accessions:specimen-detail", args=[specimen.pk])


def body_in(page, code):
    """The <main> of `page`, which says it is in `code` and holds no part marked English."""
    assert page.status_code == 200
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) if code != "en" else ("lang=" not in tag)
    assert 'lang="en"' not in body
    return body


def panel(body, heading):
    return body[body.index(f'id="{heading}-heading"') :].split("</section>")[0]


def said(page):
    """What the page says of the last action."""
    text = main_part(page)[1].split('class="vr-messages"')[1].split("</div>")[0]
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text)).strip()


def form_values(client, url):
    response = client.get(url)
    assert response.status_code == 200
    return RecordForm(response.content.decode()).values


@pytest.fixture
def derive(cs, serum):
    def make(parent, kind=DerivedKind.ALIQUOT, kind_of=None):
        parent.refresh_from_db()
        kind_of = kind_of or serum
        return add_derived_specimen(
            actor=cs,
            parent_id=parent.pk,
            expected_revision=parent.revision,
            kind=kind,
            made_on=laboratory_today(),
            specimen_type=kind_of,
            type_shown=kind_of.name,
        )

    return make


def test_every_name_is_the_models_own_in_english():
    for names, choices in (
        (COOLANT_NAMES, CoolantState),
        (PROBLEM_NAMES, ContainerProblem),
        (KIND_NAMES, DerivedKind),
    ):
        assert {value: str(name) for value, name in names.items()} == {
            choice.value: choice.label for choice in choices
        }


@pytest.mark.parametrize("code", CHOSEN)
def test_every_name_has_words_in_every_language(code):
    marked = [
        name
        for names in (COOLANT_NAMES, PROBLEM_NAMES, KIND_NAMES, FIELD_NAMES, EVENT_NAMES)
        for name in names.values()
    ]
    assert len(marked) > 35
    from django.utils import translation

    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            assert str(word) != english or code in SAME.get(english, ()), f"{code}: {english!r}"


def test_every_demonstration_specimen_is_in_the_persons_language(make_user, seeded, read_in):
    """Every text of each English page either changes or is a record."""
    reader = make_user("page-words", "admin")
    specimens = list(
        Specimen.objects.select_related("accession", "specimen_type", "created_by", "decided_by")
    )
    assert {bool(row.parent_id) for row in specimens} == {True, False}
    assert {row.decision for row in specimens} >= {"pending", "deviation", "rejected", "accepted"}
    records = {
        *SpecimenType.objects.values_list("name", flat=True),
        *Test.objects.values_list("name", flat=True),
        *Test.objects.values_list("code", flat=True),
        *Panel.objects.values_list("code", flat=True),
        *RejectionReason.objects.values_list("label", flat=True),
        *(row.code for row in specimens),
        *(row.accession.number for row in specimens),
        "Animal",  # the same in Spanish
        "Panel",
        "No",
        "STAT",
    }
    own_of = {}
    for code in ("en", "es"):
        client = read_in(code, reader)
        own_of[code] = {row.pk: body_in(client.get(url_of(row)), code) for row in specimens}
    for row in specimens:
        subject = row.subject
        recorded = {
            subject.label,
            subject.number,
            subject.species_name,
            row.created_by.get_full_name() or row.created_by.username,
            row.deviation,
            row.report_statement,
            row.rejection_note,
        }
        if row.decided_by:
            recorded.add(row.decided_by.get_full_name() or row.decided_by.username)
        english, own = own_of["en"][row.pk], own_of["es"][row.pk]
        for text in re.findall(r"<bdi[^>]*>(.*?)</bdi>", english, re.S):
            recorded.add(shown(text).strip())
        for text in re.findall(r'class="vr-id[^"]*"[^>]*>([^<]+)<', english):
            recorded.add(shown(text).strip())
        kept = left_in_english(english, own, records | recorded)
        assert not kept, f"{row.code}: still in English {sorted(kept)}"


@pytest.mark.parametrize("code", EVERY)
def test_a_received_specimen(add, cs, sup, accession, read_in, code):
    specimen = add(
        coolant_state="warm",
        container_problems=["leaked", "wrong_tube"],
        is_demonstration=True,
    )
    client = read_in(code, sup)
    body = body_in(client.get(url_of(specimen)), code)
    demonstration = own_words(code, "(demonstration)")
    waiting = own_words(code, "Not decided yet", DECISION)
    assert {
        waiting,
        own_words(code, "This specimen takes no tests until it is accepted."),
        own_words(code, "Specimen identifier"),
        own_words(code, "Accession"),
        own_words(code, "Animal"),
        own_words(code, "Specimen type"),
        own_words(code, "Containers"),
        own_words(code, "Collection date"),
        own_words(code, "(the accession's)", "collection date"),
        own_words(code, "Received", "column"),
        own_words(code, "Recorded by"),
        own_words(code, "On arrival"),
        own_words(code, "Coolant on arrival"),
        own_words(code, "Cold packs, warm"),
        own_words(code, "Container problems"),
        own_words(code, "Leaked", "container problem"),
        own_words(code, "Wrong tube", "container problem"),
        own_words(code, "Receipt decision"),
        own_words(code, "Source specimens"),
        own_words(code, "Received with the accession", "specimen"),
        own_words(code, "Derived specimens"),
        own_words(code, "None recorded", "derived specimens"),
        own_words(code, "Print labels"),
        own_words(code, "Correct specimen"),
        own_words(code, "Record decision"),
        own_words(code, "Specimen recorded"),
        "Serum",
        "Rex",
    } <= texts(body)
    assert own_words(code, "Decided", "column") not in texts(panel(body, "decision"))
    # The identifier, in the heading, the facts and what history says: its mark is worded.
    assert f"{specimen.code} {demonstration}" in shown(body.split("<h1")[1].split("</h1>")[0])
    history = shown(panel(body, "history"))
    assert specimen.code in history and demonstration in history and waiting in history

    decide_specimen(
        actor=sup,
        specimen_id=specimen.pk,
        expected_revision=1,
        decision="deviation",
        deviation=WRITTEN,
        client_consulted=True,
        client_asked=False,
        report_statement="Glucose (serum) may read low.",
    )
    correct_specimen(
        actor=sup,
        specimen_id=specimen.pk,
        expected_revision=2,
        reason="Counted {again}.",
        containers=2,
        coolant_state="none",
        container_problems=["broken", "unlabelled"],
        collected_on=accession.collected_on - datetime.timedelta(days=1),
        collected_shown=accession.collected_on,
    )
    body = body_in(client.get(url_of(specimen)), code)
    facts = panel(body, "decision")
    assert {
        own_words(code, "Accepted with a deviation", DECISION),
        own_words(code, "Decided", "column"),
        own_words(code, "Deviation", "specimen"),
        own_words(code, "Client consulted"),
        own_words(code, "Client asked for testing to go ahead"),
        own_words(code, "Statement for the report"),
        own_words(code, "Yes"),
        own_words(code, "No"),
        WRITTEN,
        "Glucose (serum) may read low.",
    } <= texts(facts)
    assert own_words(code, "(the accession's)", "collection date") not in texts(body)
    history = panel(body, "history")
    comma = in_words(code, ", ")
    before = comma.join(in_words(code, n, "container problem") for n in ("Leaked", "Wrong tube"))
    after = comma.join(in_words(code, n, "container problem") for n in ("Broken", "Unlabelled"))
    assert {
        own_words(code, "Decision recorded"),
        own_words(code, "Specimen corrected"),
        own_words(code, "No coolant (ambient)"),
        own_words(code, "Changes the interval basis"),
        own_words(code, "Was", "history"),
        before,
        after,
        WRITTEN,
        "Counted {again}.",
        (accession.collected_on - datetime.timedelta(days=1)).isoformat(),
    } <= texts(history)


@pytest.mark.parametrize("code", EVERY)
def test_a_rejected_specimen(add, leaked, sup, read_in, code):
    RejectionReason.objects.filter(pk=leaked.pk).update(label="Leaked (<b>both</b> tubes)")
    leaked.refresh_from_db()
    specimen = add(decision="rejected", rejection_reason=leaked, rejection_note=WRITTEN)
    RejectionReason.objects.filter(pk=leaked.pk).update(is_active=False)
    SpecimenType.objects.filter(pk=specimen.specimen_type_id).update(is_active=False)
    page = read_in(code, sup).get(url_of(specimen))
    body = body_in(page, code)
    assert "<b>both" not in body
    told = own_words(
        code,
        "This specimen takes no tests. The report lists it with the reason: <bdi>%(reason)s</bdi>.",
    )
    first, last = told.split("%(reason)s")
    notice = shown(body.split('class="alert')[1].split("</div>")[0])
    assert first.strip() in notice and last.strip() in notice and leaked.label in notice
    assert {
        own_words(code, "Rejected", DECISION),
        own_words(code, "Reason for rejecting"),
        own_words(code, "Note on the rejection"),
        own_words(code, "None", "container problem"),
        WRITTEN,
    } <= texts(body)
    for of in ("specimen type", "rejection reason"):
        assert own_words(code, "(retired)", of) in texts(body)
    assert "derived-add" not in body and own_words(code, "Print labels") not in texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_a_derived_specimen(add, derive, cs, edta, read_in, code):
    root = add(
        decision="deviation",
        deviation=WRITTEN,
        report_statement="May read low.",
        is_demonstration=True,
    )
    block = derive(root, DerivedKind.BLOCK)
    slide = derive(block, DerivedKind.SLIDE)
    correct_derived_specimen(
        actor=cs,
        specimen_id=slide.pk,
        expected_revision=slide.revision,
        parent_revision=block.revision,
        specimen_type=edta,
        type_shown=edta.name,
        made_on=slide.made_on,
        kind=DerivedKind.EXTRACT,
        reason="Checked the record.",
    )
    client = read_in(code, cs)
    body = body_in(client.get(url_of(slide)), code)
    extract, slide_name, block_name = (
        own_words(code, text, KIND) for text in ("Nucleic acid extract", "Slide", "Tissue block")
    )
    demonstration = own_words(code, "(demonstration)")
    assert {
        own_words(code, "Kind", KIND),
        extract,
        own_words(code, "Date made"),
        own_words(code, "Receipt decision of source"),
        own_words(code, "Accepted with a deviation", DECISION),
        own_words(code, "Lineage"),
        own_words(code, "Correct derived specimen"),
        own_words(code, "Add derived specimen"),
        own_words(code, "Derived specimen recorded"),
        own_words(code, "Derived specimen corrected"),
        slide_name,
        "Serum",
        edta.name,
    } <= texts(body)
    assert 'id="arrival-heading"' not in body and 'id="decision-heading"' not in body
    source = shown(body).split(own_words(code, "Receipt decision of source"))[1][:160]
    assert f"{root.code} {demonstration}" in source
    lineage = shown(panel(body, "lineage"))
    assert f"{root.code} {demonstration} · Serum" in lineage
    assert f"{block.code} {demonstration} · Serum · {block_name}" in lineage
    detail = own_words(code, "{kind} of {specimen}, made {day}. Specimen type: {type}.")
    history = shown(panel(body, "history"))
    for part in re.split(r"\{\w+\}", detail):
        assert part.strip() in history
    assert slide_name in history and slide.made_on.isoformat() in history

    child = shown(panel(body_in(client.get(url_of(block)), code), "lineage"))
    assert f"{slide.code} {demonstration} · {extract} · {edta.name}" in child


@pytest.mark.parametrize("code", EVERY)
def test_a_pool(sources, cs, read_in, code):
    a, b, c = sources
    pool = store(cs, [a, b], reference="EX (7) 1")
    amend(cs, pool, [b, c, a], reason="The list {named} three.")
    body = body_in(read_in(code, cs).get(url_of(pool)), code)
    members = panel(body, "pool")
    assert {
        own_words(code, "Pool membership"),
        own_words(code, "Correct pool membership"),
        own_words(code, "Membership %(number)s (current)").replace("%(number)s", "2"),
        own_words(code, "Membership %(number)s").replace("%(number)s", "1"),
        "The list {named} three.",
    } <= texts(members)
    assert re.findall(r"specimens/(\d+)/", members) == [
        str(row.pk) for row in (pool, b, c, a, a, b)
    ]
    assert own_words(code, "External pool identifier") in texts(body)
    assert "EX (7) 1" in texts(body)
    assert own_words(code, "Add derived specimen") not in texts(body)
    history = texts(panel(body, "history"))
    assert {
        own_words(code, "Pool membership recorded"),
        own_words(code, "Pool membership corrected"),
    } <= history
    counted = {
        "en": "Membership 2 · 3 member specimens.",
        "es": "Composición 2 · 3 muestras.",
        "ar": "قائمة المكونات 2 · عدد العينات: 3.",
        "zh-hans": "组成 2 · 3 个样本。",
    }
    if code in counted:
        assert counted[code] in history


@pytest.mark.parametrize("code", EVERY)
def test_a_members_reference_at_receipt_is_worded(sources, cs, accession, read_in, code):
    a, b, c = sources
    receipt = BulkReceipt.objects.create(
        accession=a.accession, nonce=uuid4(), source_sha256="0" * 64, row_count=2
    )
    for row, tube in ((a, True), (b, False)):
        BulkRow.objects.create(
            receipt=receipt,
            subject=row.subject,
            specimen=row,
            is_tube=tube,
            reference=f"R {row.sequence} (x)",
            reference_key=f"R{row.sequence}X",
        )
    pool = store(cs, [a, b, c])
    members = shown(panel(body_in(read_in(code, cs).get(url_of(pool)), code), "pool"))
    tube = own_words(code, "Tube %(reference)s", "receipt").replace("%(reference)s", "R 1 (x)")
    assert f"{a.subject.number} · {tube}" in members
    assert f"{b.subject.number} · R 2 (x)" in members


@pytest.mark.parametrize("code", EVERY)
def test_the_orders_of_a_specimen(specimen, chem, titre, cs, read_in, code):
    client = read_in(code, cs)
    empty = texts(panel(body_in(client.get(url_of(specimen)), code), "orders"))
    note = own_words(
        code,
        "Tests can be ordered on an accepted specimen and on specimens made from it. For a later "
        "request, select Add-on after receipt when ordering. Cancel an order with a reason before "
        "entering results.",
    )
    assert "Add-on after receipt" in note  # the English form's own name for it
    assert {
        note,
        own_words(code, "Orders"),
        own_words(code, "Order tests"),
        own_words(code, "Order a panel"),
        own_words(code, "No tests ordered yet"),
        own_words(
            code,
            "Order the tests the submitter asked for, or the laboratory needs, on this specimen.",
        ),
    } <= empty
    place(cs, specimen, chem, priority="stat", requested_by="laboratory")
    (dropped,) = place(cs, specimen, titre, requested_by="submitter")
    cancel(cs, dropped)
    rows = texts(panel(body_in(client.get(url_of(specimen)), code), "orders"))
    assert {
        own_words(code, "Test"),
        own_words(code, "Priority"),
        own_words(code, "Asked for by", "order"),
        own_words(code, "Ordered", "column"),
        shown(in_words(code, "Status")),
        own_words(code, "STAT"),
        own_words(code, "Routine", "priority"),
        own_words(code, "The laboratory", "asked for by"),
        own_words(code, "The submitter", "asked for by"),
        own_words(code, "Ordered", STATUS),
        own_words(code, "Cancelled", STATUS),
        chem.name,
        chem.code,
    } <= rows


def test_an_accessions_panels_stay_in_english(specimen, chem, cs, accession, read_in):
    place(cs, specimen, chem, priority="stat")
    url = reverse("accessions:detail", args=[accession.pk])
    for heading in ("orders", "specimens"):
        english, own = (
            panel(main_part(read_in(code, cs).get(url))[1], heading) for code in ("en", "ar")
        )
        assert english == own, heading
    assert "Order tests on" in panel(main_part(read_in("ar", cs).get(url))[1], "orders")


@pytest.mark.parametrize("code", EVERY)
def test_the_page_confirms_what_its_forms_saved(add, cs, edta, read_in, code):
    client = read_in(code, cs)
    specimen = add(is_demonstration=True)
    name = f"{specimen.code} {own_words(code, '(demonstration)')}"

    def save(route, pk, **changed):
        url = reverse(f"accessions:{route}", args=[pk])
        page = client.post(url, form_values(client, url) | changed, follow=True)
        assert page.redirect_chain, page.context["form"].errors
        body_in(page, code)
        return said(page)

    pattern = in_words(code, "{specimen}: {decision}.", DECISION)
    accepted = own_words(code, "Accepted", DECISION)
    told = save("specimen-decide", specimen.pk, decision="accepted")
    assert told.endswith(shown(pattern.format(specimen=name, decision=accepted)))
    told = save("specimen-correct", specimen.pk, containers="3", reason="Counted again.")
    assert told.endswith(own_words(code, CORRECTED))
    told = save(
        "derived-add", specimen.pk, kind="block", specimen_type=str(edta.pk), made_on=today()
    )
    child = Specimen.objects.get(parent=specimen)
    child_name = f"{child.code} {own_words(code, '(demonstration)')}"
    assert told.endswith(own_words(code, DERIVED_RECORDED).replace("{specimen}", child_name))
    told = save("derived-correct", child.pk, kind="slide", reason="Read again.")
    assert told.endswith(own_words(code, DERIVED_CORRECTED).replace("{specimen}", child_name))


def today():
    return laboratory_today().isoformat()


@pytest.mark.parametrize("code", EVERY)
def test_the_page_confirms_a_pool(sources, cs, serum, read_in, code):
    a, b, c = sources
    client = read_in(code, cs)
    url = reverse("accessions:pool-add", args=[a.accession_id])
    data = {
        "reference": "EXT-9",
        "members": [a.pk, b.pk],
        "shown": client.get(url).context["form"].initial["shown"],
        "specimen_type": serum.pk,
        "containers": "1",
        "decision": "accepted",
        "coolant_state": "none",
        "collected_on": a.accession.collected_on.isoformat(),
    }
    page = client.post(url, data, follow=True)
    pool = Specimen.objects.get(subject__kind="pool")
    assert page.redirect_chain[-1][0] == url_of(pool)
    wanted = own_words(code, POOL_RECORDED).replace("{specimen}", pool.code)
    assert said(page).endswith(wanted)


@pytest.mark.parametrize("code", EVERY)
def test_the_page_says_why_a_form_does_not_open(
    add, leaked, sources, cs, read_in, monkeypatch, code
):
    client = read_in(code, cs)
    decided, waiting = add(decision="accepted"), add()
    refused = add(decision="rejected", rejection_reason=leaked, rejection_note="Empty.")
    pool = store(cs, sources[:2])

    def told(route, specimen, text):
        page = client.get(reverse(f"accessions:{route}", args=[specimen.pk]), follow=True)
        assert page.redirect_chain[-1][0] == url_of(specimen), route
        body_in(page, code)
        assert said(page).endswith(own_words(code, text)), route

    told("specimen-decide", decided, ALREADY_DECIDED)
    told("derived-add", waiting, "Select a parent accepted for testing.")
    told("order-add", refused, NOT_TESTABLE)
    told("order-panel", waiting, NOT_TESTABLE)
    with monkeypatch.context() as patched:
        patched.setattr("accessions.pool_views.membership_open", lambda _specimen: False)
        told("pool-correct", pool, HAS_RESULTS)
        patched.setattr(Accession, "is_reported", property(lambda _self: True))
        told("pool-correct", pool, RELEASED)
        told("specimen-correct", pool, RELEASED)
    for accession in Accession.objects.all():
        cancel_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Sent twice.",
        )
    for route, specimen, text in (
        ("specimen-decide", waiting, CANCELLED),
        ("specimen-correct", decided, CANCELLED),
        ("derived-add", decided, CANCELLED),
        ("pool-correct", pool, CANCELLED),
        ("order-add", decided, CANCELLED_ACCESSION),
        ("order-panel", decided, CANCELLED_ACCESSION),
    ):
        told(route, specimen, text)
        page = client.post(reverse(f"accessions:{route}", args=[specimen.pk]), {}, follow=True)
        if route.startswith("order"):
            assert said(page).endswith(own_words(code, text))
    body = body_in(client.get(url_of(decided)), code)
    assert {
        own_words(code, "Cancelled", "accession status"),
        own_words(code, CANCELLED),
        own_words(code, "No tests ordered yet"),
    } <= texts(body)
    for text in ("Correct specimen", "Print labels", "Order tests", "Add derived specimen"):
        assert own_words(code, text) not in texts(body)


def test_a_refusal_on_the_accessions_page_stays_in_english(sources, cs, read_in):
    accession = sources[0].accession
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="Twice."
    )
    client = read_in("ar", cs)
    for route in ("specimen-add", "specimen-receipt", "pool-add"):
        page = client.get(reverse(f"accessions:{route}", args=[accession.pk]), follow=True)
        assert said(page).endswith(CANCELLED), route


def test_literal_words_agree_with_what_they_name(add, derive, cs, read_in):
    """Written out, as a test that reads the catalogue cannot see a wrong gender or term: in Spanish
    a derived specimen is never "derivada", the word for an order sent to another laboratory."""
    root = add(decision="accepted")
    child = derive(root)
    seen = {
        code: (
            shown(body_in(read_in(code, cs).get(url_of(root)), code)),
            shown(body_in(read_in(code, cs).get(url_of(child)), code)),
        )
        for code in ("es", "fr", "ar")
    }
    received, derived = seen["es"]
    assert "Aceptada" in received and "Recibida con el ingreso" in received
    assert f"Aceptada : muestra {root.code}" in derived.replace("Aceptada:", "Aceptada :")
    assert f"Alícuota de la muestra {root.code} , con fecha {today()} ." in derived
    assert "Muestra preparada registrada" in derived and "derivada" not in derived.lower()
    received, derived = seen["fr"]
    assert "Accepté" in received and "Reçu avec l’enregistrement" in received
    assert "Échantillon dérivé enregistré" in derived
    received, derived = seen["ar"]
    assert "مقبولة" in received and "استُلمت مع سجل الاستقبال" in received
    assert "قسامة" in derived


def test_right_to_left_sets_each_record_apart(add, leaked, rex, cs, read_in):
    specimen = add(decision="rejected", rejection_reason=leaked, rejection_note="Empty (2).")
    body = body_in(read_in("ar", cs).get(url_of(specimen)), "ar")
    assert f'<span class="vr-id-text">{specimen.code}</span>' in body.split("</h1>")[0]
    assert '<bdi class="vr-muted">Dog</bdi>' in body
    for record in ("Serum", "Container leaked in transit", "Empty (2)."):
        assert f"<bdi>{record}</bdi>" in body, record


@pytest.mark.parametrize("code", ["en", "es"])
def test_the_title_names_the_specimen(add, cs, read_in, code):
    specimen = add(is_demonstration=True)
    page = read_in(code, cs).get(url_of(specimen)).content.decode()
    mark, section = own_words(code, "(demonstration)"), own_words(code, "Accessions")
    assert f"<title>{specimen.code} {mark} · {section} · OpenBGA Veterinary LIMS</title>" in page


@pytest.mark.parametrize("decision", list(Decision))
def test_the_reading_takes_as_many_queries_in_every_language(
    add, leaked, cs, read_in, decision, django_assert_max_num_queries
):
    values = {
        "deviation": {"deviation": "Half full.", "report_statement": "May read low."},
        "rejected": {"rejection_reason": leaked, "rejection_note": "Empty."},
    }.get(decision, {})
    specimen = add(decision=decision.value, **values)
    counts = {}
    for code in ("en", "ar"):
        client = read_in(code, cs)
        client.get(url_of(specimen))  # what a process or a session looks up once
        with django_assert_max_num_queries(60) as asked:
            client.get(url_of(specimen))
        counts[code] = len(asked.captured_queries)
    assert counts["ar"] == counts["en"]
