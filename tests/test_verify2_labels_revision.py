"""Size-form revisions as served, submitted, and recovered after a session limit."""

import subprocess
from pathlib import Path
from types import ModuleType

import pytest
from django.urls import reverse

from accessions.tests.conftest import PASSWORD
from core.models import AuditEvent
from labels import urls
from labels.models import LabelSettings
from labels.services import SIZE_REVISION, update_label_size
from labels.tests.conftest import *  # noqa: F403
from labels.tests.test_kept import KEPT_FIELD, past_the_limit

pytestmark = pytest.mark.django_db


def version_of(page):
    return str(page.context["form"]["expected_revision"].value())


def test_only_the_current_drawn_version_can_save(client, sup, make_user):
    url = reverse("labels:size")
    client.force_login(sup)
    other = make_user("stock-supervisor-two", "supervisor")
    old_versions = ["0"]  # accepted alias for the never-saved default
    for revision in range(4):
        current = version_of(client.get(url))
        assert current == str(revision + 1)
        changes = {"width_mm": str(70 + revision), "height_mm": "30", "reason": "New stock"}
        if revision:
            for stale in old_versions:
                rejected = client.post(url, {**changes, "expected_revision": stale})
                assert rejected.status_code == 200
                assert SIZE_REVISION in rejected.context["form"].non_field_errors()
                row = LabelSettings.objects.get()
                assert row.revision == revision and row.width_mm == 70 + revision - 1
            assert AuditEvent.objects.filter(action="labels.size_set").count() == revision
        if revision % 2:
            saved = client.post(url, {**changes, "expected_revision": current})
            assert saved.status_code == 302
        else:
            update_label_size(actor=other, expected_revision=revision, **changes)
        old_versions.append(current)
    assert LabelSettings.objects.get().revision == 4
    assert AuditEvent.objects.filter(action="labels.size_set").count() == 4


@pytest.mark.parametrize("other_save", [False, True], ids=["unchanged", "changed"])
@pytest.mark.parametrize("legacy_zero", [False, True], ids=["drawn-version", "accepted-zero"])
def test_notice_predicts_result_of_submitting_recovered_default(
    client, sup, make_user, other_save, legacy_zero
):
    url = reverse("labels:size")
    client.force_login(sup)
    page = client.get(url)
    values = {"width_mm": "70", "height_mm": "30", "reason": "Synthetic label roll"}
    if legacy_zero:
        # A supported pre-round form posted zero. A missing reason redisplays the page on
        # this candidate. From here onward submit only controls served by this candidate.
        page = client.post(url, {**values, "expected_revision": "0", "reason": ""})
        assert page.status_code == 200 and "reason" in page.context["form"].errors
    typed = {
        **values,
        "expected_revision": version_of(page),
        "_vr_kept": KEPT_FIELD.search(page.content)[1].decode(),
    }
    past_the_limit(sup)
    stopped = client.post(url, typed, HTTP_REFERER=f"http://testserver{url}")
    assert stopped.status_code == 302 and stopped.url.startswith(reverse("account_login"))
    if other_save:
        other = make_user("second-label-keeper", "supervisor")
        update_label_size(
            actor=other, expected_revision=0, width_mm="80", height_mm="40", reason="Other stock"
        )
    login = client.post(stopped.url, {"login": sup.username, "password": PASSWORD})
    assert login.status_code == 302 and login.url == url
    returned = client.get(login.url)
    assert returned.context["kept"]["restored"]
    recovered = {key: str(returned.context["form"][key].value()) for key in values}
    assert recovered == values
    saved = client.post(url, {**recovered, "expected_revision": version_of(returned)})
    notice = returned.content.decode()
    state = returned.context["kept"]["changed"]
    explanation = (
        f"notice={state!r}, says version missing="
        f"{'kept without the version' in notice}, POST status={saved.status_code}"
    )
    assert LabelSettings.objects.get().revision == 1
    assert AuditEvent.objects.filter(action="labels.size_set").count() == 1
    if other_save:
        assert saved.status_code == 200
        assert SIZE_REVISION in saved.context["form"].non_field_errors()
        assert LabelSettings.objects.get().width_mm == 80
        assert "This record changed after you typed it" in notice, explanation
    else:
        assert saved.status_code == 302
        assert LabelSettings.objects.get().width_mm == 70
        assert "Check it before you send it." in notice, explanation


@pytest.fixture
def previous_size_view():
    """Load the actual preceding size form and view into memory from this checkout's Git objects."""
    root = Path(__file__).resolve().parents[1]
    modules = {}
    for name in ("forms", "views"):
        path = f"labels/{name}.py"
        source = subprocess.check_output(["git", "show", f"fb9ef04:{path}"], cwd=root)
        module = ModuleType(f"labels.round_one_{name}")
        module.__package__ = "labels"
        exec(compile(source, f"fb9ef04:{path}", "exec"), vars(module))
        modules[name] = module
    modules["views"].LabelSizeForm = modules["forms"].LabelSizeForm
    return modules["views"].label_size


def test_in_flight_form_for_an_unchanged_saved_size_can_still_save(
    client, sup, previous_size_view, monkeypatch
):
    original = update_label_size(
        actor=sup, expected_revision=0, width_mm="70", height_mm="30", reason="First stock"
    )
    assert original.revision == 1
    client.force_login(sup)
    url = reverse("labels:size")
    route = next(route for route in urls.urlpatterns if route.name == "size")
    with monkeypatch.context() as previous:
        previous.setattr(route, "callback", previous_size_view)
        old = client.get(url)
    assert old.status_code == 200
    response = client.post(
        url,
        {
            "width_mm": "80",
            "height_mm": "40",
            "reason": "Second stock",
            "expected_revision": version_of(old),
        },
    )
    assert response.status_code == 302, response.context["form"].non_field_errors()
    current = LabelSettings.objects.get()
    assert (current.revision, current.width_mm, current.height_mm) == (2, 80, 40)
    assert AuditEvent.objects.filter(action="labels.size_set").count() == 2


def test_stale_round_two_form_is_refused_if_previous_process_handles_post(
    client, sup, make_user, previous_size_view, monkeypatch
):
    # Applies only if the two author-round versions serve one database, or a page stays
    # open across a rollback. The checkout's Git objects supply both HTTP implementations.
    url = reverse("labels:size")
    client.force_login(sup)
    drawn = client.get(url)
    assert not LabelSettings.objects.exists()
    other = make_user("other-stock-keeper", "supervisor")
    update_label_size(
        actor=other,
        expected_revision=0,
        width_mm="80",
        height_mm="40",
        reason="First stock delivery",
    )
    route = next(route for route in urls.urlpatterns if route.name == "size")
    monkeypatch.setattr(route, "callback", previous_size_view)
    result = client.post(
        url,
        {
            "width_mm": "70",
            "height_mm": "30",
            "reason": "Earlier stock page",
            "expected_revision": version_of(drawn),
        },
    )
    row = LabelSettings.objects.get()
    events = list(
        AuditEvent.objects.filter(action="labels.size_set").values_list("reason", flat=True)
    )
    observed = (result.status_code, row.revision, row.width_mm, row.height_mm, events)
    assert observed == (
        200,
        1,
        80,
        40,
        ["First stock delivery"],
    ), (
        f"POST={result.status_code}, revision={row.revision}, "
        f"size={row.width_mm} × {row.height_mm}, audit={events}"
    )
    assert SIZE_REVISION in result.context["form"].non_field_errors()
