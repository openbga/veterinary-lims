"""Independent checks of registration ownership, including shared keys and shared readers."""

from dataclasses import dataclass
from datetime import timedelta

import pytest
from django import forms
from django.urls import reverse

from accessions import dashboard as receipt
from accessions import forms as accession_forms
from accessions import orders, specimen_list
from accessions.days import day_start, laboratory_today
from accessions.models import Status
from accessions.registry import Registry
from core.dashboards import figures
from reports import selectors
from reports.tests.conftest import release
from results.intervals import order_judgement_inputs

from .test_train_registrations import board, deviation, listed

ABSENT = "synthetic_unused_extension"


@pytest.mark.parametrize("inactive_last", [False, True])
@pytest.mark.parametrize("kind", ["judgement", "status"])
def test_an_absent_owner_cannot_displace_an_active_reader(
    monkeypatch, accession, reviewed_order, releaser, kind, inactive_last
):
    if kind == "judgement":
        monkeypatch.setattr(orders, "_JUDGEMENT_INPUTS", Registry())
        register, reader, owner = (
            orders.register_judgement_inputs,
            order_judgement_inputs,
            "results",
        )
    else:
        release(releaser, accession)
        monkeypatch.setattr(orders, "REPORTED_STATUS", Registry())
        register, reader, owner = (
            orders.register_reported_status,
            selectors.reported_status,
            "reports",
        )

    for app in (owner, ABSENT) if inactive_last else (ABSENT, owner):
        register(reader, app=app)
        register(reader, app=app)

    if kind == "judgement":
        facts = orders.reviewed_facts(accession.pk)
        assert facts == {reviewed_order.pk: (reviewed_order.test_code, (reader(reviewed_order),))}
    else:
        assert orders.reported_status(accession.pk) == Status.FINAL


@pytest.mark.parametrize("inactive_last", [False, True])
@pytest.mark.parametrize("kind", ["accessions", "specimens"])
def test_an_absent_filter_owner_does_not_hide_an_installed_apps_field(
    client, cs, reviewed_order, accession, releaser, monkeypatch, inactive_last, kind
):
    release(releaser, accession)
    client.force_login(cs)
    if kind == "accessions":
        module, form, key = accession_forms, accession_forms.AccessionFilter, "report"
        setup, route, value = selectors.register_list_filter, "accessions:list", "unreleased"
    else:
        module, form, key = specimen_list, specimen_list.SpecimenFilter, "final_report"
        setup, route, value = selectors.register_specimen_filter, "accessions:specimen-list", "no"
    # Isolate both durable registration points and keep the real list's reference to the registry.
    registry = module.LIST_FILTERS
    monkeypatch.setattr(registry, "_entries", {})
    monkeypatch.setattr(form, "base_fields", dict(form.base_fields))

    def add_absent():
        module.register_list_filter(
            key, forms.CharField(required=False, label="Absent"), lambda qs, value: qs, app=ABSENT
        )

    for install in (
        (lambda: setup(app="reports"), add_absent)
        if inactive_last
        else (add_absent, lambda: setup(app="reports"))
    ):
        install()
        install()

    response = client.get(reverse(route), {key: value})
    assert response.status_code == 200
    assert response.context["page_obj"].paginator.count == 0
    assert key in response.context["filter_form"].fields


@dataclass
class CallableReader:
    """A valid callable with value equality, hence no hash."""

    calls: int = 0

    def __call__(self, order):
        self.calls += 1
        return order.pk


def test_existing_judgement_registration_accepts_callable_objects_without_a_hash(
    monkeypatch, reviewed_order, accession
):
    monkeypatch.setattr(orders, "_JUDGEMENT_INPUTS", Registry())
    reader = CallableReader()
    orders.register_judgement_inputs(reader, app="results")
    orders.register_judgement_inputs(reader, app="results")
    assert orders.reviewed_facts(accession.pk)[reviewed_order.pk][1] == (reviewed_order.pk,)
    assert reader.calls == 1


@pytest.mark.parametrize("registration_order", [(0, 1), (1, 0)])
def test_two_distinct_narrowings_from_one_app_both_reach_the_figure(
    monkeypatch,
    registration_order,
    client,
    cs,
    add,
    accession,
    reviewed_order,
    releaser,
    receive,
    rex,
):
    figures()  # Discover the ordinary declarations before substituting the refinements.
    monkeypatch.setattr(receipt, "DEVIATION_FILTERS", Registry())
    today = laboratory_today()
    previous_day = today - timedelta(days=1)
    old = receive(animals=[rex], collected_on=previous_day, received_at=day_start(previous_day))
    deviation(add, accession_id=old.pk, subject=old.subjects.get().pk)
    deviation(add)
    release(releaser, accession)
    client.force_login(cs)
    refinements = [
        ({"received_from": today.isoformat()}, "were received today"),
        ({"final_report": "no"}, "have no final report"),
    ]
    for idx in registration_order:
        params, wording = refinements[idx]
        for _ in range(2):
            receipt.narrow_deviations(params, wording=wording, app="reports")
    result = board(client)["accessions.deviation_unconsulted"]
    assert result["count"] == len(listed(client, result["url"])) == 0
    for params, wording in refinements:
        assert all(f"{key}={value}" in result["url"] for key, value in params.items())
        assert str(result["definition"]).count(wording) == 1


@pytest.mark.xfail(
    strict=True,
    reason="Ruled (T1-V1: apps are switched at start): an installation switches an app on or off "
    "in its settings, at start; changing the installed apps inside a running process is a device "
    "of tests.",
)
@pytest.mark.django_db(transaction=True)
def test_first_dashboard_while_reports_is_off_does_not_hide_it_on_subsequent_requests(
    accession, reviewed_order, releaser, cs, add
):
    """Use a fresh Django process so no earlier page has discovered the report figures."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    from django.db import connection

    deviation(add)
    release(releaser, accession)
    script = """
import sys
from django.conf import settings
settings.DATABASES["default"]["NAME"] = sys.argv[1]
settings.ALLOWED_HOSTS = ["testserver"]
import django
django.setup()
from django.contrib.auth import get_user_model
from django.test import Client, modify_settings
from django.test.utils import setup_test_environment
from django.urls import reverse
setup_test_environment()
url = reverse("dashboard")
client = Client()
client.force_login(get_user_model().objects.get(pk=sys.argv[2]))
def observe():
    page = client.get(url)
    assert page.status_code == 200
    key = "accessions.deviation_unconsulted"
    figure = next(f for f in page.context["figures"] if f["key"] == key)
    return (
        figure["count"], "final_report=no" in figure["url"],
        "no final report" in str(figure["definition"]),
    )
with modify_settings(INSTALLED_APPS={"remove": ["reports"]}):
    assert observe() == (1, False, False)
after = observe()
assert after == (0, True, True), after
"""
    db = connection.settings_dict["NAME"]
    assert db.startswith("test_")
    proc = subprocess.run(
        [sys.executable, "-c", script, db, str(cs.pk)],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings"},
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
