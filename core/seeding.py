"""The demonstration seed, app by app (seed_demo runs it; reset_demo runs seed_demo).

Each app in SEED_APPS has a `seed.py` with two functions taking a SeedContext:
`seed_setup(ctx)` (configuration: catalogs, settings) and `seed_records(ctx)` (organizations,
portal accounts, and the records feature work adds). All setups run first, then all records,
each phase in SEED_APPS order, which follows the apps' dependencies. Seeds write through the
apps' audited services, create their records once, and use synthetic data only. A database reset
by reset_demo has lost rows that data migrations created, so a setup recreates what it needs.
"""

from contextlib import contextmanager
from contextvars import ContextVar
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
    "submissions",
    "indicators",
    "referrals",
    "billing",
    "runs",
    "imports",
    "exports",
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


_SEEDING = ContextVar("seeding", default=False)


def demonstration():
    """Suppress notices and export delivery during every seed, even an unsealed one. After a
    seed, a public demonstration stays quiet even if its laboratory is renamed or the signing key
    rotates. The marker is enough to suppress mail and export delivery. Only core.demo.is_sealed
    can authorize a reset."""
    from core.demo import SEAL_ACTION
    from core.models import AuditEvent

    return (
        _SEEDING.get()
        or AuditEvent.objects.filter(
            action=SEAL_ACTION, object_type="core.lab", object_id="1"
        ).exists()
    )


def run_seed(ctx):
    token = _SEEDING.set(True)
    try:
        for phase in PHASES:
            for app in SEED_APPS:
                getattr(import_module(f"{app}.seed"), phase)(ctx)
    finally:
        _SEEDING.reset(token)


@contextmanager
def clock(moment, *, fixed=False):
    """Seed only: within the block `django.utils.timezone.now()` reads `moment` and runs on from
    it, so a service records an example's past step (a decision made last month) with its audit
    event at that time, as it would have been recorded then. Use fixed for an exact scheduled
    instant shared with a database trigger. Fields whose default captured the
    clock function (a record's created_at) keep the real time. Never used by a request."""
    real = timezone.now
    started = real()
    timezone.now = (lambda: moment) if fixed else (lambda: moment + (real() - started))
    try:
        yield
    finally:
        timezone.now = real
