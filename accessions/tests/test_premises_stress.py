"""A stress run of ordinary operations around collection premises, on PostgreSQL: receipts and
corrections naming premises sites of the submitter and the owner, while those sites change kind
(premises and back, their numbers cleared and given again), are deactivated and reactivated, and
have other details changed. No deadlock may occur (rules-from-reviews 5).

STRESS_SECONDS (default 8) sets how long it lasts; run it with 20 for a release check.
"""

import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, connections

from accessions.models import Accession
from accessions.services import correct_accession, receive_accession
from clients.models import ClientSite
from clients.premises import demonstration_number
from clients.services import update_site


def _in_thread(pool, work):
    def run():
        try:
            return work()
        finally:
            connections.close_all()

    return pool.submit(run)


def _shown(site):
    return [site.name, site.premises_number, site.location_identifier]


def _is_deadlock(error):
    return getattr(error.__cause__, "sqlstate", None) == "40P01"


@pytest.mark.django_db(transaction=True)
def test_premises_operations_at_once_never_deadlock(make_user, clinic, farm, rex, today):
    seconds = float(os.environ.get("STRESS_SECONDS", "8"))
    numbers = {}
    sites = []
    for n, (client, code) in enumerate(((farm, "N"), (farm, "S"), (clinic, "C"))):
        pin = demonstration_number(f"ZZ900{n}")
        site = ClientSite.objects.create(
            client=client, code=code, name=f"Premises {code}", kind="premises", premises_number=pin
        )
        numbers[site.pk] = pin
        sites.append(site)
    receivers = [make_user(f"r{n}", "client_services") for n in range(3)]
    keepers = [make_user(f"k{n}", "supervisor") for n in range(2)]
    first = receive_accession(
        actor=receivers[0],
        submitter_id=clinic.pk,
        owner=farm.pk,
        collection_premises=sites[0].pk,
        premises_shown=_shown(sites[0]),
        animals=[rex.pk],
        collected_on=today,
        route="courier",
    )
    counts = {"done": 0, "refused": 0, "deadlocks": 0, "errors": []}
    lock = threading.Lock()
    stop = time.monotonic() + seconds

    def one(kind, rng):
        site = ClientSite.objects.get(pk=rng.choice(sites).pk)
        if kind == "receive":
            receive_accession(
                actor=rng.choice(receivers),
                submitter_id=clinic.pk,
                owner=farm.pk,
                collection_premises=site.pk,
                premises_shown=_shown(site),
                animals=[rex.pk],
                collected_on=today,
                route="courier",
            )
        elif kind == "correct":
            accession = Accession.objects.order_by("?").first() or first
            correct_accession(
                actor=rng.choice(receivers),
                accession_id=accession.pk,
                expected_revision=accession.revision,
                reason="Premises as written on the form",
                **rng.choice(
                    [
                        {"collection_premises": site.pk, "premises_shown": _shown(site)},
                        {"collection_premises": None},
                    ]
                ),
            )
        elif kind == "owner":
            accession = Accession.objects.order_by("?").first() or first
            correct_accession(
                actor=rng.choice(receivers),
                accession_id=accession.pk,
                expected_revision=accession.revision,
                reason="Owner as written on the form",
                owner=rng.choice([farm.pk, None]),
            )
        elif kind == "kind":
            back = site.kind != "premises"
            update_site(
                actor=rng.choice(keepers),
                site_id=site.pk,
                expected_revision=site.revision,
                reason="Kind",
                kind="premises" if back else "office",
                premises_number=numbers[site.pk] if back else "",
                location_identifier="",
            )
        elif kind == "active":
            update_site(
                actor=rng.choice(keepers),
                site_id=site.pk,
                expected_revision=site.revision,
                reason="Status",
                is_active=not site.is_active,
            )
        elif kind == "phone":
            update_site(
                actor=rng.choice(keepers),
                site_id=site.pk,
                expected_revision=site.revision,
                reason="Phone",
                phone=f"555-01{rng.randint(10, 99)}",
            )

    def worker(seed, kinds):
        rng = random.Random(seed)
        while time.monotonic() < stop:
            try:
                one(rng.choice(kinds), rng)
            except ValidationError, PermissionDenied:
                outcome = "refused"
            except OperationalError as error:
                outcome = "deadlocks" if _is_deadlock(error) else "errors"
                if outcome == "errors":
                    with lock:
                        counts["errors"].append(repr(error))
                    continue
            else:
                outcome = "done"
            with lock:
                counts[outcome] += 1

    plans = [
        ("receive", "correct"),
        ("receive", "kind"),
        ("correct", "owner"),
        ("kind", "active", "phone"),
        ("receive", "active"),
        ("correct", "kind", "owner", "phone"),
    ]
    with ThreadPoolExecutor(len(plans)) as pool:
        futures = [_in_thread(pool, lambda s=s, k=k: worker(s, k)) for s, k in enumerate(plans)]
        for future in futures:
            future.result(seconds + 60)
    print(f"premises stress {seconds:g}s: {counts}")  # shown with -rP, for the handoff's counts
    assert counts["deadlocks"] == 0 and not counts["errors"], counts
    assert counts["done"] > 0, counts
