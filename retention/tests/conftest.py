import pytest

from accessions.tests.order_fixtures import place
from reports.tests.conftest import *  # noqa: F403
from reports.tests.conftest import finish, release
from retention import selectors, services
from retention.models import RetentionClass


@pytest.fixture
def example_test(make_test, clinpath, serum):
    return lambda code: make_test(code, f"Example {code}", clinpath, [], [serum])


@pytest.fixture
def first(example_test, specimen, tech, releaser):
    order = place(tech, specimen, example_test("ALPHA"))[0]
    return finish(order, tech, releaser, {"RESULT": "Example entry"})


@pytest.fixture
def final(first, releaser, accession):
    return release(releaser, accession).version


def facts(specimen):
    return selectors.read(selectors.specimens().get(pk=specimen.pk))


def policy(actor, test, days=3, positive_days=None, **kwargs):
    previous = RetentionClass.objects.filter(test=test).order_by("-number").first()
    return services.set_class(
        actor=actor,
        test_id=test.pk,
        claim=kwargs.pop("claim", selectors.class_claim(test, previous)),
        name=kwargs.pop("name", "Example class"),
        days=days,
        positive_days=positive_days,
        reason=kwargs.pop("reason", "Example review"),
        **kwargs,
    )


def confirm(actor, specimen, classifications=None, **kwargs):
    return services.review(
        actor=actor,
        specimen_id=specimen.pk,
        claim=kwargs.pop("claim", facts(specimen).claim("review")),
        classifications={} if classifications is None else classifications,
        reason=kwargs.pop("reason", "Example policy review"),
        **kwargs,
    )


def event(actor, specimen, kind, **kwargs):
    return services.record(
        actor=actor,
        specimen_id=specimen.pk,
        kind=kind,
        claim=kwargs.pop("claim", facts(specimen).claim(kind)),
        **kwargs,
    )


@pytest.fixture
def scheduled(sup, specimen, first, final):
    policy(sup, first.test)
    return confirm(sup, specimen)
