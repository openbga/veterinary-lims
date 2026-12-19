"""One animal's released history and a releaser's explicit choice to include it."""

import hashlib
import json
from datetime import timedelta
from functools import partial
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from accessions.tests.order_fixtures import place
from accessions.tests.test_order_concurrency import race
from catalog.lab_tests import update_component
from catalog.services import update_unit
from core.models import AccessKind, AccessRecord, AuditEvent
from jobs.models import Notice, NoticeStatus, NotSentReason
from referrals.services import save_laboratory
from referrals.tests.conftest import NAME, assign, receive_file, ship
from reports import earlier, notices, pdf, recipients, services
from reports.content import content_sha256, read_accession
from reports.forms import parse_claim
from reports.models import Amendment
from reports.tests.conftest import FULL_PANEL, finish, pdf_text, release
from reports.tests.delivery_examples import grant, publish, revoke
from reports.tests.test_amendments import amend, line
from reports.tests.test_lineage_and_panels import derive
from reports.tests.test_notices import contact
from reports.tests.test_portal import portal_account
from results.tests.conftest import complete, enter, review


@pytest.fixture
def submit(receive, rex, add, tech, panel, today, releaser, value):
    """Another accession of the same dog, with a reviewed order unless requested otherwise."""

    def submit(
        days=1, *, animal=rex, test=panel, values=None, done=True, specimen_options=None, **kwargs
    ):
        submission = receive(animals=[animal], collected_on=today - timedelta(days=days), **kwargs)
        specimen = add(
            accession_id=submission.pk,
            subject=submission.subjects.get().pk,
            decision="accepted",
            **(specimen_options or {}),
        )
        order = place(tech, specimen, test)[0]
        if done:
            finish(order, tech, releaser, values or dict(FULL_PANEL, HW=value("NEG").pk))
        return submission, order

    return submit


def compare(accession):
    reading = read_accession(accession.pk)
    used = earlier.attach(reading)
    lines = {
        line["code"]: line.get("earlier", [])
        for specimen in reading.content["specimens"]
        for test in specimen["tests"]
        for line in test.get("lines", ())
    }
    return used, lines


def claim(accession):
    reading = read_accession(accession.pk)
    sources = earlier.attach(reading)
    assert sources
    return services.ReleaseClaim(
        content_sha256(reading.content),
        accession.report_versions.count(),
        recipients.preview(accession.pk).digest,
        tuple(sorted(sources)),
    )


def printed(version):
    return " ".join(" ".join(pdf_text(version.pdf)).split())


def test_report_uses_only_current_released_values(submit, accession, reviewed_order, releaser):
    source, order = submit()
    assert not compare(accession)[0]
    version = release(releaser, source).version
    sources, lines = compare(accession)
    assert sources == {source.pk: version.pk}
    assert {code: values[0]["value"] for code, values in lines.items()} == dict(
        FULL_PANEL, HW="Negative"
    )
    assert lines["GLU"][0]["unit"] == "mmol/L"
    assert lines["GLU"][0]["review_id"] == order.reviews.get().pk
    assert lines["GLU"][0]["content_sha256"] == version.content_sha256


def test_exact_animal_submitter_site_and_earlier_collection(
    submit, accession, reviewed_order, releaser, rex, rex2, site, clinic, other
):
    rex2.name = rex.name
    rex2.save()
    for details in [
        {"animal": rex2},
        {"submitter_site": site},
        {"submitter": other, "owner": clinic},
        {"days": 0},
    ]:
        source, _ = submit(**details)
        release(releaser, source)
    assert not compare(accession)[0]
    source, _ = submit()
    version = release(releaser, source).version
    assert compare(accession)[0] == {source.pk: version.pk}
    named, _ = submit(days=0, submitter_site=site)
    assert len(compare(named)[0]) == 1 and source.pk not in compare(named)[0]


def test_identical_component_codes_do_not_cross_tests(
    submit, accession, reviewed_order, make_test, clinpath, serum, releaser
):
    alternative = make_test("OTHER", "Another panel", clinpath, [], [serum], [("NOTE", 1)])
    source, _ = submit(test=alternative, values={"NOTE": FULL_PANEL["NOTE"]})
    release(releaser, source)
    assert not compare(accession)[0]


def test_ordered_revision_and_saved_unit_must_match(
    submit, accession, reviewed_order, panel, sup, grams, mmol, releaser
):
    source, _ = submit()
    release(releaser, source)
    update_component(
        actor=sup,
        component_id=panel.components.get(code="ALB").pk,
        expected_revision=1,
        reason="Correct the unit.",
        unit=mmol.pk,
    )
    # Retire the old wording before assigning the same symbol to a different unit.
    update_unit(
        actor=sup,
        unit_id=grams.pk,
        expected_revision=1,
        reason="Correct the symbol.",
        symbol="g / L",
    )
    update_unit(
        actor=sup,
        unit_id=mmol.pk,
        expected_revision=1,
        reason="Correct the symbol.",
        symbol=grams.symbol,
    )
    assert compare(accession)[1]["ALB"][0]["unit"] == grams.symbol
    current, _ = submit(days=0)
    lines = compare(current)[1]
    assert not lines["ALB"]  # different unit, same printed symbol
    assert not lines["GLU"]  # same unit, different printed symbol
    assert lines["RATIO"] and lines["HW"]


def test_not_done_is_a_structured_fact_for_source_and_target(submit, value, releaser):
    source, _ = submit(
        values=dict(
            FULL_PANEL, HW=value("NEG").pk, ALB=("not done", "Unavailable"), NOTE="Not done: Clear."
        )
    )
    release(releaser, source)
    target, _ = submit(
        days=0, values=dict(FULL_PANEL, HW=value("NEG").pk, GLU=("not done", "Unavailable"))
    )
    lines = compare(target)[1]
    assert not lines["ALB"] and not lines["GLU"]
    assert lines["NOTE"][0]["value"] == "Not done: Clear."


def test_only_the_offered_or_reviewed_units_are_compared(
    client, submit, order, tech, sup, grams, value, releaser
):
    previous, _ = submit()
    release(releaser, previous)
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk, GLU=("not done", "Unavailable")))
    complete(tech, order)
    update_unit(
        actor=sup,
        unit_id=grams.pk,
        expected_revision=1,
        reason="Correct the symbol.",
        symbol="g / L",
    )
    client.force_login(tech)
    entry = client.get(reverse("results:enter", args=[order.pk]))
    assert {row["line"] for row in entry.context["comparisons"]} == {"HW", "RATIO", "NOTE"}
    client.force_login(releaser)
    page = client.get(reverse("results:review", args=[order.pk]))
    assert {row["line"] for row in page.context["comparisons"]} == {"ALB", "HW", "RATIO", "NOTE"}


def test_an_order_on_a_run_is_compared_and_a_referred_one_is_not(
    client, submit, order, tech, sup, cs, value, releaser, panel
):
    """A run is this laboratory's own work: only a referral says the work was done elsewhere."""
    from accessions.days import laboratory_today
    from results import sources
    from runs.services import create_run

    previous, _ = submit()
    release(releaser, previous)
    create_run(
        actor=tech,
        test_id=panel.pk,
        set_up_on=laboratory_today(),
        instrument="Example analyser 1",
        operator_id=tech.pk,
        layout="list",
        gather=False,
        order_ids=[order.pk],
    )
    on_a_run = sources.source_of(order)
    assert on_a_run.record["run"] is not None and not on_a_run.performed_elsewhere
    client.force_login(tech)
    entry = client.get(reverse("results:enter", args=[order.pk]))
    assert entry.context["comparison_animal"] == order.specimen.subject.animal
    assert {row["line"] for row in entry.context["comparisons"]} == {
        "ALB",
        "GLU",
        "HW",
        "RATIO",
        "NOTE",
    }
    _, referred = submit(days=0, done=False)
    lab = save_laboratory(actor=sup, code="example", name=NAME, deadline_days=None)
    assign(cs, referred, lab)
    ship(cs, referred)
    receive_file(cs, referred)
    assert sources.source_of(referred).performed_elsewhere
    outside = client.get(reverse("results:enter", args=[referred.pk]))
    assert outside.status_code == 200 and "comparison_animal" not in outside.context


def test_derived_dates_come_from_received_specimens(
    submit, today, accession, reviewed_order, releaser, tech, cs, panel, value
):
    source, order = submit(
        days=0, done=False, specimen_options={"collected_on": today - timedelta(days=3)}
    )
    aliquot = derive(cs, derive(cs, order.specimen))
    finish(place(tech, aliquot, panel)[0], tech, releaser, dict(FULL_PANEL, HW=value("NEG").pk))
    release(releaser, source)
    found = compare(accession)[1]["ALB"]
    assert len(found) == 1 and found[0]["specimen"] == aliquot.code
    assert found[0]["collected_on"] == (today - timedelta(days=3)).isoformat()
    target, _ = submit(days=1, specimen_options={"collected_on": today - timedelta(days=4)})
    assert not compare(target)[0]


def test_only_the_latest_three_per_line_and_no_pdf_or_copy_per_row(
    submit, accession, reviewed_order, releaser, django_assert_max_num_queries
):
    versions = {}
    for age in (4, 2, 1, 3):
        current, _ = submit(age)
        versions[age] = release(releaser, current).version
    reading = read_accession(accession.pk)
    with django_assert_max_num_queries(2) as queries:
        used = earlier.attach(reading)
    assert versions[4].pk not in used.values()
    assert all('."pdf"' not in q["sql"] for q in queries.captured_queries)
    for item in reading.content["specimens"][0]["tests"][0]["lines"]:
        assert [v["version_id"] for v in item["earlier"]] == [versions[age].pk for age in (1, 2, 3)]


def test_external_review_is_not_a_source_or_target(
    submit, accession, reviewed_order, releaser, tech, sup, cs, value, rex
):
    local, _ = submit(days=3)
    local_version = release(releaser, local).version
    source, order = submit(done=False)
    lab = save_laboratory(actor=sup, code="example", name=NAME, deadline_days=None)
    assign(cs, order, lab)
    ship(cs, order)
    receive_file(cs, order)
    finish(order, tech, releaser, dict(FULL_PANEL, HW=value("NEG").pk))
    assert not compare(source)[0]
    release(releaser, source)
    assert compare(accession)[0] == {local.pk: local_version.pk}
    assert not earlier.eligible().filter(animal_id=rex.pk, accession_id=source.pk).exists()


def test_preliminary_final_then_amendment_replace_the_source_even_after_review(
    submit, accession, reviewed_order, releaser, tech, sup, titre
):
    source, order = submit()
    extra = place(tech, order.specimen, titre)[0]
    first = release(releaser, source).version
    assert compare(accession)[1]["ALB"][0]["kind"] == "Preliminary"
    old = claim(accession)
    finish(extra, tech, releaser)
    final = release(releaser, source).version
    assert compare(accession)[0] == {source.pk: final.pk}
    with pytest.raises(ValidationError, match="earlier results changed"):
        release(releaser, accession, shown=old)
    amend(sup, source, line(order))
    assert not compare(accession)[0]
    enter(tech, order, {"ALB": "32.0"}, reason="Transposition")
    complete(tech, order)
    new = review(releaser, order).review
    assert not compare(accession)[0]
    amended = release(releaser, source).version
    used, lines = compare(accession)
    assert used == {source.pk: amended.pk}
    assert [item["value"] for item in lines["ALB"]] == ["32.0"]
    assert lines["ALB"][0]["review_id"] == new.pk
    assert first.pk != final.pk != amended.pk
    assert "31.5" in printed(first)


def test_print_is_opt_in_frozen_non_recursive_and_audited(
    submit, accession, reviewed_order, releaser, sup
):
    original, _ = submit(3)
    old = release(releaser, original).version
    old_bytes = bytes(old.pdf)
    source, _ = submit(2)
    intermediate = release(releaser, source, shown=claim(source)).version
    target = release(releaser, accession, shown=claim(accession)).version
    assert "Earlier results" not in printed(old)
    assert intermediate.code in printed(target) and old.code in printed(target)
    frozen = json.loads(target.content)
    values = frozen["specimens"][0]["tests"][0]["lines"][0]["earlier"]
    assert [v["version_id"] for v in values] == [intermediate.pk, old.pk]
    assert all("earlier" not in value for value in values)
    event = AuditEvent.objects.get(action="reportversion.released", object_id=str(target.pk))
    assert event.actor == releaser and event.after["earlier_versions"] == [old.pk, intermediate.pk]
    assert "31.5" not in json.dumps(event.after)
    amend(sup, source, details={"client_reference": "Updated reference"})
    release(releaser, source)
    target.refresh_from_db()
    old.refresh_from_db()
    assert bytes(old.pdf) == old_bytes
    assert hashlib.sha256(bytes(target.pdf)).hexdigest() == target.pdf_sha256
    assert pdf.render(frozen, json.loads(target.release)) == bytes(target.pdf)
    assert pdf.render(json.loads(old.content), json.loads(old.release)) == old_bytes
    amend(sup, accession, details={"client_reference": "Updated reference"})
    replacement = release(releaser, accession).version
    assert '"earlier"' not in replacement.content and "Earlier results" not in printed(replacement)


def test_choice_cannot_create_a_release_by_itself_or_replace_normal_checks(
    submit, accession, reviewed_order, releaser, tech
):
    source, _ = submit()
    release(releaser, source)
    ordinary = release(releaser, accession).version
    assert '"earlier"' not in ordinary.content
    shown = claim(accession)
    with pytest.raises(ValidationError, match="Nothing new to report"):
        release(releaser, accession, shown=shown)
    with pytest.raises(PermissionDenied):
        release(tech, accession, shown=shown)
    assert accession.report_versions.count() == 1


@pytest.mark.parametrize("marker", ["value", "specimen"])
def test_demo_comparison_is_marked_and_suppresses_email_for_its_version(
    marker,
    submit,
    accession,
    reviewed_order,
    second,
    tech,
    releaser,
    value,
    clinic,
    settings,
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.PUBLIC_URL = "https://laboratory.example.invalid/"
    assert notices.mail_enabled()
    contact(clinic, "example-reader@example.invalid")
    previous, order = submit(
        done=False, specimen_options={"is_demonstration": marker == "specimen"}
    )
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk), demo=marker == "value")
    complete(tech, order)
    review(releaser, order)
    with django_capture_on_commit_callbacks(execute=True):
        original = release(releaser, previous).version
        current = release(releaser, accession, shown=claim(accession)).version
    assert not accession.specimens.filter(is_demonstration=True).exists()
    line = json.loads(current.content)["specimens"][0]["tests"][0]["lines"][0]
    assert not line["demo"] and line["earlier"][0]["demo"] is True
    assert "demonstration value" in printed(current)
    original.refresh_from_db()
    original_line = json.loads(original.content)["specimens"][0]["tests"][0]["lines"][0]
    assert original_line["demo"] is (marker == "value")
    for version in (original, current):
        notice = Notice.objects.get(object_id=version.pk, topic=notices.TOPIC)
        assert (
            notice.status == NoticeStatus.NOT_SENT
            and notice.not_sent_reason == NotSentReason.MAIL_OFF
            and notice.attempts == 0
        )
    assert not mailoutbox

    finish(second, tech, releaser)
    with django_capture_on_commit_callbacks(execute=True):
        final = release(releaser, accession).version
    assert '"earlier"' not in final.content
    assert [message.to for message in mailoutbox] == [["example-reader@example.invalid"]]


@pytest.mark.parametrize("method", ["portal", "mail", "fax"])
def test_additional_recipients_block_printing_even_with_a_current_recipient_digest(
    method, client, submit, accession, reviewed_order, releaser, cs, other
):
    source, _ = submit()
    version = release(releaser, source).version
    old = claim(accession)
    options = {} if method == "portal" else {"destination": "555-0195"}
    grant(cs, accession, other, method, **options)
    for shown in (old, claim(accession)):
        with pytest.raises(ValidationError, match="additional recipients"):
            release(releaser, accession, shown=shown)
    client.force_login(releaser)
    url = reverse("reports:release", args=[accession.pk])
    response = client.post(url, {"preview_earlier": "include"})
    assert earlier.RECIPIENTS.encode() in response.content
    assert version.code.encode() not in response.content
    assert not accession.report_versions.exists()
    ordinary = publish(releaser, accession)
    assert ordinary.deliveries.count() == 1
    assert '"earlier"' not in ordinary.content


def test_additional_portal_access_is_per_version_including_after_revocation(
    client, make_user, submit, accession, reviewed_order, releaser, cs, other, clinic, sup
):
    source, _ = submit()
    old = release(releaser, source).version
    printed_copy = release(releaser, accession, shown=claim(accession)).version
    recipient = grant(cs, accession, other)
    amend(sup, accession, details={"client_reference": "Updated reference"})
    shared = publish(releaser, accession)
    assert old.code not in printed(shared)
    reader = portal_account(make_user, "recipient", other, whole=True)
    client.force_login(reader)
    for hidden in (old, printed_copy):
        assert client.get(reverse("portal_reports:pdf", args=[hidden.pk])).status_code == 404
    shared_url = reverse("portal_reports:pdf", args=[shared.pk])
    assert client.get(shared_url).status_code == 200
    revoke(cs, accession, recipient)
    assert client.get(shared_url).status_code == 404
    client.force_login(portal_account(make_user, "submitter", clinic, whole=True))
    assert client.get(reverse("portal_reports:pdf", args=[printed_copy.pk])).status_code == 200


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("amend_first", [True, False])
def test_source_amendment_serializes_with_opt_in_release(
    amend_first, submit, accession, reviewed_order, releaser, sup
):
    source, order = submit()
    version = release(releaser, source).version
    correcting = partial(amend, sup, source, line(order))
    issuing = partial(release, releaser, accession, shown=claim(accession))
    if amend_first:
        instruction, refused = race(correcting, issuing)
        assert isinstance(refused, ValidationError) and earlier.CHANGED in refused.messages
        assert not accession.report_versions.exists()
    else:
        issued, instruction = race(issuing, correcting)
        assert version.code in printed(issued.version)
    assert isinstance(instruction, Amendment)


def test_animal_table_follows_each_frozen_report_even_after_separate_saves(
    client, cs, submit, rex, releaser, panel, tech, value, titre
):
    ordinary, _ = submit()
    mixed, first = submit(days=2, done=False)
    other = place(tech, first.specimen, titre)[0]
    later = place(tech, derive(cs, first.specimen), panel)[0]
    values = dict(FULL_PANEL, HW=value("NEG").pk)
    # Start the first test, finish both other orders, then finish the first.
    enter(tech, first, {"ALB": values["ALB"]})
    finish(later, tech, releaser, values)
    finish(other, tech, releaser)
    finish(first, tech, releaser, {code: v for code, v in values.items() if code != "ALB"})
    copies = {
        source.pk: json.loads(release(releaser, source).version.content)
        for source in (ordinary, mixed)
    }

    client.force_login(cs)
    url = reverse("animal:detail", args=[rex.pk])
    for params in ({}, {"component": line(first).component_id}):
        page = client.get(url, params)
        shown = {
            item.pk: [
                (row["specimen"], row["test"], row["line"], row["value"])
                for row in item.earlier_values
            ]
            for item in page.context["animal_accessions"]
            if item.earlier_values
        }
        assert shown == {
            pk: [
                (specimen["code"], test["code"], result["code"], result["value"])
                for specimen in content["specimens"]
                for test in specimen["tests"]
                for result in test["lines"]
                if not params or result["code"] == "ALB"
            ]
            for pk, content in copies.items()
        }


def test_animal_filters_across_pages_without_per_row_queries(
    client, cs, submit, receive, rex, rex2, releaser, django_assert_max_num_queries
):
    source, order = submit()
    released = release(releaser, source).version
    other, _ = submit(animal=rex2)
    release(releaser, other)
    for _ in range(26):
        receive(animals=[rex])
    client.force_login(cs)
    url = reverse("animal:detail", args=[rex.pk])
    with django_assert_max_num_queries(40):
        first = client.get(url).context["animal_accessions"]
    assert first.paginator.count == 28 and len(first) == 25
    assert not any(accession.earlier_values for accession in first)
    assert not AccessRecord.objects.filter(object_type="reports.reportversion").exists()
    last = client.get(url, {"accessions_page": 2})
    assert released.code.encode() in last.content and other.number.encode() not in last.content
    filtered = client.get(url, {"component": line(order).component_id, "list": "page=2"})
    assert [row.pk for row in filtered.context["animal_accessions"]] == [source.pk]
    assert b"31.5" in filtered.content and b"5.20" not in filtered.content
    assert b'name="list" value="page=2"' in filtered.content
    assert "list=page%3D2" in filtered.context["history_clear_url"]
    for params in ({"component": "999"}, {"component": "invalid"}, {"per_page": "-2"}):
        invalid = client.get(url, params)
        assert not invalid.context["animal_accessions"]
        assert b"These filters cannot be applied" in invalid.content
    assert set(
        AccessRecord.objects.filter(kind=AccessKind.HISTORY, account=cs).values_list(
            "object_type", "object_id"
        )
    ) == {("animals.animal", str(rex.pk)), ("reports.reportversion", str(released.pk))}


def test_entry_review_and_preview_are_scoped_staff_reads(
    client, submit, accession, order, rex, clinic, make_user, cs, tech, releaser, value
):
    source, _ = submit()
    version = release(releaser, source).version
    links = {
        "animal": reverse("animal:detail", args=[rex.pk]),
        "entry": reverse("results:enter", args=[order.pk]),
        "review": reverse("results:review", args=[order.pk]),
        "release": reverse("reports:release", args=[accession.pk]),
    }
    portal = portal_account(make_user, "portal", clinic, whole=True)
    for actor in (portal, make_user("without-role")):
        client.force_login(actor)
        for url in links.values():
            assert client.get(url).status_code == 403
        assert client.post(links["release"], {"preview_earlier": "include"}).status_code == 403
    client.force_login(cs)
    assert client.get(links["entry"]).status_code == 403
    assert not AccessRecord.objects.filter(kind=AccessKind.HISTORY).exists()
    client.force_login(tech)
    entry = client.get(links["entry"])
    assert len(entry.context["comparisons"]) == 5 and version.code.encode() in entry.content
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk))
    complete(tech, order)
    assert client.get(links["review"]).status_code == 403
    client.force_login(releaser)
    page = client.get(links["review"])
    assert page.context["comparisons"] == entry.context["comparisons"]
    review(releaser, order)
    assert version.code.encode() not in client.post(links["review"]).content
    client.force_login(tech)
    assert version.code.encode() not in client.post(links["entry"]).content
    client.force_login(releaser)
    preview = client.post(links["release"], {"preview_earlier": "include"})
    assert version.code.encode() in preview.content
    assert set(
        AccessRecord.objects.filter(
            kind=AccessKind.HISTORY, object_type="reports.reportversion"
        ).values_list("account_id", "object_id")
    ) == {(tech.pk, str(version.pk)), (releaser.pk, str(version.pk))}


def test_preview_is_signed_and_a_new_winning_accession_requires_another_decision(
    client, submit, accession, reviewed_order, releaser
):
    source, _ = submit(3)
    version = release(releaser, source).version
    client.force_login(releaser)
    url = reverse("reports:release", args=[accession.pk])
    original = client.get(url)
    assert version.code.encode() not in original.content
    page = client.post(url, {"preview_earlier": "include"})
    token = page.context["form"]["shown"].value()
    assert parse_claim(token, accession.pk) == claim(accession)
    assert not parse_claim(token + "x", accession.pk)
    assert client.post(url, {"shown": token + "x"}).status_code == 200
    assert not accession.report_versions.exists()
    newer, _ = submit(1)
    additional = release(releaser, newer).version
    changed = client.post(url, {"shown": token})
    assert earlier.CHANGED in changed.context["form"].non_field_errors()
    assert changed.context["earlier_included"]
    assert additional.code.encode() in changed.content
    assert not accession.report_versions.exists()
    current = changed.context["form"]["shown"].value()
    assert client.post(url, {"shown": current}).status_code == 302
    issued = accession.report_versions.get()
    assert additional.code in printed(issued)
    copy = client.get(reverse("reports:version", args=[issued.pk]))
    assert additional.code.encode() in copy.content
    assert AccessRecord.objects.filter(
        account=releaser,
        kind=AccessKind.HISTORY,
        object_type="reports.reportversion",
        object_id=str(issued.pk),
    ).exists()


def test_an_intervening_release_resets_the_comparison_choice(
    submit, accession, reviewed_order, second, tech, releaser, client
):
    old, _ = submit()
    source = release(releaser, old).version
    client.force_login(releaser)
    path = reverse("reports:release", args=[accession.pk])
    initial = client.get(path).context["form"]["shown"].value()
    choose = {"shown": initial, "preview_earlier": "include"}
    preview = client.post(path, choose)
    selected = preview.context["form"]["shown"].value()
    assert source.code.encode() in preview.content
    first = release(releaser, accession).version
    assert '"earlier"' not in first.content and first.number == 1
    finish(second, tech, releaser)
    for attempt in ({"shown": selected}, choose):
        stale = client.post(path, attempt)
        assert services.RELEASED_SINCE in stale.context["form"].non_field_errors()
        assert accession.report_versions.count() == 1 and stale.context["code"].endswith("-R2")
        assert not stale.context["earlier_included"] and stale.context["earlier_available"]
        fresh = parse_claim(stale.context["form"]["shown"].value(), accession.pk)
        assert fresh.versions == 1 and not fresh.earlier_accessions
        assert source.code.encode() not in stale.content


def test_an_opt_in_release_rolls_back_with_its_audit_event(
    submit, accession, reviewed_order, releaser
):
    source, _ = submit()
    release(releaser, source)
    shown = claim(accession)
    with patch("reports.services.record_event", side_effect=RuntimeError("Audit unavailable")):
        with pytest.raises(RuntimeError, match="Audit unavailable"):
            release(releaser, accession, shown=shown)
    assert not accession.report_versions.exists()
    assert release(releaser, accession, shown=shown).version.number == 1


@pytest.mark.django_db(transaction=True)
def test_recipient_added_while_releasing_for_the_submitter_only(
    submit, accession, reviewed_order, releaser, cs, other
):
    source, _ = submit()
    release(releaser, source)
    publication = partial(release, releaser, accession, shown=claim(accession))
    added, refused = race(partial(grant, cs, accession, other), publication)
    assert added.organization_id == other.pk
    assert isinstance(refused, ValidationError) and earlier.RECIPIENTS in refused.messages
    assert not accession.report_versions.exists()
