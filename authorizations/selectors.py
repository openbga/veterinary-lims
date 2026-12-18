"""One set of rows and date filters for the register and the supervisor's figure."""

from django.db.models import (
    Case,
    DateField,
    ExpressionWrapper,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce

from core.lists import ListQuery

from .forms import RegisterFilter
from .models import DEFAULT_NOTICE, Action, Authorization, Notice
from .permissions import MANAGERS, local_day, with_prerequisites


def records(user):
    today = local_day()
    period = Coalesce(
        Subquery(Notice.objects.order_by("-revision").values("days")[:1]), Value(DEFAULT_NOTICE)
    )
    through = ExpressionWrapper(today + period, output_field=DateField())
    return (
        with_prerequisites(Authorization.objects.all())
        .select_related("user", "section", "test", "recorded_by", "withdrawal__recorded_by")
        .annotate(
            state=Case(
                When(withdrawal__isnull=False, then=Value("Withdrawn")),
                When(ends_on__lt=today, then=Value("Expired")),
                When(starts_on__gt=today, then=Value("Upcoming")),
                default=Value("Current"),
            ),
            ending=Q(withdrawal__isnull=True, ends_on__gte=today, ends_on__lte=through),
            scope_code=Coalesce("test__code", "section__code"),
            missing_entry=Q(action__in=(Action.ENTRY, Action.BOTH), entry_role=False),
            missing_review=Q(action__in=(Action.REVIEW, Action.BOTH), review_capability=False),
        )
    )


def _refine(rows, filters):
    action = filters["action"]
    if action in (Action.ENTRY, Action.REVIEW):
        rows = rows.filter(action__in=(action, Action.BOTH))
    elif action:
        rows = rows.filter(action=action)
    status = filters["status"]
    if status == "ending":
        return rows.filter(ending=True)
    if status:
        return rows.filter(state=dict(RegisterFilter.base_fields["status"].choices)[status])
    return rows


REGISTER = ListQuery(
    rows=records,
    form_class=RegisterFilter,
    roles=MANAGERS,
    search_fields=(
        "user__username",
        "user__first_name",
        "user__last_name",
        "section__code",
        "section__name",
        "test__code",
        "test__name",
        "reference",
    ),
    refine=_refine,
)
