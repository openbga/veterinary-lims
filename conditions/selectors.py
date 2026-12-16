"""Private staff lists and the same rows for the dashboard. One clock reading per queue."""

from django.db.models import Exists, F, OuterRef, Q, Value
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.utils import timezone

from accessions.models import Status
from accessions.order_models import OrderStatus
from catalog.models import ChoiceValue, Component
from core.forms import ActiveFilter, SearchFilter
from core.lists import ListQuery

from .forms import MatchFilter
from .models import Action, Condition, Match, Notification
from .permissions import ROLES, require_manager
from .services import KINDS


def policies(actor):
    require_manager(actor)
    later = Condition.objects.filter(code=OuterRef("code"), revision__gt=OuterRef("revision"))
    return Condition.objects.select_related("test_revision").annotate(
        latest=~Exists(later),
        frozen_test=KeyTextTransform("code", KeyTransform("test", "test_revision__content")),
    )


def components(actor):
    require_manager(actor)
    choices = ChoiceValue.objects.filter(choice_list=OuterRef("choice_list_id"), is_active=True)
    return Component.objects.select_related("test", "unit").filter(
        Q(unit=None) | Q(unit__is_active=True),
        Q(choice_list=None) | Q(choice_list__is_active=True) & Exists(choices),
        is_active=True,
        test__is_active=True,
        test__current_revision__isnull=False,
        kind__in=KINDS,
    )


def matches(actor):
    require_manager(actor)
    recorded = Notification.objects.filter(match_id=OuterRef("pk"), successor__isnull=True).exclude(
        action=Action.WITHDRAW
    )
    return Match.objects.select_related(
        "rule__condition__test_revision", "review__order__accession", "review__order__specimen"
    ).annotate(
        as_of=Value(timezone.now()),
        has_notification=Exists(recorded),
        is_current=~Q(review__order__accession__status=Status.CANCELLED)
        & Q(
            review__order__status=OrderStatus.REVIEWED,
            result_revision__number=F("result_revision__result__revision"),
        ),
        frozen_test=KeyTextTransform(
            "code", KeyTransform("test", "rule__condition__test_revision__content")
        ),
    )


def _refine(rows, data):
    match data.get("status"):
        case "pending" | "overdue":
            rows = rows.filter(is_current=True, has_notification=False)
            return rows.filter(due_at__lt=F("as_of")) if data["status"] == "overdue" else rows
        case "recorded":
            return rows.filter(is_current=True, has_notification=True)
        case "earlier":
            return rows.filter(is_current=False)
        case _:
            return rows


POLICIES = ListQuery(
    rows=lambda actor: policies(actor).filter(latest=True),
    form_class=ActiveFilter,
    roles=ROLES,
    search_fields=("name", "code", "authority", "category", "list_version", "frozen_test"),
)

COMPONENTS = ListQuery(
    rows=components,
    form_class=SearchFilter,
    roles=ROLES,
    search_fields=("name", "code", "test__code", "test__name"),
)

MATCHES = ListQuery(
    rows=matches,
    form_class=MatchFilter,
    roles=ROLES,
    refine=_refine,
    search_fields=(
        "code",
        "rule__condition__name",
        "rule__condition__authority",
        "frozen_test",
        "review__order__accession__number",
        "review__order__specimen__code",
    ),
)
