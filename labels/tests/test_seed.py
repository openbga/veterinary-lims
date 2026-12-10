"""The demonstration seed's label prints."""

import io

import pytest
from django.core.management import call_command

from accessions.specimen_models import Decision
from core.models import AuditEvent
from labels.models import LabelPrint, LabelSettings, PrintedSpecimen

SHARED = "synthetic-test-password-only"


def _seed():
    out = io.StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    return out.getvalue()


@pytest.fixture
def seeded(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", SHARED)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    return _seed()


@pytest.mark.django_db
def test_the_seed_prints_and_reprints_labels_at_the_default_size(seeded):
    assert "example label print" not in seeded, seeded
    assert LabelSettings.objects.get().revision == 1  # the seed never sets the label size
    prints = list(LabelPrint.objects.order_by("pk"))
    assert len(prints) == 3
    assert [p.copies for p in prints] == [1, 2, 1]
    assert {(p.width_mm, p.height_mm) for p in prints} == {
        (prints[0].width_mm, prints[0].height_mm)
    }
    assert str(prints[0].width_mm) == "50.8"
    reprinted = PrintedSpecimen.objects.filter(label_print=prints[1]).get()
    assert PrintedSpecimen.objects.filter(specimen_id=reprinted.specimen_id).count() == 2
    printed = PrintedSpecimen.objects.select_related("specimen")
    assert all(item.specimen.decision != Decision.REJECTED for item in printed)
    assert AuditEvent.objects.filter(action="labels.printed").count() == 3


@pytest.mark.django_db
def test_seeding_again_prints_nothing_more(seeded):
    before = LabelPrint.objects.count()
    _seed()
    assert LabelPrint.objects.count() == before


@pytest.mark.django_db
def test_a_label_size_the_demonstration_refuses_leaves_the_prints_out(monkeypatch):
    """A laboratory whose saved size cannot hold the labels' text: each print stands alone and
    the seed says how many it left out."""
    from labels import layout

    monkeypatch.setenv("DEMO_PASSWORD", SHARED)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setattr(layout, "QR_MODULE_MIN", 5.0)  # no QR code fits any label
    out = _seed()
    assert "Left out 3 example label prints" in out
    assert not LabelPrint.objects.exists()
