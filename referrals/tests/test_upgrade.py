"""The referral migration is additive. No reverse may discard recorded evidence."""

import pytest
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from referrals.models import Laboratory, Referral, ResultSource, ReviewSource
from reports.content import read_accession
from reports.models import ReportVersion
from reports.tests.conftest import finish, release

from .test_referrals import VALUE

pytestmark = pytest.mark.django_db(transaction=True)


def test_earlier_ordinary_release_survives_referral_migration(tech, reviewer, second, accession):
    tip = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        MigrationExecutor(connection).migrate([("referrals", None)])
        with modify_settings(INSTALLED_APPS={"remove": "referrals"}):
            finish(second, tech, reviewer, values=VALUE)
            copy = release(reviewer, accession).version
            expected = read_accession(accession.pk).content
            body = bytes(copy.pdf)
    finally:
        MigrationExecutor(connection).migrate(tip)
    previous = ReportVersion.objects.get(pk=copy.pk)
    assert bytes(previous.pdf) == body
    assert read_accession(accession.pk).content == expected
    assert not Laboratory.objects.exists()
    assert not ResultSource.objects.exists()
    assert not ReviewSource.objects.exists()


def test_reversal_keeps_the_register_and_report(received):
    tip = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        with pytest.raises(IntegrityError, match="manage.py migrate"):
            MigrationExecutor(connection).migrate([("referrals", None)])
    finally:
        MigrationExecutor(connection).migrate(tip)
    assert Referral.objects.get(pk=received.pk) == received
