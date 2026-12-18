"""An entirely synthetic laboratory with reviewed and releasable orders."""

import pytest

from exports.models import Dispatch
from exports.services import create_target
from reports.tests.conftest import *  # noqa: F403
from reports.tests.conftest import release


@pytest.fixture
def administrator(make_user):  # noqa: F811
    return make_user("local-exports", "admin")


@pytest.fixture
def enabled(administrator):
    return create_target(actor=administrator, code="WEST", system="Example codes", enabled=True)


@pytest.fixture
def queued(enabled, reviewed_order, releaser, accession):  # noqa: F811
    version = release(releaser, accession).version
    return Dispatch.objects.get(export__version=version)
