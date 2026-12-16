import pytest
from django.core.cache import cache

from accessions.tests.conftest import *  # noqa: F403
from accessions.tests.order_fixtures import (  # noqa: F401
    accession,
    add,
    serum,
    specimen,
    subject,
    sup,
    tech,
)
from custody.services import claim, mark_case


@pytest.fixture(autouse=True)
def fresh_limits(db):
    cache.clear()


@pytest.fixture
def marked(cs, accession):  # noqa: F811
    return mark_case(actor=cs, accession_id=accession.pk, shown=claim(cs, accession))
