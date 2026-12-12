"""The demonstration seed, app by app (seed_demo runs it; reset_demo runs seed_demo).

Each app in SEED_APPS has a `seed.py` with two functions taking a SeedContext:
`seed_setup(ctx)` (configuration: catalogs, settings) and `seed_records(ctx)` (organizations,
portal accounts, and the records feature work adds). All setups run first, then all records,
each phase in SEED_APPS order, which follows the apps' dependencies. Seeds write through the
apps' audited services, create their records once, and use synthetic data only. A database reset
by reset_demo has lost rows that data migrations created, so a setup recreates what it needs.
"""

from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import import_module
from typing import Any

from django.utils import timezone

# In dependency order: feature apps add themselves after the apps their seed reads.
SEED_APPS = (
    "clients",
    "animals",
    "catalog",
    "accessions",
    "terminology",
    "external_ids",
    "labels",
    "turnaround",
    "authorizations",
    "results",
    "accessions.dashboard",  # the dashboards item's examples (accessions/dashboard/seed.py)
    "jobs",  # the Administrator dashboard's failed notice (jobs/seed.py)
    "reports",
)
PHASES = ("seed_setup", "seed_records")


@dataclass(frozen=True)
class SeedContext:
    password: str  # DEMO_PASSWORD, for the portal accounts a seed creates
    stdout: Any = None
    # What a seed created in this run, for a later seed to use by identity rather than look up
    # again by a code someone may have reused: {"clients": {account code: Client}}.
    created: dict = field(default_factory=dict)
    # The seed's day, read once for the run (accounts.grant_ends.later_today): the ends it sets
    # count from it, so a run that crosses midnight gives them one day. None: read when needed.
    day: Any = None


def run_seed(ctx):
    for phase in PHASES:
        for app in SEED_APPS:
            getattr(import_module(f"{app}.seed"), phase)(ctx)


@contextmanager
def clock(moment):
    """Seed only: within the block `django.utils.timezone.now()` reads `moment` and runs on from
    it, so a service records an example's past step (a decision made last month) with its audit
    event at that time, as it would have been recorded then. Fields whose default captured the
    clock function (a record's created_at) keep the real time. Never used by a request."""
    real = timezone.now
    started = real()
    timezone.now = lambda: moment + (real() - started)
    try:
        yield
    finally:
        timezone.now = real
