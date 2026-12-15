"""Ruled (verification V1, question 1): one rule for every version after the first: new laboratory
work since the latest version, whatever its kind (reports.services.new_work). Each sequence is
checked the same way on the release page, its POST and the accession's Reports panel, and for the
accession's status afterwards."""

from types import SimpleNamespace

import pytest
from django.urls import reverse

from accessions.models import Accession, Status
from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import place
from reports import services
from reports.models import ReportVersion
from reports.tests.conftest import finish, release

REFUSED = "refused"


def correct_reference(f):
    from accessions.services import correct_accession

    held = Accession.objects.get(pk=f.accession.pk)
    correct_accession(
        actor=f.cs,
        accession_id=held.pk,
        expected_revision=held.revision,
        reason="Synthetic: the reference was misread.",
        client_reference="REF-SEQUENCE-2",
    )


def cancel(f, order):
    from accessions.orders import cancel_order

    held = OrderedTest.objects.get(pk=order.pk)
    cancel_order(actor=f.cs, order_id=held.pk, expected_revision=held.revision, reason="Withdrawn")


def preliminary(f):
    """R1 preliminary: the panel reviewed, the titre pending."""
    f.pending = f.get("second")
    assert release(f.releaser, f.accession).version.kind == "preliminary"


def final(f):
    """R1 final: the panel reviewed, nothing else ordered."""
    assert release(f.releaser, f.accession).version.kind == "final"


def p_then_detail(f):
    preliminary(f)
    correct_reference(f)
    return REFUSED, Status.PRELIMINARY


def p_then_reviewed(f):  # (a)
    preliminary(f)
    finish(f.pending, f.tech, f.releaser)
    return "final", Status.FINAL


def p_then_cancelled(f):  # (b)
    preliminary(f)
    cancel(f, f.pending)
    return "final", Status.FINAL


def p_then_specimen_decided(f):  # (c)
    from accessions.specimens import decide_specimen

    waiting = f.get("add")(specimen_type=f.get("edta").pk)  # not decided yet
    assert release(f.releaser, f.accession).version.kind == "preliminary"
    decide_specimen(
        actor=f.cs,
        specimen_id=waiting.pk,
        expected_revision=waiting.revision,
        decision="accepted",
    )
    return "final", Status.FINAL


def f_then_detail(f):
    final(f)
    correct_reference(f)
    return REFUSED, Status.FINAL


def f_then_pending_addition(f):
    final(f)
    place(f.tech, f.get("specimen"), f.get("titre"))
    return REFUSED, Status.PRELIMINARY


def f_then_cancelled_addition(f):
    final(f)
    added = place(f.tech, f.get("specimen"), f.get("titre"))[0]
    cancel(f, added)
    return REFUSED, Status.FINAL


def f_then_reviewed_with_another_pending(f):  # (a)
    final(f)
    added, _other = place(f.tech, f.get("specimen"), f.get("titre"), f.get("chem"))
    finish(added, f.tech, f.releaser)
    return "preliminary", Status.PRELIMINARY


def f_p(f):
    """R1 final; two tests ordered since, one reviewed: R2 preliminary, the other pending."""
    final(f)
    added, f.pending = place(f.tech, f.get("specimen"), f.get("titre"), f.get("chem"))
    finish(added, f.tech, f.releaser)
    assert release(f.releaser, f.accession).version.kind == "preliminary"


def f_p_then_detail(f):
    f_p(f)
    correct_reference(f)
    return REFUSED, Status.PRELIMINARY


def f_p_then_cancelled(f):  # (b)
    f_p(f)
    cancel(f, f.pending)
    return "final", Status.FINAL


SEQUENCES = (
    p_then_detail,
    p_then_reviewed,
    p_then_cancelled,
    p_then_specimen_decided,
    f_then_detail,
    f_then_pending_addition,
    f_then_cancelled_addition,
    f_then_reviewed_with_another_pending,
    f_p_then_detail,
    f_p_then_cancelled,
)


@pytest.mark.parametrize("sequence", SEQUENCES, ids=[s.__name__ for s in SEQUENCES])
def test_every_version_after_the_first_needs_new_work_on_the_page_the_post_and_the_panel(
    request, client, accession, reviewed_order, releaser, tech, cs, sequence
):
    f = SimpleNamespace(
        get=request.getfixturevalue, accession=accession, releaser=releaser, tech=tech, cs=cs
    )
    expected, status = sequence(f)
    before = ReportVersion.objects.filter(accession=accession).count()
    latest = ReportVersion.objects.filter(accession=accession).latest("number")
    client.force_login(releaser)
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    accession_page = client.get(reverse("accessions:detail", kwargs={"pk": accession.pk}))
    offered = f'href="{url}"'.encode() in accession_page.content
    page = client.get(url)
    response = client.post(url, {"shown": page.context["form"]["shown"].value()})
    refusal = services.NOTHING_NEW.format(code=latest.code)
    if expected == REFUSED:
        assert not offered
        assert refusal in page.context["refusals"]
        assert b'name="shown"' not in page.content
        assert response.status_code == 200
        assert refusal in response.context["refusals"]
        assert "amended reports" in refusal
        assert ReportVersion.objects.filter(accession=accession).count() == before
    else:
        assert offered
        assert page.context["refusals"] == []
        assert page.context["kind"] == expected
        assert response.status_code == 302, response.context and response.context["refusals"]
        released = ReportVersion.objects.filter(accession=accession).latest("number")
        assert (released.number, released.kind) == (before + 1, expected)
    assert Accession.objects.get(pk=accession.pk).status == status
