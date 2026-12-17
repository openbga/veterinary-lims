"""Release examples on a schema with submitter notices but no additional recipients."""

from contextlib import contextmanager
from unittest.mock import patch

from django.db import connection

from accounts.models import User
from reports.models import RecipientRevocation, ReportDelivery, ReportDispatch, ReportRecipient

DELIVERY_MODELS = (ReportRecipient, RecipientRevocation, ReportDelivery, ReportDispatch)


@contextmanager
def before_recipients():
    """Keep the real release, submitter notice and audit paths on the predecessor."""
    tables = {model._meta.db_table for model in DELIVERY_MODELS}
    assert tables.isdisjoint(connection.introspection.table_names())
    with (
        patch("reports.recipients._current", return_value=ReportRecipient.objects.none()),
        patch("reports.notices.recipient_readers", return_value=User.objects.none()),
    ):
        yield


def assert_no_deliveries():
    for model in DELIVERY_MODELS:
        assert not model.objects.exists(), model._meta.label
