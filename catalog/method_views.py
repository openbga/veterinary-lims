"""Staff pages of the method register: the register, a method's page with its evidence, corrections,
the test revisions that name it and its history, and the forms that record, change, correct,
approve and retire a method and add and withdraw its evidence.

Every staff role reads; the catalog's keepers (KEEPER_ROLES) record and change, and a supervisor or
pathologist who is not one of the method's authors approves (catalog.methods.APPROVER_ROLES). The
views hide what a reader cannot do; catalog.methods decides again on what it locks, and its refusal
(a ValidationError, a PermissionDenied, or a deadlock PostgreSQL still raises) is shown on the form
with what was typed kept.

Each page is drawn from one reading (core.concurrency.one_reading): what it shows, the revision a
form posts back and the approval page's claim of the approved method it replaces come from the
same snapshot, and typing given back after a session limit (accounts.kept) is taken in it. A save
runs before that reading, in its own transaction at READ COMMITTED, as the services require.

Approval records the laboratory's own decision that a method may be used for the test. Nothing
here says or implies that it makes the laboratory accredited, compliant or validated. A method the
demonstration seed invented is marked "Demonstration value" wherever it is shown."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.db.models import F, Q, Window
from django.db.models.functions import RowNumber
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from accounts.roles import has_role, require_role, require_staff
from attachments.models import Attachment
from attachments.selectors import prefetch_files
from attachments.services import may_withdraw, withdraw_attachment
from core.concurrency import one_reading, reading_account
from core.ids import whole_number
from core.lab_profile_views import menu_reading
from core.lists import list_response, return_list_params
from core.models import AuditEvent

from . import methods
from .contention import CONTENTION
from .intervals import today
from .method_files import LABEL as EVIDENCE_LABEL
from .method_forms import (
    EvidenceForm,
    EvidenceWithdrawForm,
    FileWithdrawForm,
    MethodApproveForm,
    MethodCorrectForm,
    MethodCreateForm,
    MethodEditForm,
    MethodFilter,
    MethodRetireForm,
    replaces_value,
)
from .method_models import Method, MethodEvidence, MethodStatus
from .models import Test, TestRevision
from .permissions import KEEPER_ROLES, require_catalog_keeper
from .revisions import CHANGED_MEANWHILE
from .templatetags.method_time import instant

DEMO = "Demonstration value"
DEMO_NOTICE = (
    "Demonstration value: this method was invented for the public demonstration. It does not "
    "describe how any laboratory performs the test."
)
APPROVAL_MEANING = (
    "Approval records the laboratory's own decision that this method may be used for the test. "
    "It does not make the laboratory accredited, compliant or validated."
)
AUTHOR_NOTE = (
    "You recorded or changed this method or its evidence; another supervisor or pathologist "
    "approves it."
)
NEEDS_EVIDENCE_NOTE = (
    "Approval needs at least one evidence record that is not withdrawn. A supervisor adds it."
)
APPROVED_ALREADY = "This method is approved already."
COLUMNS = {
    "test": "register_place",
    "status": "status",
    "approved_on": "approval_place",
}
LABELS = {"name": "Name", "procedure_ref": "Procedure document", "summary": "Principle and scope"}


def demo_suffix(method):
    """What a message about `method` ends with: the demonstration mark, when it is one."""
    return f" ({DEMO})" if method.is_demo else ""


def display_name(user):
    return (user.get_full_name() or user.get_username()) if user else ""


def ordering_note(test, test_methods):
    """Why `test` cannot be ordered today, from its methods and its current revision as the page
    read them, or "" when it can: catalog.methods.answer, the decision orderable() makes again
    under lock when an order is made, so the page says what an order would be told."""
    revision_method = (
        TestRevision.objects.filter(pk=test.current_revision_id)
        .values_list("method_id", flat=True)
        .first()
        if test.current_revision_id is not None
        else None
    )
    return methods.answer(test, test_methods, revision_method, today()).reason


def test_method_context(test, roles):
    """The test page's Method section, read in the test page's reading: the test's methods, newest
    first, its approved method, the reason it cannot be ordered when it has none, and whether
    Record a method is offered (keepers, while no method of the test is in development)."""
    test_methods = list(
        test.methods.select_related("approved_by")
        .only(*methods.DECISION_FIELDS, "procedure_ref", "is_demo", "approved_by")
        .order_by("-version")
    )
    developing = next((m for m in test_methods if m.status == MethodStatus.DEVELOPMENT), None)
    return {
        "test_methods": test_methods,
        "approved_method": next(
            (m for m in test_methods if m.status == MethodStatus.APPROVED), None
        ),
        "developing_method": developing,
        "ordering_note": ordering_note(test, test_methods),
        "can_record_method": bool(roles["user_roles"].intersection(KEEPER_ROLES))
        and developing is None,
        "method_demo_label": DEMO,
    }


def _require_approver(user):
    require_role(user, *methods.APPROVER_ROLES)


def _may_post_or_draw(request, check, account=None, method_pk=None, stale=None):
    """Who may open a change page: whoever `check` lets make the change. A form posted against an
    earlier state (the revision of its method `method_pk`, or what `stale()` says) is shown again to
    anyone who may still read the register, with what was typed and why it cannot be saved
    (docs/architecture.md); nothing is written, the service refusing a person who may no longer
    make the change. `account` is the reading of the page's snapshot, or the request's account."""
    account = request.user if account is None else account
    try:
        check(account)
    except PermissionDenied, Http404:
        if request.method != "POST":
            raise
        require_staff(account)
        if not (
            (method_pk is not None and _revision_stale(request, method_pk))
            or (stale is not None and stale())
        ):
            raise


def _revision_stale(request, method_pk):
    posted = whole_number(str(request.POST.get("expected_revision", "")))
    current = Method.objects.filter(pk=method_pk).values_list("revision", flat=True).first()
    return posted is not None and current is not None and posted != current


def _approval_stale(request, method_pk):
    """An approval posted against a test or prior approval that has changed."""
    current = (
        Method.objects.filter(pk=method_pk)
        .values("test_id", "test__revision", "test__current_revision__number")
        .first()
    )
    if current is None:
        return False
    shown = whole_number(str(request.POST.get("test_revision_shown", "")))
    frozen = whole_number(str(request.POST.get("frozen_revision_shown", "")))
    if (shown is not None and shown != current["test__revision"]) or (
        frozen is not None and frozen != (current["test__current_revision__number"] or 0)
    ):
        return True
    replaces = (
        Method.objects.filter(test_id=current["test_id"], status=MethodStatus.APPROVED)
        .exclude(pk=method_pk)
        .first()
    )
    return request.POST.get("replaces_shown") != replaces_value(replaces)


def _copy_stale(request, test_pk):
    """A new method posted as filled in from a method of the test that has changed, or is no
    longer the newest; or posted as the test's first method when it has one now."""
    source = whole_number(str(request.POST.get("copied_from", "")))
    revision = whole_number(str(request.POST.get("copied_revision", "")))
    newest = (
        Method.objects.filter(test_id=test_pk).order_by("-version").values("pk", "revision").first()
    )
    if source is None:  # drawn for a test with no method: stale once one has been recorded
        return newest is not None
    return newest is None or (newest["pk"], newest["revision"]) != (source, revision)


def _require_withdrawer(user):
    require_staff(user)
    if not may_withdraw(user):
        raise Http404("No such file.")


def _errors(form, exc):
    """The service's refusal on the form, field by field where it names a field."""
    if isinstance(exc, PermissionDenied):
        form.add_error(None, str(exc) or "Your role does not permit this action.")
    elif hasattr(exc, "error_dict"):
        for name, errors in exc.error_dict.items():
            form.add_error(name if name in form.fields else None, errors)
    else:
        form.add_error(None, exc)


def _save(form, change):
    """Run `change` (a call of a catalog.methods service) and put its refusal on `form`: True when
    it saved."""
    try:
        change()
    except (ValidationError, PermissionDenied) as exc:
        _errors(form, exc)
    except DatabaseError as exc:
        _answer_contention(form, exc)
    else:
        return True
    return False


# The register's pages answer a lock timeout (lock_not_available) as they do a deadlock or a
# serialization failure: the change was not saved, what was typed is kept, save again.
REGISTER_CONTENTION = CONTENTION | {"55P03"}


def _answer_contention(form, exc):
    if getattr(exc.__cause__, "sqlstate", None) not in REGISTER_CONTENTION:
        raise exc
    form.add_error(None, CHANGED_MEANWHILE)


def _say_stale(form, method):
    """A refused form drawn from an earlier revision of the method than the one now read: say so
    first, once."""
    if not form.is_bound:
        return
    field = form.fields["expected_revision"]
    try:
        posted = field.clean(form.data.get("expected_revision"))
    except ValidationError:
        posted = None
    if posted is not None and posted != method.revision:
        if methods.METHOD_CHANGED not in form.non_field_errors():
            form.add_error(None, methods.METHOD_CHANGED)


def _method(pk):
    return get_object_or_404(
        Method.objects.select_related("test", "created_by", "approved_by", "retired_by"), pk=pk
    )


def _crumbs(method, current):
    record_url = reverse("catalog:method-detail", kwargs={"pk": method.pk})
    return [
        ("Method register", reverse("catalog:method-list")),
        (f"{method.test.name} · {method.label}", record_url),
        (current, None),
    ], record_url


# The register ------------------------------------------------------------------------------------


def _refine(queryset, cleaned):
    if cleaned.get("status"):
        queryset = queryset.filter(status=cleaned["status"])
    return queryset


@login_required
def method_list(request):
    require_staff(request.user)
    # Every method of every test: by test name, each test's newest method first.
    # The grid reverses its selected column for descending order. Keep entries without
    # an approval date last in both directions and use the record id to break ties.
    newest_first = request.GET.get("sort") == "-approved_on"
    by_date = (
        F("approved_on").asc(nulls_first=True)
        if newest_first
        else F("approved_on").asc(nulls_last=True)
    )
    queryset = Method.objects.select_related("test", "approved_by").alias(
        register_place=Window(
            RowNumber(),
            order_by=[F("test__name").asc(), F("test_id").asc(), F("version").desc()],
        ),
        approval_place=Window(RowNumber(), order_by=[by_date, F("pk").asc()]),
    )
    return list_response(
        request,
        queryset=queryset,
        columns=COLUMNS,
        default_sort="test",
        form_class=MethodFilter,
        search_fields=("test__code", "test__name"),
        filter_fields={},
        template="catalog/method_list.html",
        title="Method register",
        placeholder="Test code or name",
        inline=("status",),
        extra={"demo_label": DEMO},
        refine=_refine,
    )


# A method ----------------------------------------------------------------------------------------


def _history(method, evidence):
    events = list(
        AuditEvent.objects.filter(
            Q(object_type=Method._meta.label_lower, object_id=str(method.pk))
            | Q(
                object_type=MethodEvidence._meta.label_lower,
                object_id__in=[str(item.pk) for item in evidence],
            )
        )
        .select_related("actor")
        .order_by("occurred_at", "pk")
    )
    entries = []
    for event in events:
        before, after = event.before or {}, event.after or {}
        changes = []
        if event.action in ("method.updated", "method.corrected"):
            changes = [
                (label, before.get(name) or "Not recorded", after.get(name) or "Not recorded")
                for name, label in LABELS.items()
                if name in after and before.get(name) != after.get(name)
            ]
        made = after.get("test_revision")
        title = {
            "method.recorded": "Method recorded",
            "method.updated": "Method changed",
            "method.corrected": "Method corrected",
            "method.approved": "Method approved" + (f" (test revision {made})" if made else ""),
            "method.retired": "Method retired",
            "methodevidence.recorded": f"Evidence recorded: {after.get('title', '')}",
            "methodevidence.withdrawn": f"Evidence withdrawn: {after.get('title', '')}",
        }.get(event.action, event.action)
        entries.append(
            {
                "title": title,
                "action": event.action,
                "at": event.occurred_at,
                "at_text": instant(event.occurred_at),
                "actor": event.actor,
                "reason": event.reason,
                "changes": changes,
            }
        )
    return entries


def _corrections(method):
    out = []
    for correction in method.corrections.select_related("corrected_by").order_by("revision"):
        out.append(
            {
                "correction": correction,
                "changes": [
                    (
                        LABELS.get(name, name),
                        correction.before.get(name) or "Not recorded",
                        value or "Not recorded",
                    )
                    for name, value in correction.after.items()
                ],
            }
        )
    return out


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def method_detail(request, pk):
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        roles = menu_reading(request, reader)
        method = _method(pk)
        evidence = list(
            method.evidence.select_related("recorded_by", "withdrawn_by").order_by(
                "-completed_on", "-pk"
            )
        )
        prefetch_files(evidence)
        keeper = bool(roles["user_roles"].intersection(KEEPER_ROLES))
        approver = bool(roles["user_roles"].intersection(methods.APPROVER_ROLES))
        development = method.status == MethodStatus.DEVELOPMENT
        may_approve = development and approver and reader.pk not in methods.authors(method)
        has_evidence = any(not item.is_withdrawn for item in evidence)
        context = {
            "page_title": f"{method.test.name} · {method.label}",
            "list_url": reverse(
                "catalog:method-list", query=return_list_params(request, MethodFilter)
            ),
            "method": method,
            "evidence": evidence,
            "corrections": _corrections(method),
            "test_revisions": list(
                method.test_revisions.select_related("created_by").order_by("-number")
            ),
            "approved_by_name": display_name(method.approved_by),
            "retired_by_name": display_name(method.retired_by),
            "can_edit": keeper and development,
            "can_correct": keeper and method.status == MethodStatus.APPROVED,
            "can_add_evidence": keeper and method.status != MethodStatus.RETIRED,
            "can_withdraw_evidence": keeper and development,
            "can_retire": keeper and method.status != MethodStatus.RETIRED,
            "can_approve": may_approve and has_evidence,
            "author_note": AUTHOR_NOTE if development and approver and not may_approve else "",
            "evidence_note": NEEDS_EVIDENCE_NOTE if may_approve and not has_evidence else "",
            "approval_meaning": APPROVAL_MEANING,
            "demo_notice": DEMO_NOTICE,
            "demo_label": DEMO,
            # A supervisor withdraws a file with a reason at any status (the attachments app's
            # rule): the file stays listed and stored, labelled withdrawn.
            "file_withdraw_route": "catalog:method-file-withdraw",
            "history": _history(method, evidence),
            **roles,
        }
        return render(request, "catalog/method_detail.html", context)


# Recording and changing a method -----------------------------------------------------------------


def _form_page(request, template, context):
    """Render a form page inside the current reading, so typing given back after a session limit
    is taken in the same transaction as the page is drawn (accounts.kept)."""
    return render(request, template, {"demo_label": DEMO, "demo_notice": DEMO_NOTICE, **context})


@transaction.non_atomic_requests
@login_required
def method_create(request, pk):
    _may_post_or_draw(request, require_catalog_keeper, stale=lambda: _copy_stale(request, pk))
    test = get_object_or_404(Test, pk=pk)
    form = None
    if request.method == "POST":
        newest_id = test.methods.order_by("-version").values_list("pk", flat=True).first()
        # The page this form came from was filled in from the test's newest method, if it had one.
        form = MethodCreateForm(request.POST, initial={"copied_from": newest_id})
        if form.is_valid():
            saved = {}

            data = dict(form.cleaned_data)
            source, revision = data.pop("copied_from"), data.pop("copied_revision")
            data.pop("copied_claim", None)

            def change():
                saved["method"] = methods.record_method(
                    actor=request.user,
                    test_id=test.pk,
                    copied_from=(source, revision) if source else None,
                    **data,
                )

            if _save(form, change):
                method = saved["method"]
                messages.success(
                    request,
                    f"{method.label} recorded in development. Add its evidence; another "
                    "supervisor or a pathologist approves it.",
                )
                return redirect("catalog:method-detail", pk=method.pk)
    with one_reading():
        reader = reading_account(request)
        _may_post_or_draw(
            request, require_catalog_keeper, reader, stale=lambda: _copy_stale(request, pk)
        )
        test = get_object_or_404(Test, pk=pk)
        test_methods = list(test.methods.order_by("-version"))
        newest = test_methods[0] if test_methods else None
        developing = next((m for m in test_methods if m.status == MethodStatus.DEVELOPMENT), None)
        if form is not None and form.kept_claim:
            # What this drawing claims, for typing kept after a session limit: as posted.
            form.initial["copied_claim"] = (
                f"{form.data.get('copied_from', '')}:{form.data.get('copied_revision', '')}"
            )
        if form is None:
            initial = (
                {
                    "name": newest.name,
                    "procedure_ref": newest.procedure_ref,
                    "summary": newest.summary,
                    "copied_from": newest.pk,
                    "copied_revision": newest.revision,
                }
                if newest
                else {}
            )
            form = MethodCreateForm(initial=initial)
        test_url = reverse("catalog:test-detail", kwargs={"pk": test.pk})
        return _form_page(
            request,
            "catalog/method_form.html",
            {
                "page_title": "Record a method",
                "submit_label": "Record method",
                "form": form,
                "test": test,
                "newest": newest,
                "developing": developing,
                "blocked": methods.ALREADY_DEVELOPING.format(version=developing.version)
                if developing
                else "",
                "keep": "method-new",
                "keep_id": test.pk,
                "crumbs": [
                    ("Tests", reverse("catalog:test-list")),
                    (test.name, test_url),
                    ("Record a method", None),
                ],
                "cancel_url": test_url,
                "mode": "new",
            },
        )


def _change_page(request, pk, *, form_class, mode):
    """Edit (in development) and Correct (approved): the same fields, a required reason, the
    method's revision posted back."""
    _may_post_or_draw(request, require_catalog_keeper, None, method_pk=pk)
    get_object_or_404(Method.objects.only("pk"), pk=pk)
    service = methods.update_method if mode == "edit" else methods.correct_method
    form = None
    if request.method == "POST":
        form = form_class(request.POST)
        if form.is_valid():
            data = form.cleaned_data

            def change():
                service(actor=request.user, method_id=pk, **data)

            if _save(form, change):
                messages.success(
                    request,
                    "Changes recorded with their reason."
                    if mode == "edit"
                    else "Correction recorded with its reason. The values before it are kept.",
                )
                return redirect("catalog:method-detail", pk=pk)
    with one_reading():
        reader = reading_account(request)
        _may_post_or_draw(request, require_catalog_keeper, reader, method_pk=pk)
        method = _method(pk)
        if form is None:
            form = form_class(
                initial={
                    "name": method.name,
                    "procedure_ref": method.procedure_ref,
                    "summary": method.summary,
                    "expected_revision": method.revision,
                }
            )
        else:
            _say_stale(form, method)
        title = f"Edit {method.label}" if mode == "edit" else "Correct method"
        crumbs, record_url = _crumbs(method, "Edit" if mode == "edit" else "Correct method")
        if mode == "edit":
            blocked = (
                ""
                if method.status == MethodStatus.DEVELOPMENT
                else (methods.RETIRED_KEPT if method.is_retired else methods.DEVELOPMENT_ONLY)
            )
        else:
            blocked = (
                ""
                if method.status == MethodStatus.APPROVED
                else (methods.RETIRED_KEPT if method.is_retired else methods.NOT_APPROVED)
            )
        return _form_page(
            request,
            "catalog/method_form.html",
            {
                "page_title": title,
                "submit_label": "Save changes" if mode == "edit" else "Correct method",
                "form": form,
                "method": method,
                "test": method.test,
                "blocked": blocked,
                "keep": f"method-{mode}",
                "keep_id": method.pk,
                "crumbs": crumbs,
                "cancel_url": record_url,
                "mode": mode,
            },
        )


@transaction.non_atomic_requests
@login_required
def method_edit(request, pk):
    return _change_page(request, pk, form_class=MethodEditForm, mode="edit")


@transaction.non_atomic_requests
@login_required
def method_correct(request, pk):
    return _change_page(request, pk, form_class=MethodCorrectForm, mode="correct")


# Evidence ----------------------------------------------------------------------------------------


@transaction.non_atomic_requests
@login_required
def evidence_create(request, pk):
    _may_post_or_draw(request, require_catalog_keeper, None, method_pk=pk)
    get_object_or_404(Method.objects.only("pk"), pk=pk)
    form = None
    if request.method == "POST":
        form = EvidenceForm(request.POST, request.FILES)
        if form.is_valid():
            data = form.cleaned_data

            def change():
                methods.record_evidence(actor=request.user, method_id=pk, **data)

            if _save(form, change):
                count = len(data["files"])
                messages.success(
                    request,
                    "Evidence recorded"
                    + (f" with {count} file{'s' if count != 1 else ''}." if count else "."),
                )
                return redirect("catalog:method-detail", pk=pk)
    with one_reading():
        reader = reading_account(request)
        _may_post_or_draw(request, require_catalog_keeper, reader, method_pk=pk)
        method = _method(pk)
        if form is None:
            form = EvidenceForm(initial={"expected_revision": method.revision})
        else:
            _say_stale(form, method)
        crumbs, record_url = _crumbs(method, "Add evidence")
        return _form_page(
            request,
            "catalog/evidence_form.html",
            {
                "page_title": "Add evidence",
                "submit_label": "Add evidence",
                "form": form,
                "method": method,
                "blocked": methods.RETIRED_KEPT if method.is_retired else "",
                "keep": "method-evidence-new",
                "keep_id": method.pk,
                "crumbs": crumbs,
                "cancel_url": record_url,
            },
        )


@transaction.non_atomic_requests
@login_required
def evidence_withdraw(request, pk, evidence_pk):
    _may_post_or_draw(request, require_catalog_keeper, None, method_pk=pk)
    get_object_or_404(MethodEvidence.objects.only("pk"), pk=evidence_pk, method_id=pk)
    form = None
    if request.method == "POST":
        form = EvidenceWithdrawForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data

            def change():
                methods.withdraw_evidence(actor=request.user, evidence_id=evidence_pk, **data)

            if _save(form, change):
                messages.success(request, "Evidence withdrawn. It stays listed with its reason.")
                return redirect("catalog:method-detail", pk=pk)
    with one_reading():
        reader = reading_account(request)
        _may_post_or_draw(request, require_catalog_keeper, reader, method_pk=pk)
        method = _method(pk)
        evidence = get_object_or_404(MethodEvidence, pk=evidence_pk, method_id=pk)
        if form is None:
            form = EvidenceWithdrawForm(initial={"expected_revision": method.revision})
        else:
            _say_stale(form, method)
        if method.status != MethodStatus.DEVELOPMENT:
            blocked = (
                methods.RETIRED_KEPT
                if method.is_retired
                else "The evidence of an approved method is kept as it was approved."
            )
        else:
            blocked = methods.EVIDENCE_WITHDRAWN if evidence.is_withdrawn else ""
        crumbs, record_url = _crumbs(method, "Withdraw evidence")
        return _form_page(
            request,
            "catalog/method_action.html",
            {
                "page_title": "Withdraw evidence",
                "submit_label": "Withdraw evidence",
                "destructive": True,
                "form": form,
                "method": method,
                "evidence_item": evidence,
                "blocked": blocked,
                "intro": "The evidence record stays listed on the method, marked withdrawn with "
                "your reason, and keeps its files. A method is approved only with at least one "
                "evidence record that is not withdrawn.",
                "keep": "method-evidence-withdraw",
                "keep_id": evidence.pk,
                "crumbs": crumbs,
                "cancel_url": record_url,
            },
        )


# Approval and retirement -------------------------------------------------------------------------


@transaction.non_atomic_requests
@login_required
def method_approve(request, pk):
    """The confirmation page: the method, its current evidence and the approved method it will
    replace, if any. Its claim of the method it replaces (replaces_shown: id and revision) is
    computed from the very objects the page draws, in the same reading. The note typed is kept
    after a session limit with the original method and test revisions and prior approval.
    A refused save shows the test and prior approval as they stand for review."""
    _may_post_or_draw(
        request, _require_approver, None, method_pk=pk, stale=lambda: _approval_stale(request, pk)
    )
    get_object_or_404(Method.objects.only("pk"), pk=pk)
    form = None
    if request.method == "POST":
        form = MethodApproveForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            saved = {}

            claim = data.pop("replaces_shown")
            data.pop("approval_claim", None)

            def change():
                saved["method"] = methods.approve_method(
                    actor=request.user,
                    method_id=pk,
                    replaces_shown=claim[0] if claim else None,
                    replaces_revision=claim[1] if claim else None,
                    **data,
                )

            if _save(form, change):
                method = saved["method"]
                made = method.revision_made
                messages.success(
                    request,
                    f"{method.label} approved for {method.test.name}{demo_suffix(method)}."
                    + (f" Test revision {made.number} names it." if made else ""),
                )
                return redirect("catalog:method-detail", pk=pk)
    with one_reading():
        reader = reading_account(request)
        _may_post_or_draw(
            request,
            _require_approver,
            reader,
            method_pk=pk,
            stale=lambda: _approval_stale(request, pk),
        )
        method = _method(pk)
        test = method.test
        replaces = (
            Method.objects.filter(test_id=method.test_id, status=MethodStatus.APPROVED)
            .exclude(pk=method.pk)
            .select_related("approved_by")
            .first()
        )
        claim = replaces_value(replaces)
        if form is None:
            form = MethodApproveForm(initial={"expected_revision": method.revision})
        else:
            _say_stale(form, method)
            if form.data.get("test_revision_shown") != str(test.revision) or form.data.get(
                "frozen_revision_shown"
            ) != str(test.current_revision_number):
                if methods.APPROVAL_TEST_CHANGED not in form.non_field_errors():
                    form.add_error(None, methods.APPROVAL_TEST_CHANGED)
            if form.data.get("replaces_shown") != claim:
                if methods.APPROVED_ELSEWHERE not in form.non_field_errors():
                    form.add_error(None, methods.APPROVED_ELSEWHERE)
        form.show_decision(test, claim)
        evidence = list(
            methods.current_evidence(method)
            .select_related("recorded_by")
            .order_by("-completed_on", "-pk")
        )
        prefetch_files(evidence)
        development = method.status == MethodStatus.DEVELOPMENT
        author = development and reader.pk in methods.authors(method)
        if not development:
            blocked = (
                methods.RETIRED_KEPT if method.is_retired else "This method is approved already."
            )
        elif form.is_bound and not has_role(reader, *methods.APPROVER_ROLES):
            blocked = "Your role does not permit method approval."
        elif author:
            blocked = AUTHOR_NOTE
        elif not evidence:
            blocked = methods.NEEDS_EVIDENCE
        else:
            blocked = ""
        crumbs, record_url = _crumbs(method, "Approve method")
        return _form_page(
            request,
            "catalog/method_approve.html",
            {
                "page_title": "Approve method",
                "submit_label": "Approve method",
                "form": form,
                "method": method,
                "evidence": evidence,
                "replaces": replaces,
                "replaces_approved_by": display_name(replaces.approved_by) if replaces else "",
                "blocked": blocked,
                "approval_meaning": APPROVAL_MEANING,
                "keep": "method-approve",
                "keep_id": method.pk,
                "crumbs": crumbs,
                "cancel_url": record_url,
            },
        )


@transaction.non_atomic_requests
@login_required
def method_retire(request, pk):
    _may_post_or_draw(request, require_catalog_keeper, None, method_pk=pk)
    get_object_or_404(Method.objects.only("pk"), pk=pk)
    form = None
    if request.method == "POST":
        form = MethodRetireForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            saved = {}

            def change():
                saved["method"] = methods.retire_method(actor=request.user, method_id=pk, **data)

            if _save(form, change):
                method = saved["method"]
                messages.success(
                    request,
                    f"{method.label} retired{demo_suffix(method)}. Its record, evidence and files "
                    "are kept.",
                )
                return redirect("catalog:method-detail", pk=pk)
    with one_reading():
        reader = reading_account(request)
        _may_post_or_draw(request, require_catalog_keeper, reader, method_pk=pk)
        method = _method(pk)
        if form is None:
            form = MethodRetireForm(initial={"expected_revision": method.revision})
        else:
            _say_stale(form, method)
        intro = (
            "The method's record, its evidence and their files are kept, with the test revisions "
            "that name it. A retired method never changes again."
        )
        if method.status == MethodStatus.APPROVED:
            intro += (
                f" This is the approved method of {method.test.name}: once it is retired, the test "
                "cannot be ordered until another method is approved."
            )
        crumbs, record_url = _crumbs(method, "Retire method")
        return _form_page(
            request,
            "catalog/method_action.html",
            {
                "page_title": "Retire method",
                "submit_label": "Retire method",
                "destructive": True,
                "form": form,
                "method": method,
                "blocked": methods.RETIRED_KEPT if method.is_retired else "",
                "intro": intro,
                "keep": "method-retire",
                "keep_id": method.pk,
                "crumbs": crumbs,
                "cancel_url": record_url,
            },
        )


# Files -------------------------------------------------------------------------------------------


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
def file_withdraw(request, file_pk):
    """Withdraw a file of a method's evidence, at any status of the method, with a reason, through
    the attachments app's service. The file stays listed and stored. A file of another kind of
    record is not found here; a refusal (withdrawn meanwhile, a lock contention) keeps the
    reason."""

    def withdrawn_since():
        return Attachment.objects.filter(pk=file_pk, withdrawn_at__isnull=False).exists()

    _may_post_or_draw(request, _require_withdrawer, stale=withdrawn_since)
    if not Attachment.objects.filter(pk=file_pk, owner_type=EVIDENCE_LABEL).exists():
        raise Http404("No such file.")
    form = None
    if request.method == "POST":
        form = FileWithdrawForm(request.POST)
        if form.is_valid():

            def change():
                withdraw_attachment(actor=request.user, attachment_id=file_pk, **form.cleaned_data)

            try:
                saved = _save(form, change)
            except ObjectDoesNotExist as error:  # left the account's reach while it waited
                raise Http404("No such file.") from error
            if saved:
                messages.success(
                    request,
                    "File withdrawn. It stays listed with its evidence; only Laboratory "
                    "supervisors and Administrators can still download it.",
                )
                method_id = (
                    MethodEvidence.objects.filter(
                        pk=Attachment.objects.values_list("owner_id", flat=True).get(pk=file_pk)
                    )
                    .values_list("method_id", flat=True)
                    .get()
                )
                return redirect("catalog:method-detail", pk=method_id)
    with one_reading():
        reader = reading_account(request)
        _may_post_or_draw(request, _require_withdrawer, reader, stale=withdrawn_since)
        attachment = get_object_or_404(Attachment, pk=file_pk, owner_type=EVIDENCE_LABEL)
        evidence = get_object_or_404(
            MethodEvidence.objects.select_related("method__test"), pk=int(attachment.owner_id)
        )
        method = evidence.method
        if form is None:
            form = FileWithdrawForm()
        crumbs, record_url = _crumbs(method, "Withdraw file")
        return _form_page(
            request,
            "catalog/method_action.html",
            {
                "page_title": "Withdraw file",
                "submit_label": "Withdraw file",
                "destructive": True,
                "form": form,
                "method": method,
                "evidence_item": evidence,
                "file_name": attachment.original_name,
                "blocked": "This file was already withdrawn." if attachment.withdrawn_at else "",
                "intro": (
                    f"The file {attachment.original_name} stays listed with its evidence and "
                    "stored, labelled withdrawn; only Laboratory supervisors and Administrators "
                    "can still download it. Portal accounts never reach a method's evidence files. "
                    "Withdrawing a file does not withdraw its evidence record."
                ),
                "keep": "method-file-withdraw",
                "keep_id": attachment.pk,
                "crumbs": crumbs,
                "cancel_url": record_url,
            },
        )
