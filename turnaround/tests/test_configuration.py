"""Calendar and target writes through the staff boundary and directly against PostgreSQL."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import pytest
from django.contrib.auth.models import AnonymousUser, Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, connections, transaction

from accounts.models import User
from catalog.models import Section, Test
from clients.models import Client
from core.models import AuditEvent
from turnaround import services
from turnaround.models import MAX_BUSINESS_DAYS, Holiday, Target, WorkingWeek

pytestmark = pytest.mark.django_db
DAY = date(2025, 12, 31)


def account(name="calendar-supervisor", role="supervisor", **fields):
    user = User.objects.create_user(username=name, email=f"{name}@example.invalid", **fields)
    if role:
        user.groups.add(Group.objects.get_or_create(name=role)[0])
    return user


@pytest.fixture
def supervisor():
    return account()


@pytest.fixture
def lab_test():
    section = Section.objects.create(code="EXS", name="Example section")
    return Test.objects.create(code="EXT", name="Example test", section=section)


def week(actor, **kwargs):
    values = {"weekdays": (0, 1, 2, 3, 4, 5), "expected_revision": 0, "reason": "Saturday service"}
    return services.save_weekdays(actor=actor, **{**values, **kwargs})


def holiday(actor, **kwargs):
    values = {"day": DAY, "name": "Winter closure"}
    return services.save_holiday(actor=actor, **{**values, **kwargs})


def target(actor, **kwargs):
    values = {"test_code": "EXT", "business_days": 2, "expected_revision": 0}
    return services.save_target(actor=actor, **{**values, **kwargs})


def test_fresh_lab_and_first_change_keep_implicit_week_in_history(supervisor):
    default = services.working_week(supervisor)
    assert default.weekdays == (0, 1, 2, 3, 4)
    assert default.revision == 0
    assert not WorkingWeek.objects.exists() and not Holiday.objects.exists()
    week(supervisor, weekdays=iter([0, 1, 2, 3, 4, 5, 5]))
    event = AuditEvent.objects.get(action="turnaround.weekdays_changed")
    assert event.actor_id == supervisor.pk and event.reason == "Saturday service"
    assert event.before == {"weekdays": [0, 1, 2, 3, 4], "revision": 0}
    assert event.after == {"weekdays": [0, 1, 2, 3, 4, 5], "revision": 1}
    assert services.working_week(supervisor).weekdays == (0, 1, 2, 3, 4, 5)
    with pytest.raises(ValidationError, match="changed"):
        week(supervisor, weekdays=[6])


def test_holiday_correction_retirement_and_replacement_are_attributed(supervisor):
    row = holiday(supervisor, is_demo=True)
    corrected = holiday(
        supervisor,
        holiday_id=row.pk,
        expected_revision=1,
        name="Revised closure",
        reason="Updated winter schedule.",
    )
    retired = holiday(
        supervisor,
        holiday_id=row.pk,
        expected_revision=2,
        name=corrected.name,
        active=False,
        reason="Open this year.",
    )
    replacement = holiday(supervisor, name="Replacement closure")
    changes = list(AuditEvent.objects.filter(object_type="turnaround.holiday", object_id=row.pk))
    assert [event.actor_id for event in changes] == [supervisor.pk] * 3
    assert changes[0].after == changes[1].before
    assert changes[1].after == changes[2].before
    assert changes[1].before["name"] == "Winter closure"
    assert changes[2].after["is_demo"] and not changes[2].after["active"]
    assert retired.revision == 3 and replacement.pk != retired.pk


def test_correcting_date_rejects_another_active_holiday(supervisor):
    one = holiday(supervisor)
    another = holiday(supervisor, day=date(2026, 1, 2))
    with pytest.raises(ValidationError, match="already uses this date"):
        holiday(
            supervisor,
            holiday_id=another.pk,
            expected_revision=1,
            day=one.day,
            reason="Move the closure.",
        )
    another.refresh_from_db()
    assert another.day == date(2026, 1, 2) and another.revision == 1
    assert AuditEvent.objects.filter(object_type="turnaround.holiday").count() == 2


def test_missing_holiday_is_refused_without_writing(supervisor):
    with pytest.raises(ValidationError, match="Choose a holiday from the calendar"):
        holiday(supervisor, holiday_id=1, expected_revision=1, reason="Move the closure.")
    assert not Holiday.objects.exists()
    assert not AuditEvent.objects.filter(object_type="turnaround.holiday").exists()


@pytest.mark.parametrize(
    ("code", "message"),
    [
        (None, "Choose a catalog test"),
        (123, "Choose a catalog test"),
        (" ", "blank"),
        ("A\x00B", "Use capital letters"),
        ("NOT VALID", "Use capital letters"),
        ("_EXT", "Use capital letters"),
        ("A" * 21, "at most 20 characters"),
        ("éxt", "Use capital letters"),
        ("ABSENT", "Choose an existing catalog test"),
    ],
)
def test_invalid_or_unknown_target_code_has_a_field_error(supervisor, lab_test, code, message):
    with pytest.raises(ValidationError, match=message) as error:
        target(supervisor, test_code=code)
    assert set(error.value.message_dict) == {"test_code"}
    assert not Target.objects.exists()
    assert not AuditEvent.objects.filter(object_type="turnaround.target").exists()


def test_target_uses_the_catalog_key_after_unicode_uppercasing(supervisor, lab_test):
    test = Test.objects.create(code="MASS", name="Example mass test", section=lab_test.section)
    saved = target(supervisor, test_code=" maß ")
    assert Target.objects.get(test_id=test.code).pk == saved.pk
    event = AuditEvent.objects.get(action="turnaround.target_saved")
    assert event.after["test_code"] == test.code


def test_target_key_and_removed_value_in_history(supervisor, lab_test):
    original = target(supervisor, test_code=" ext ", business_days=0, is_demo=True)
    assert original.test_id == lab_test.code
    saved = target(supervisor, business_days=None, expected_revision=1, reason="Target withdrawn.")
    assert saved.revision == 2 and saved.business_days is None
    events = list(AuditEvent.objects.filter(object_type="turnaround.target"))
    assert events[0].after == events[1].before
    assert events[1].after == {
        "test_code": "EXT",
        "business_days": None,
        "revision": 2,
        "is_demo": True,
    }
    with pytest.raises(ValidationError, match="changed"):
        target(supervisor, business_days=4, expected_revision=1, reason="Outdated request.")


@pytest.mark.parametrize("save", [week, holiday, target])
def test_admin_may_save(save, lab_test):
    assert save(account(role="admin")).pk


@pytest.mark.parametrize(
    "role",
    ["technologist", "pathologist", "billing", "client_services", "none", "portal", "anonymous"],
)
def test_services_refuse_every_other_audience(role):
    if role == "anonymous":
        user = AnonymousUser()
    elif role == "portal":
        org = Client.objects.create(account_number="EXT", name="Example practice")
        user = account(role="supervisor", client=org)
    else:
        user = account(role=None if role == "none" else role)
    for save in [week, holiday, target]:
        with pytest.raises(PermissionDenied):
            save(user)
    assert not AuditEvent.objects.filter(object_type__startswith="turnaround.").exists()


@pytest.mark.parametrize(
    "save,kwargs",
    [
        (week, {"weekdays": []}),
        (week, {"weekdays": True}),
        (week, {"weekdays": ["0"]}),
        (week, {"weekdays": [True]}),
        (week, {"weekdays": [7]}),
        (week, {"expected_revision": False}),
        (holiday, {"day": datetime(2026, 1, 1)}),
        (holiday, {"active": "false"}),
        (holiday, {"holiday_id": True}),
        (holiday, {"is_demo": 1}),
        (holiday, {"name": "x" * 121}),
        (holiday, {"name": "\u2003\xa0"}),
        (holiday, {"name": "\x00"}),
        (target, {"business_days": True}),
        (target, {"business_days": 1.1}),
        (target, {"business_days": "2"}),
        (target, {"business_days": MAX_BUSINESS_DAYS + 1}),
        (target, {"business_days": -1}),
        (target, {"test_code": "ABSENT"}),
        (target, {"test_code": "T\x00"}),
        (target, {"is_demo": "yes"}),
        (week, {"reason": "\x00"}),
    ],
)
def test_malformed_input_is_a_validation_error(supervisor, lab_test, save, kwargs):
    with pytest.raises(ValidationError):
        save(supervisor, **kwargs)
    assert not AuditEvent.objects.filter(object_type__startswith="turnaround.").exists()


@pytest.mark.parametrize("save", [week, holiday, target])
def test_no_change_and_blank_reason_refuse_without_history(supervisor, lab_test, save):
    row = save(supervisor)
    values = {"expected_revision": 1, "reason": "Another request."}
    if save is holiday:
        values["holiday_id"] = row.pk
        values["name"] = "  Winter closure  "
    with pytest.raises(ValidationError, match="Change at least one detail"):
        save(supervisor, **values)
    with pytest.raises(ValidationError, match="reason is required"):
        save(supervisor, **{**values, "reason": "\xa0\u2003"})
    assert AuditEvent.objects.filter(object_type__startswith="turnaround.").count() == 1


@pytest.mark.parametrize("save", [week, holiday, target])
def test_audit_failure_rolls_back_the_setting(monkeypatch, supervisor, lab_test, save):
    def failure(**kwargs):
        raise RuntimeError("Synthetic audit refusal")

    monkeypatch.setattr(services, "record_event", failure)
    with pytest.raises(RuntimeError, match="audit refusal"):
        save(supervisor)
    assert not any(model.objects.exists() for model in (WorkingWeek, Holiday, Target))


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
@pytest.mark.django_db(transaction=True)
def test_services_refuse_old_transaction_snapshots(supervisor, lab_test, isolation):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        for save in (week, holiday, target):
            with pytest.raises(ValidationError, match="READ COMMITTED"):
                save(supervisor)
    assert not AuditEvent.objects.filter(object_type__startswith="turnaround.").exists()


def test_raw_writes_cannot_change_identity_delete_or_change_demonstration_marks(
    supervisor, lab_test
):
    rows = [week(supervisor), holiday(supervisor), target(supervisor)]
    for row in rows:
        qs = type(row).objects.filter(pk=row.pk)
        with pytest.raises(IntegrityError), transaction.atomic():
            qs.update(id=row.pk + 5)
        with pytest.raises(IntegrityError, match="settings are kept"), transaction.atomic():
            qs.delete()
        if hasattr(row, "is_demo"):
            with pytest.raises(IntegrityError, match="demonstration"), transaction.atomic():
                qs.update(is_demo=True)
    with pytest.raises(IntegrityError, match="stays with its test"), transaction.atomic():
        Target.objects.update(test_id="CHANGED")


def test_raw_values_obey_constraints_and_locale_independent_blank_name(supervisor, lab_test):
    week(supervisor)
    holiday(supervisor)
    target(supervisor)
    for mask in (0, 128):
        with pytest.raises(IntegrityError), transaction.atomic():
            WorkingWeek.objects.update(mask=mask)
    for name in ("", " ", "\xa0", "\u2003", "\x1c\u3000"):
        with pytest.raises(IntegrityError, match="valid_holiday"), transaction.atomic():
            Holiday.objects.update(name=name)
    with pytest.raises(IntegrityError, match="one_holiday"), transaction.atomic():
        Holiday.objects.create(day=DAY, name="Duplicate holiday")
    with pytest.raises(IntegrityError), transaction.atomic():
        Target.objects.update(business_days=-1)


def test_retired_test_can_have_a_staff_target_but_seed_leaves_it_alone(supervisor, lab_test):
    Test.objects.filter(pk=lab_test.pk).update(is_active=False)
    with pytest.raises(ValidationError, match="active test"):
        target(supervisor, is_demo=True)
    assert target(supervisor).test_id == lab_test.code


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["weekdays", "holiday", "target"])
def test_two_supervisors_saving_the_same_revision_commit_once(kind, supervisor, lab_test):
    other = account("other-calendar-supervisor")
    gate = threading.Barrier(2)
    row = holiday(supervisor) if kind == "holiday" else None

    def save(actor, number):
        try:
            gate.wait(timeout=20)
            if kind == "weekdays":
                week(actor, weekdays=[number])
            elif kind == "holiday":
                holiday(
                    actor,
                    holiday_id=row.pk,
                    expected_revision=1,
                    name=f"Closure {number}",
                    reason="Winter schedule.",
                )
            else:
                target(actor, business_days=number)
        except ValidationError as error:
            assert services.CHANGED in error.messages
            return False
        finally:
            connections.close_all()
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [pool.submit(save, sup, i) for i, sup in enumerate((supervisor, other), start=1)]
        assert sorted(f.result(timeout=30) for f in outcomes) == [False, True]
    expected = 2 if kind == "holiday" else 1
    assert AuditEvent.objects.filter(object_type__startswith="turnaround.").count() == expected


@pytest.mark.parametrize(
    "role", ["billing", "pathologist", "technologist", "client_services", "admin"]
)
def test_working_week_reads_the_default_for_every_staff_role(role):
    assert services.working_week(account(role=role)).weekdays == (0, 1, 2, 3, 4)


def test_working_week_refuses_portal_unauthenticated_and_roleless_users():
    org = Client.objects.create(name="Example practice")
    for user in (
        account("turnaround-client", role="supervisor", client=org),
        AnonymousUser(),
        account("turnaround-unassigned", role=None),
    ):
        with pytest.raises(PermissionDenied):
            services.working_week(user)


@pytest.mark.django_db(transaction=True)
def test_concurrent_configuration_changes_preserve_each_audited_revision(supervisor, lab_test):
    """Three bursts of ordinary calendar and target changes from four independent sessions."""
    holiday(supervisor)
    target(supervisor)
    editors = [account(f"turnaround-editor-{i}") for i in range(4)]
    for burst in range(3):
        gate = threading.Barrier(len(editors))

        def worker(index, editor, sequence, start):
            try:
                start.wait(timeout=20)
                saved = 0
                for attempt in range(24):
                    kind = (index + attempt) % 3
                    try:
                        if kind == 0:
                            current = services.working_week(editor)
                            week(
                                editor,
                                weekdays=[(index + attempt + sequence) % 7],
                                expected_revision=current.revision,
                            )
                        elif kind == 1:
                            current = Holiday.objects.get()
                            holiday(
                                editor,
                                holiday_id=current.pk,
                                expected_revision=current.revision,
                                name=f"Winter closure {sequence}-{index}-{attempt}",
                                reason="Updated closure calendar",
                            )
                        else:
                            current = Target.objects.get()
                            target(
                                editor,
                                business_days=index + attempt + sequence,
                                expected_revision=current.revision,
                                reason="Updated schedule.",
                            )
                    except ValidationError as error:
                        assert error.messages in ([services.CHANGED], [services.NO_CHANGE])
                    else:
                        saved += 1
                return saved
            finally:
                connections.close_all()

        before = AuditEvent.objects.filter(object_type__startswith="turnaround.").count()
        with ThreadPoolExecutor(max_workers=len(editors)) as pool:
            writes = [pool.submit(worker, n, actor, burst, gate) for n, actor in enumerate(editors)]
            committed = sum(future.result(timeout=120) for future in writes)
        events = AuditEvent.objects.filter(object_type__startswith="turnaround.")
        assert committed and events.count() == before + committed
        for current in (
            services.working_week(supervisor),
            Holiday.objects.get(),
            Target.objects.get(),
        ):
            assert events.filter(object_type=current._meta.label_lower).count() == current.revision
