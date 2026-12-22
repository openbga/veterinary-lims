"""The History panel on an accession, a specimen and an animal (core.history): newest first, the
kinds, the correction table and the interval-basis marker, with invented records."""

import datetime
import re

import pytest
from django.urls import reverse

from accessions.models import Accession, Specimen
from accessions.services import correct_accession
from accessions.specimens import correct_specimen
from animals.models import Animal
from animals.services import update_animal
from core import history
from core.models import UserPreference

pytestmark = pytest.mark.django_db


def panel(response):
    body = response.content.decode()
    start = body.index('id="history-heading"')
    return body[start : body.index("</section>", start)]


def titles(html):
    return re.findall(r'<span class="vr-timeline-title">([^<]+)</span>', html)


def entries(html):
    return re.findall(r"<li class=\"vr-history-item\".*?</li>", html, re.S)


def test_an_accession_shows_its_newest_change_first_with_what_it_changed(client, cs, accession):
    day = accession.collected_on - datetime.timedelta(days=1)
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Collection date misread on the form",
        collected_on=day,
    )
    accession = Accession.objects.get(pk=accession.pk)
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Practice asked for it sooner",
        priority="stat",
    )
    client.force_login(cs)
    html = panel(client.get(reverse("accessions:detail", args=[accession.pk])))
    assert titles(html) == ["Details corrected", "Details corrected", "Accession received"]
    newest, dated, received = entries(html)
    assert "Changes the interval basis" in dated and "Changes the interval basis" not in newest
    assert '<th scope="row">Collection date</th>' in dated
    assert f'<del class="vr-prior">{accession.collected_on + datetime.timedelta(days=1)}' in dated
    assert f"<td>{day.isoformat()}</td>" in dated
    assert '<span class="vr-history-label">Reason</span> Collection date misread' in dated
    assert '<th scope="row">Priority</th>' in newest
    assert 'data-vr-history-kind="corrections"' in newest and "data-vr-history-kind" not in received
    counts = dict(re.findall(r'data-vr-history-filter="(\w*)" data-vr-count="(\d+)"', html))
    assert counts == {"": "3", "corrections": "2", "decisions": "0", "orders": "0"}


def test_a_personal_detail_reads_as_changed_never_its_value(client, cs, accession):
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Owner named on the form",
        owner_name="Example Owner Name",
    )
    client.force_login(cs)
    html = panel(client.get(reverse("accessions:detail", args=[accession.pk])))
    assert (
        '<th scope="row">Owner&#x27;s name</th><td><del class="vr-prior">Not shown</del></td>'
        "<td>Changed</td>" in html
    )
    assert "Example Owner Name" not in html


def test_the_oldest_first_choice_holds_on_every_record_page(client, cs, accession, rex):
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Practice asked for it sooner",
        priority="stat",
    )
    UserPreference.objects.create(user=cs, key=history.ORDER_KEY, value=history.OLDEST)
    client.force_login(cs)
    html = panel(client.get(reverse("accessions:detail", args=[accession.pk])))
    assert titles(html) == ["Accession received", "Details corrected"]
    assert 'data-vr-history="oldest"' in html
    assert re.search(r'<option value="oldest" selected\s*>Oldest first</option>', html)


def test_a_specimen_correction_to_its_collection_date_says_it_changes_the_interval_basis(
    client, cs, accession, add
):
    specimen = add(decision="accepted")
    specimen = Specimen.objects.get(pk=specimen.pk)
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason="Collected the day before",
        collected_on=accession.collected_on - datetime.timedelta(days=1),
        collected_shown=accession.collected_on,
    )
    specimen = Specimen.objects.get(pk=specimen.pk)
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason="Two tubes came in",
        containers=2,
    )
    client.force_login(cs)
    html = panel(client.get(reverse("accessions:specimen-detail", args=[specimen.pk])))
    newest, dated, *older = entries(html)
    assert titles(newest) == ["Specimen corrected"] and titles(dated) == ["Specimen corrected"]
    assert "Changes the interval basis" in dated and '<th scope="row">Collection date</th>' in dated
    assert (
        "Changes the interval basis" not in newest and '<th scope="row">Containers</th>' in newest
    )
    assert titles(older[-1]) == ["Specimen recorded"]


def test_an_animal_correction_to_its_sex_says_it_changes_the_interval_basis(client, cs, rex):
    update_animal(
        actor=cs,
        animal_id=rex.pk,
        expected_revision=rex.revision,
        reason="Seen at the visit",
        sex="male",
    )
    rex = Animal.objects.get(pk=rex.pk)
    update_animal(
        actor=cs,
        animal_id=rex.pk,
        expected_revision=rex.revision,
        reason="Owner's spelling",
        name="Rexy",
    )
    client.force_login(cs)
    html = panel(client.get(reverse("animal:detail", args=[rex.pk])))
    renamed, sexed = entries(html)[:2]
    assert "Changes the interval basis" in sexed and '<th scope="row">Sex</th>' in sexed
    assert '<del class="vr-prior">Castrated male</del></td><td>Male</td>' in sexed
    assert "Changes the interval basis" not in renamed
    assert '<th scope="row">Animal name</th>' in renamed
