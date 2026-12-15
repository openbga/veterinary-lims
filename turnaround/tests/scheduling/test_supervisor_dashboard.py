"""The Laboratory supervisor dashboard's work and risk: one row per section the person leads, as on
the bench, with the part ordered outside the catalog's rule; every section, said so, for a person
who leads none; Specimens not decided since before today and Deviations without client
consultation at risk. The turnaround panel and Recently added organizations moved off it."""

from datetime import UTC, datetime

import pytest
from django.urls import reverse
from django.utils import timezone

from accessions.tests.conftest import cattle  # noqa: F401 - the fixture
from accessions.tests.order_fixtures import cow_pcr, place  # noqa: F401 - the fixture
from catalog.models import Section
from turnaround.models import Target

from .test_selectors import order_at  # noqa: F401 - the fixture

pytestmark = pytest.mark.django_db

NOW = datetime(2024, 12, 25, 16, tzinfo=UTC)
NO_LED = "You lead no section, so every section is shown."


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }


@pytest.fixture
def work(order_at, chem, titre, cow_pcr, cs, monkeypatch):  # noqa: F811
    """Clinical pathology: a routine chemistry, overdue. Serology: a STAT titre due today, and a
    cattle PCR ordered on the dog outside the catalog's rule with a reason."""
    (old,) = order_at("2024-12-23T18:00:00+00:00", chem)
    (stat,) = order_at("2024-12-25T15:00:00+00:00", titre, priority="stat")
    place(
        cs,
        stat.specimen,
        cow_pcr,
        outside_reason="The practice asked for it on this dog.",
    )
    Target.objects.create(test=chem, business_days=1)
    Target.objects.create(test=titre, business_days=0)
    monkeypatch.setattr(timezone, "now", lambda: NOW)
    return {"old": old, "stat": stat}


def rows(response):
    (shown,) = [f for f in response.context["figures"] if f["key"] == "accessions.led_sections"]
    assert not shown["failed"]
    return shown


def listed(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    return response.context["page_obj"].paginator.count


def test_a_supervisor_who_leads_a_section_sees_its_row_with_the_outside_part(
    client, make_user, work, serology
):
    supervisor = make_user("sup-leads", "supervisor")
    Section.objects.filter(pk=serology.pk).update(lead=supervisor)
    client.force_login(supervisor)
    response = client.get(reverse("dashboard"))
    assert response.context["dashboard"].key == "supervisor"
    shown = rows(response)
    assert shown["notice"] == ""
    assert [row["label"] for row in shown["rows"]] == ["Serology"]
    (row,) = shown["rows"]
    parts = {part["key"]: part["count"] for part in row["parts"]}
    assert row["count"] == 2
    assert parts == {
        "stat": 1,
        "outside": 1,
        "overdue": 0,
        "due_today": 1,
    }  # PCR: routine, no target
    for link in (row, *row["parts"]):
        assert listed(client, link["url"]) == link["count"], link
    assert "?outside=yes" in next(p["url"] for p in row["parts"] if p["key"] == "outside")
    assert NO_LED.encode() not in response.content
    assert response.context["turnaround"] is None and response.context["recent_clients"] is None


def test_a_supervisor_who_leads_none_sees_every_section_and_is_told(client, make_user, work):
    client.force_login(make_user("sup-leads-none", "supervisor"))
    response = client.get(reverse("dashboard"))
    shown = rows(response)
    assert shown["notice"] == NO_LED
    assert NO_LED.encode() in response.content
    assert [row["label"] for row in shown["rows"]] == ["Serology", "Clinical pathology"]
    for row in shown["rows"]:
        assert listed(client, row["url"]) == row["count"]
        for part in row["parts"]:
            assert listed(client, part["url"]) == part["count"], (row["label"], part)


def test_another_persons_sections_are_not_counted(client, make_user, work, serology, clinpath):
    other = make_user("sup-other", "supervisor")
    Section.objects.filter(pk=clinpath.pk).update(lead=other)
    me = make_user("sup-me", "supervisor")
    Section.objects.filter(pk=serology.pk).update(lead=me)
    client.force_login(me)
    assert [row["label"] for row in rows(client.get(reverse("dashboard")))["rows"]] == ["Serology"]


def test_specimens_not_decided_since_before_today_at_risk(
    client, make_user, add, receive, rex, monkeypatch
):
    monkeypatch.setattr(timezone, "now", lambda: NOW)
    old = receive(
        animals=[rex],
        received_at=datetime(2024, 12, 24, 15, tzinfo=UTC),
        collected_on=datetime(2024, 12, 24).date(),
    )
    add(accession_id=old.pk, subject=old.subjects.get().pk)
    new = receive(
        animals=[rex],
        received_at=datetime(2024, 12, 25, 14, tzinfo=UTC),
        collected_on=datetime(2024, 12, 25).date(),
    )
    add(accession_id=new.pk, subject=new.subjects.get().pk)
    client.force_login(make_user("sup-risk", "supervisor"))
    response = client.get(reverse("dashboard"))
    figures = {f["key"]: f for f in response.context["figures"]}
    before = figures["accessions.undecided_before_today"]
    assert before["group"] == "risk" and before["count"] == 1
    assert listed(client, before["url"]) == 1
    assert "accessions.deviation_unconsulted" in figures
    assert figures["accessions.deviation_unconsulted"]["group"] == "risk"


def test_two_sections_of_one_name_read_apart(client, make_user, work, serology, clinpath):
    """A retired section and its replacement can share a name: each row's code is part of every
    accessible name of the row (review round 2, F7), so no two links read the same."""
    # Active names are unique (section_active_name); retired ones may repeat.
    Section.objects.filter(pk__in=[clinpath.pk, serology.pk]).update(is_active=False)
    Section.objects.filter(pk=clinpath.pk).update(name=serology.name)
    client.force_login(make_user("sup-same-name", "supervisor"))
    response = client.get(reverse("dashboard"))
    shown = rows(response)["rows"]
    assert sorted(row["label"] for row in shown) == ["Serology (retired)", "Serology (retired)"]
    assert sorted(row["code"] for row in shown) == sorted([clinpath.code, serology.code])
    html = response.content.decode()
    assert html.count(f'aria-label="Serology (retired) ({clinpath.code}), STAT: ') == 1
    assert html.count(f'aria-label="Serology (retired) ({serology.code}), STAT: ') == 1
