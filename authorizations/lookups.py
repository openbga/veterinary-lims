"""Only supervisors can choose staff and scope for access changes."""

from catalog.models import Section, Test
from core.lookups import Lookup, register, role_holders, staff_label

from .permissions import require_manager


def _staff(request):
    require_manager(request.user)
    return role_holders()


def _tests(request):
    require_manager(request.user)
    return Test.objects.all()


def scope_label(obj):
    retired = "" if obj.is_active else " (retired)"
    kind = "Section" if isinstance(obj, Section) else "Test"
    return f"{kind} {obj.code} · {obj.name}{retired}"


register(
    Lookup(
        "authorization-staff",
        _staff,
        ("username", "first_name", "last_name"),
        ("last_name", "first_name", "username"),
        label=staff_label,
    )
)
register(
    Lookup(
        "authorization-tests",
        _tests,
        ("code", "name"),
        ("name", "code"),
        label=scope_label,
    )
)
