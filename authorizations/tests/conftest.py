"""Administrative examples reuse real order fixtures. No staff member starts with a grant."""

import pytest

from accessions.tests.conftest import *  # noqa: F403
from accessions.tests.order_fixtures import *  # noqa: F403
from accessions.tests.order_fixtures import place
from accessions.tests.test_official_forms import later, official  # noqa: F401
from accounts.grant_ends import database_today
from results.tests.conftest import grant_review


@pytest.fixture
def day():
    return database_today()


@pytest.fixture
def reviewer(make_user):
    return grant_review(make_user("reviewer", "pathologist"))


@pytest.fixture
def order(cs, specimen, chem):
    return place(cs, specimen, chem)[0]


@pytest.fixture
def official_order(cs, specimen, accession, official):  # noqa: F811  pytest fixture
    declaration = later(cs, accession, official)
    return place(cs, specimen, official, official_shown={official.pk: declaration.pk})[0]
