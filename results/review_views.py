"""Staff pages of independent review: the review queue, an order's review page, and the orders
returned to their entrants.

The queue and the review page are for holders of the capability Can review and release results
with a staff role (results.permissions.require_reviewer); every staff role reads the returned
orders, which entrants work from. results.reviews decides again, under lock, on the account as it
holds it.

Each page draws from one reading (core.concurrency.one_reading): the account and its roles, what
the page shows, the order's revision it carries and the claim of the accession, specimen and
comment it shows come from the same snapshot (rule 30). A refused decision is drawn again from a
new reading with the decision and reason kept and the current revision and claim; what changed
since the page was drawn (the order changed or reviewed by another person, the accession, specimen
or comment corrected, the reader now an author of a value) is said from that final reading only:
the refusal's own account of these, read a moment earlier, is left out (from_reading).
"""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import OperationalError, transaction
from django.db.models import F, Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext, pgettext
from django.views.decorators.debug import sensitive_post_parameters

from accessions.order_selectors import Row
from accessions.specimens import is_conflict
from accounts import confirmation
from accounts.roles import ROLES, require_staff
from authorizations.permissions import require_evidence
from core.concurrency import one_reading, reading_account
from core.ids import whole_number
from core.lab_profile_views import menu_reading
from core.lists import ListQuery, list_response
from core.panels import page_panels
from core.templatetags.interface_language import in_order

from . import corrections, order_images, reviews, signout, sources
from . import services as entry
from .forms import (
    ReturnedFilter,
    ReviewForm,
    ReviewQueueFilter,
    parse_review_claim,
    review_claim_text,
)
from .permissions import REVIEW_CAPABILITY, require_reviewer
from .review_selectors import (
    REVIEWABLE,
    latest_completion,
    order_reviews,
    returned_orders,
    review_queue,
    urgency,
)
from .selectors import comment_of, value_authors
from .views import Drawn, _add_once, _crumbs, _history, _read, _rows, _subject_facts

# What a refusal of a review says from reading other records: each can read otherwise a moment
# later, so a page drawn again leaves these out and says them from its own reading.
_READ = frozenset(
    {
        reviews.ALREADY_REVIEWED,
        reviews.NOT_COMPLETE,
        reviews.AUTHOR,
        reviews.ON_HOLD,
        reviews.ORDER_CHANGED,
        reviews.ACCESSION_CHANGED,
        reviews.SPECIMEN_CHANGED,
        reviews.COMMENT_CHANGED,
    }
)


def from_reading(message):
    """Whether `message`, of a refused review, says what a reading of the records found."""
    return message in _READ or entry.from_reading(message)


def _put(form, exc):
    """Put a refusal on `form`, leaving out what it says from reading the records."""
    found = exc.message_dict if hasattr(exc, "message_dict") else {None: exc.messages}
    for name, errors in found.items():
        kept = [error for error in errors if not from_reading(error)]
        if kept:
            form.add_error(name if name in form.fields else None, kept)


def _names(accounts):
    return [account.get_full_name() or account.username for account in accounts]


# --- An order's review --------------------------------------------------------------------------


def _review_reading(reader, order, lines):
    """What the review page shows and decides from, read now: the comment, the value authors and
    whether the reader is one, why the reader may not review it now (or None), its completions
    and earlier reviews."""
    from accounts.models import User

    authors = value_authors(order)
    comment = comment_of(order)
    pathology = signout.required(order)
    approval = ""
    code = False
    if pathology and signout.is_pathologist(reader) and all(line.result for line in lines):
        approval = signout.claim(reader, order, signout.facts(order, comment, lines))
        # Sign-out asks for a code too while the account has an authenticator app.
        code = confirmation.read(reader).app
    return {
        "source": sources.source_of(order),
        "pathology": pathology,
        "approval": approval,
        "signout_code": code,
        "pictures": order_images.review_pictures(order),
        "comment": comment,
        "authors": _names(User.objects.filter(pk__in=authors).order_by("last_name", "username")),
        "refusal": reviews.refusal_of(order, reviewer_id=reader.pk, authors=authors),
        "completion": latest_completion(order),
        "earlier": order_reviews(order),
    }


def _review_form(data, order, reading):
    shown = review_claim_text(order, reading["comment"])
    form = ReviewForm(data, initial={"expected_revision": order.revision, "shown": shown})
    if reading["pathology"]:
        choices = [("returned", "Return them to the entrant")]
        form.fields["decision"].help_text = ""
        if approval := reading["approval"]:
            choices.insert(0, ("accepted", "Sign out and approve"))
            password = confirmation.password_field()
            password.required = False
            password.help_text = "Required every time you sign out. Leave blank for a return."
            form.fields[signout.FIELD] = password
            if reading["signout_code"]:
                code = confirmation.code_field()
                code.required = False
                code.help_text = (
                    "Required every time you sign out, because your account has an "
                    "authenticator app. Leave blank for a return."
                )
                form.fields[signout.CODE_FIELD] = code
            form.fields["approval"] = forms.CharField(widget=Drawn(approval), required=False)
            form.initial["approval"] = approval
        form.fields["decision"].choices = choices
    if form.is_bound:
        # A page drawn again carries what it shows now, whatever was posted.
        form.fields["expected_revision"].widget = Drawn(order.revision)
        form.fields["shown"].widget = Drawn(shown)
    return form


def _said_now(form, order, reading):
    """What changed since a refused review page was drawn, from this page's reading only."""
    if reading["refusal"] is not None:
        _add_once(form, None, reading["refusal"])
    posted = whole_number(form.data.get("expected_revision") or "")
    if posted != order.revision:  # an unreadable revision is not the one the page now carries
        _add_once(form, None, reviews.ORDER_CHANGED)
    claim = parse_review_claim(form.data.get("shown"))
    if claim is not None:
        for message in reviews.claim_changes(order, reading["comment"], claim):
            _add_once(form, None, message)


def _saved(done):
    """What the review queue says after a decision is saved: in the person's language like the
    queue, which it opens, with the test's code and the specimen's identifier in their own order."""
    specimen = in_order(done.order.specimen.code)
    if done.order.specimen.is_demonstration:
        specimen = format_html("{} {}", specimen, gettext("(demonstration)"))
    if done.review.sign_off_id:
        text = pgettext("pathology", "{test} on {specimen} is signed out.")
    elif done.review.is_accepted:
        text = gettext("{test} on {specimen} is reviewed.")
    else:
        text = gettext("{test} on {specimen} is returned to the entrant.")
    return format_html(text, test=in_order(done.order.test_code), specimen=specimen)


@transaction.non_atomic_requests  # one_reading opens its own transaction
@login_required
@sensitive_post_parameters(signout.FIELD, signout.CODE_FIELD)
def review(request, pk):
    """Accept an order's results or return them to the entrant (results.reviews.review_order)."""
    order_url = reverse("results:order", kwargs={"pk": pk})
    refusal = None
    if request.method == "POST":
        with one_reading():
            require_reviewer(reading_account(request))
            order, _lines = _read(pk)
            if order is None:
                return render(request, "404.html", status=404)
            require_evidence(request.user, order, "review")
            form = ReviewForm(request.POST)
            valid = form.is_valid()
        if valid:
            try:
                values = form.values()
                if signout.required(order):
                    values["signing_request"] = request
                done = reviews.review_order(actor=request.user, order_id=order.pk, **values)
            except ValidationError as exc:
                refusal = exc
            except OperationalError as exc:
                if not is_conflict(exc):
                    raise
                refusal = ValidationError(entry.CONFLICT)
            else:
                messages.success(request, _saved(done))
                return redirect(reverse("results:review-queue"))
    with one_reading():
        reader = reading_account(request)
        require_reviewer(reader)
        roles = menu_reading(request, reader)
        order, lines = _read(pk)
        if order is None:
            return render(request, "404.html", status=404)
        require_evidence(reader, order, "review")
        reading = _review_reading(reader, order, lines)
        if request.method != "POST" and reading["refusal"] is not None:
            messages.error(request, reading["refusal"])
            return redirect(order_url)
        form = _review_form(request.POST if request.method == "POST" else None, order, reading)
        if form.is_bound:
            form.is_valid()
            if refusal is not None:
                _put(form, refusal)
            _said_now(form, order, reading)
            if not form.errors:
                form.add_error(
                    None, "The decision was not saved. Check the current results and try again."
                )
        if reading["refusal"] is None:
            record = (request, order, lines, reading["source"])
            reading.update(page_panels("results.comparison", record, roles))
        return render(
            request,
            "results/review_form.html",
            {
                "page_title": f"Review: {order.test_name} on {order.specimen.display_code}",
                "submit_label": "Save review",
                "on_hold": reading["refusal"] == reviews.ON_HOLD,
                "form": form,
                "order": order,
                "accession": order.accession,
                "rows": _rows(lines, order.specimen.subject),
                "correction": corrections.correction_of(order),
                "history": _history(order),
                "crumbs": _crumbs(order, "Review"),
                "cancel_url": reverse("results:review-queue"),
                "keep": "results-review",
                "keep_id": order.pk,
                **reading,
                **_subject_facts(order, lines),
                **roles,
            },
        )


# --- Lists --------------------------------------------------------------------------------------


QUEUE_COLUMNS = {
    "queue": "queue",
    "accession": "accession__number",
    "specimen": "specimen__code",
    "test": "frozen_test",
    "priority": "priority",
    "completed": "waited_since",  # results.review_selectors.waited_since: unrecorded first
}
RETURNED_COLUMNS = {
    "queue": "queue",
    "accession": "accession__number",
    "specimen": "specimen__code",
    "test": "frozen_test",
    "priority": "priority",
    "returned": "returned_at",
}


def _search(queryset, cleaned):
    text = (cleaned.get("q") or "").strip()
    if text:
        queryset = queryset.filter(
            Q(accession__number__icontains=text)
            | Q(specimen__code__icontains=text)
            | Q(specimen__subject__animal__number__icontains=text)
            | Q(specimen__subject__animal__name__icontains=text)
            | Q(specimen__subject__amended_name__icontains=text)
            | Q(specimen__subject__group_snapshot__name__icontains=text)
            | Q(specimen__subject__group_snapshot__number__icontains=text)
            | Q(specimen__subject__pool__reference__icontains=text)
            | Q(frozen_code__icontains=text)
            | Q(frozen_name__icontains=text)
        )
    return queryset


def _queue_refine(queryset, cleaned):
    if cleaned.get("reviewer") != "any":  # the default: review_queue(reader, mine=True)
        queryset = queryset.filter(**REVIEWABLE)
    return _search(queryset, cleaned)


def _returned_refine(queryset, cleaned):
    if cleaned.get("entrant") == "me":  # returned_orders(entrant=reader)
        queryset = queryset.filter(authored=True)
    return _search(queryset, cleaned)


# The review queue's rows and filters, declared once for the page and the dashboard's Waiting for
# your review (results.dashboard): `rows` carries whether the reader entered or changed a value
# of each order (`authored`), whether it is on hold and whether an installed app holds it from
# review for now (a run not accepted yet); the default filter leaves all three out.
REVIEW_QUEUE = ListQuery(
    rows=lambda user: review_queue(user).alias(queue=Row(urgency(), F("waited_since"))),
    form_class=ReviewQueueFilter,
    search_fields=(),  # _search: accession, specimen, animal and test
    filter_fields={"priority": "priority"},
    refine=_queue_refine,
    roles=ROLES,
    capability=REVIEW_CAPABILITY,
)
# The returned orders' rows and filters, for the page and the dashboard's Returned to you.
RETURNED = ListQuery(
    rows=lambda user: returned_orders(reader=user).alias(queue=Row(urgency(), F("returned_at"))),
    form_class=ReturnedFilter,
    search_fields=(),
    filter_fields={"priority": "priority"},
    refine=_returned_refine,
    roles=ROLES,
)


@transaction.non_atomic_requests
@login_required
def review_queue_page(request):
    """Complete orders waiting for review: by default those the reader may review, exactly the
    dashboard's Waiting for your review (results.dashboard); `reviewer=any` every one, those whose
    values the reader entered or changed marked. The rows, their count and the reader's roles
    come from one reading."""
    with one_reading():
        reader = reading_account(request)
        require_reviewer(reader)
        REVIEW_QUEUE.require_reader(reader)
        return list_response(
            request,
            **REVIEW_QUEUE.list_kwargs(reader),
            columns=QUEUE_COLUMNS,
            default_sort="queue",
            template="results/review_queue.html",
            title=gettext("Review results"),
            placeholder=gettext("Accession, specimen, animal, group, pool or test"),
            inline=("reviewer", "priority"),
        )


@transaction.non_atomic_requests
@login_required
def returned_page(request):
    """Orders returned to their entrants and not complete again; `entrant=me` keeps those whose
    values the reader entered or changed, exactly the dashboard's Returned to you
    (results.dashboard)."""
    with one_reading():
        reader = reading_account(request)
        require_staff(reader)
        RETURNED.require_reader(reader)
        return list_response(
            request,
            **RETURNED.list_kwargs(reader),
            columns=RETURNED_COLUMNS,
            default_sort="queue",
            template="results/returned.html",
            title=gettext("Returned results"),
            placeholder=gettext("Accession, specimen, animal, group, pool or test"),
            inline=("entrant", "priority"),
        )
