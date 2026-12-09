import pytest

from core.models import AuditEvent
from labels.models import LabelPrint

pytestmark = pytest.mark.django_db


def test_print_records_and_returns_a_pdf(add, print_now):
    first, second = add(), add()
    label_print, document = print_now([first, second], copies=2)
    assert document.startswith(b"%PDF")
    assert LabelPrint.objects.get().copies == 2
    event = AuditEvent.objects.get(action="labels.printed")
    assert event.after["specimens"] == [first.code, second.code]
    assert event.after["labels"] == 4
