"""Fixtures for the results tests, on top of the accessions tests' (accessions/tests/conftest.py,
whose autouse ACCESSIONS_TEST_CLOCK=HH:MM clock applies here too, and order_fixtures.py): units, a
choice list and a test with a numeric line of each kind of unit, a choice line and a text line,
made through the catalog's own services; an order of it on the clinic's dog's accepted serum
specimen; and `enter`, `write_comment` and `complete`, which save as a page loaded just now would
(the order's revision and the claim of what it showed, or the comment's revision, read from the
database)."""

import pytest

from accessions.order_models import OrderedTest
from accessions.tests.conftest import *  # noqa: F403  the accessions fixtures
from accessions.tests.order_fixtures import *  # noqa: F403  their order fixtures
from accessions.tests.order_fixtures import place
from authorizations.tests.helpers import authorize
from catalog.choice_lists import add_choice_value, create_choice_list
from catalog.lab_tests import add_component, create_test
from catalog.models import ChoiceValue, ResultKind, Unit
from catalog.services import create_unit
from catalog.tests.method_helpers import approve_for_orders
from results.services import (
    Line,
    ShownClaim,
    comment_text,
    complete_order,
    save_comment,
    save_results,
)


@pytest.fixture
def add(cs, accession, subject, serum):  # noqa: F811  order_fixtures.add, with collected_shown
    """order_fixtures.add as a page drawn now would post it: a collection date given carries the
    accession's collection date the form showed (`collected_shown`, accessions.specimens)."""
    from accessions.models import Accession
    from accessions.specimen_models import RejectionReason
    from accessions.specimens import add_specimen
    from catalog.models import SpecimenType

    def run(actor=None, **values):
        values.setdefault("accession_id", accession.pk)
        values.setdefault("subject", subject.pk)
        values.setdefault("specimen_type", serum.pk)
        values.setdefault("coolant_state", "cold")
        if "type_shown" not in values:
            chosen = values["specimen_type"]
            values["type_shown"] = SpecimenType.objects.get(pk=getattr(chosen, "pk", chosen)).name
        reason = values.get("rejection_reason")
        if reason is not None and "reason_shown" not in values:
            values["reason_shown"] = RejectionReason.objects.get(
                pk=getattr(reason, "pk", reason)
            ).label
        if values.get("collected_on") is not None and "collected_shown" not in values:
            values["collected_shown"] = Accession.objects.get(
                pk=values["accession_id"]
            ).collected_on
        return add_specimen(actor=actor or cs, **values)

    return run


ENTRANTS = ("admin", "supervisor", "technologist", "pathologist")
NOT_ENTRANTS = ("client_services", "billing")


def claim_now(order):
    """What an entry page drawn now claims: every unit of the order's lines and every value of
    their lists, at the revisions the database holds."""
    from catalog.revisions import revision_components

    lines = revision_components(OrderedTest.objects.get(pk=order.pk).test_revision)
    unit_ids = [line.unit_id for line in lines if line.unit_id]
    list_ids = [line.choice_list_id for line in lines if line.choice_list_id]
    return ShownClaim(
        units=dict(Unit.objects.filter(pk__in=unit_ids).values_list("pk", "revision")),
        values=dict(
            ChoiceValue.objects.filter(choice_list_id__in=list_ids).values_list("pk", "revision")
        ),
    )


def as_lines(order, values):
    """{component code: value or ("not done", reason)} as the service's lines."""
    from catalog.revisions import revision_components

    codes = {
        line.code: line.component_id
        for line in revision_components(OrderedTest.objects.get(pk=order.pk).test_revision)
    }
    lines = {}
    for code, value in values.items():
        if isinstance(value, tuple) and value[0] == "not done":
            lines[codes[code]] = Line(not_done=value[1])
        else:
            lines[codes[code]] = Line(value=value)
    return lines


def write_comment(actor, order, text, reason=""):
    """Save the order's comment as its own page loaded just now would (its revision read now)."""
    from results.models import OrderComment

    held = OrderComment.objects.filter(order_id=order.pk).first()
    return save_comment(
        actor=actor,
        order_id=order.pk,
        expected_revision=held.revision if held else 0,
        text=text,
        reason=reason,
    )


def enter(actor, order, values, comment=None, **kwargs):
    """Save `values` ({component code: value}) on `order` as a page loaded just now would. With
    `comment`, the comment is then written on its own page (write_comment): always when no values
    are given, else when it reads otherwise than the saved one; both or neither, in one
    transaction, as tests written for one form saving both expect. Results entry never writes the
    comment, so `reason` goes to each save that changes what is saved: the values when a line
    given is saved already, the comment once one is written (as given, for a comment alone)."""
    if comment is not None:
        from django.db import transaction

        from results.models import OrderComment, Result

        reason = kwargs.pop("reason", "")
        saved = None
        with transaction.atomic():
            if values:
                held = Result.objects.filter(order_id=order.pk, component__code__in=list(values))
                given = reason if held.exists() else ""
                saved = enter(actor, order, values, reason=given, **kwargs)
            current = OrderComment.objects.filter(order_id=order.pk).first()
            if (
                not values
                or not isinstance(comment, str)
                or comment_text(comment) != (current.text if current else "")
            ):
                given = reason if not values or current is not None else ""
                write_comment(actor, order, comment, reason=given)
        return saved
    kwargs.setdefault("shown", claim_now(order))
    return save_results(
        actor=actor,
        order_id=order.pk,
        expected_revision=kwargs.pop(
            "expected_revision", OrderedTest.objects.get(pk=order.pk).revision
        ),
        lines=as_lines(order, values),
        **kwargs,
    )


def complete(actor, order, **kwargs):
    return complete_order(
        actor=actor,
        order_id=order.pk,
        expected_revision=kwargs.pop(
            "expected_revision", OrderedTest.objects.get(pk=order.pk).revision
        ),
    )


@pytest.fixture
def sup(make_user, clinpath):  # noqa: F811
    person = make_user("sup", "supervisor")
    authorize(person, person, clinpath)
    return person


@pytest.fixture
def make_result_user(make_user, sup, clinpath):
    """A member of this synthetic entry team. No personal grant for negative role cases."""

    def make(name, *roles, **kwargs):
        person = make_user(name, *roles, **kwargs)
        if person.is_active and set(roles).intersection(ENTRANTS):
            authorize(sup, person, clinpath)
        return person

    return make


@pytest.fixture
def tech(make_result_user):  # noqa: F811
    return make_result_user("tech", "technologist")


@pytest.fixture
def pathologist(make_result_user):
    return make_result_user("path", "pathologist")


@pytest.fixture
def authorize_review(sup, clinpath):
    """Give an account both the capability and its own Clinical pathology review grant."""

    def apply(user):
        user = grant_review(user)
        authorize(sup, user, clinpath, action="review")
        return user

    return apply


@pytest.fixture
def grams(sup):  # noqa: F811
    return create_unit(actor=sup, code="G-L", symbol="g/L")


@pytest.fixture
def mmol(sup):  # noqa: F811
    return create_unit(actor=sup, code="MMOL-L", symbol="mmol/L")


@pytest.fixture
def posneg(sup):  # noqa: F811
    found = create_choice_list(actor=sup, code="POSNEG", name="Positive or negative")
    add_choice_value(actor=sup, choice_list_id=found.pk, code="NEG", label="Negative", order=1)
    add_choice_value(
        actor=sup, choice_list_id=found.pk, code="POS", label="Positive", order=2, abnormal=True
    )
    return found


@pytest.fixture
def panel(sup, clinpath, dog, serum, grams, mmol, posneg):  # noqa: F811
    """A dog test on serum: ALB (g/L, 1 place), GLU (mmol/L, 2 places), RATIO (no unit, 0
    places), HW (positive or negative) and NOTE (text), printed in that order."""
    test = create_test(
        actor=sup,
        code="BIOPANEL",
        name="Biochemistry panel",
        section=clinpath,
        species=[dog],
        specimen_types=[serum],
    )
    for order, (code, kind, extra) in enumerate(
        (
            ("ALB", ResultKind.NUMERIC, {"unit": grams.pk, "decimals": 1}),
            ("GLU", ResultKind.NUMERIC, {"unit": mmol.pk, "decimals": 2}),
            ("RATIO", ResultKind.NUMERIC, {"decimals": 0}),
            ("HW", ResultKind.CHOICE, {"choice_list": posneg.pk}),
            ("NOTE", ResultKind.TEXT, {}),
        ),
        start=1,
    ):
        add_component(
            actor=sup,
            test_id=test.pk,
            code=code,
            name=f"{code.title()} line",
            kind=kind,
            order=order,
            **extra,
        )
    return approve_for_orders(sup, test)


@pytest.fixture
def order(tech, specimen, panel):  # noqa: F811
    """The panel ordered on the dog's accepted serum specimen."""
    return place(tech, specimen, panel)[0]


@pytest.fixture
def value(posneg):
    """The ChoiceValue of the list with this code."""

    def find(code):
        return ChoiceValue.objects.get(choice_list=posneg, code=code)

    return find


def grant_review(user):
    """`user` holding the capability Can review and release results, given to the account
    directly (as the account administration gives it). Returns the account read again."""
    from django.contrib.auth.models import Permission

    from accounts.models import User
    from results.permissions import REVIEW_CAPABILITY

    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="accounts", codename=REVIEW_CAPABILITY)
    )
    return User.objects.get(pk=user.pk)


@pytest.fixture
def reviewer(pathologist, authorize_review):
    """A pathologist who holds the capability to review results and entered no value."""
    return authorize_review(pathologist)


def review_claim(order):
    """What a review page drawn now claims (results.reviews.ReviewClaim): the revisions of the
    order's accession, specimen and comment (0 without one), read from the database."""
    from results.models import OrderComment
    from results.reviews import ReviewClaim, received_of

    found = OrderedTest.objects.select_related("accession", "specimen").get(pk=order.pk)
    comment = OrderComment.objects.filter(order_id=order.pk).first()
    return ReviewClaim(
        accession=found.accession.revision,
        specimen=found.specimen.revision,
        received=received_of(found.specimen).revision,
        comment=comment.revision if comment else 0,
    )


def review(actor, order, decision="accepted", reason="", **kwargs):
    """Review `order` as a review page loaded just now would (its revisions read now)."""
    from results.reviews import review_order

    return review_order(
        actor=actor,
        order_id=order.pk,
        expected_revision=kwargs.pop(
            "expected_revision", OrderedTest.objects.get(pk=order.pk).revision
        ),
        shown=kwargs.pop("shown", None) or review_claim(order),
        decision=decision,
        reason=reason,
        **kwargs,
    )


FULL_PANEL = {"ALB": "31.5", "GLU": "5.20", "RATIO": "3", "HW": None, "NOTE": "Clear."}


@pytest.fixture
def complete_order_of(tech, value):
    """`order` entered whole by `actor` (the technologist by default) and marked complete."""

    def run(order, actor=None):
        actor = actor or tech
        values = dict(FULL_PANEL, HW=value("NEG").pk)
        enter(actor, order, values)
        complete(actor, order)
        return OrderedTest.objects.get(pk=order.pk)

    return run


def reviewed_through_review(order, entrant):
    """Ruled (26): `order` (the panel) made reviewed the only way the database now allows, the
    independent review item's: its lines not yet entered entered by `entrant`, marked complete,
    and accepted by a reviewer who entered nothing. Tests written before that item set the status
    directly; their assertions stand unchanged."""
    from django.contrib.auth.models import Group

    from accounts.models import User
    from results.models import Result

    held = set(Result.objects.filter(order_id=order.pk).values_list("component__code", flat=True))
    values = {
        code: value
        for code, value in dict(
            FULL_PANEL, HW=ChoiceValue.objects.get(choice_list__code="POSNEG", code="NEG").pk
        ).items()
        if code not in held
    }
    if values:
        enter(entrant, order, values)
    complete(entrant, order)
    from accessions.tests.conftest import PASSWORD

    account = User.objects.create_user(
        "independent-reviewer", "independent-reviewer@example.invalid", PASSWORD
    )
    account.groups.add(Group.objects.get_or_create(name="pathologist")[0])
    account = grant_review(account)
    authorize(User.objects.get(username="sup"), account, test=order.test, action="review")
    review(account, order)
    return OrderedTest.objects.get(pk=order.pk)


@pytest.fixture
def seed_before_review(monkeypatch):
    """Ruled (26): tests written for the results seed before independent review read its example
    orders as it left them (the chemistry profile complete, the blood count in progress with two
    lines). They seed without the review examples, which move both on."""
    monkeypatch.setattr("results.review_seed.seed_reviews", lambda ctx: 0)
