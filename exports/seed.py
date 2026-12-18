"""The example target is off. A seed never queues a report or creates a receipt."""

from django.db import connection

from accounts.models import User
from accounts.roles import has_role
from terminology.services import DEMO_SYSTEM

from .models import Target
from .services import create_target


def seed_setup(ctx):
    """No starter targets."""


def seed_records(ctx):
    if not ctx.created.get("clients"):
        return
    # An upgrade rehearsal can seed the predecessor before exports is installed.
    if (
        Target._meta.db_table not in connection.introspection.table_names()
        or Target.objects.exists()
    ):
        return
    admin = User.objects.filter(username="demo_admin").first()
    if admin and has_role(admin, "admin"):
        create_target(actor=admin, code="DEMO-LOCAL", system=DEMO_SYSTEM)
