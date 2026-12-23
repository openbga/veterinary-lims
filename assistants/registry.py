"""What an assistant may ask, declared once in code (assistants.schema, assistants.lookups).

The laboratory's settings and the person's approval narrow the same declarations: a look-up is
offered when its group is on and the person's kind of account may use it, and a call returns
record facts and only the optional classes both the policy and the approval allow at that
moment. Only authorize_call may supply a connection: it holds the account, the policy and the
connection until the answer and its history are ready together.

A look-up's title is English for the assistant, the settings and what an approval is bound to; it
is marked for translation because the approval page words it in the person's language
(assistants.consent).
"""

import json
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.utils.translation import gettext_noop
from django.views.decorators.debug import sensitive_variables

from accounts.roles import ROLE_LABELS, ROLES
from jobs.outbox import lab_name

from . import lookups
from .models import OPTIONAL_CLASSES, Activity, Disclosure, Group
from .schema import Context, Field, InvalidArguments, Result, Tool, Unavailable, labels
from .schema import offered_classes as _offered_classes


class UnknownTool(Exception):
    """An unknown tool and one the connection may not use get the same answer."""


@dataclass(frozen=True)
class Offer:
    tools: tuple[str, ...]
    classes: tuple[str, ...]
    descriptions: tuple[str, ...]
    class_labels: tuple[str, ...]


@dataclass(frozen=True)
class Invocation:
    result: dict
    outcome: str
    object_type: str = ""
    object_id: str = ""
    row_count: int | None = None
    classes: tuple[str, ...] = ()


def _whoami(context, arguments):
    user = context.user
    data = {
        "name": user.get_full_name() or user.get_username(),
        "roles": [],
        "organization": None,
        "laboratory": lab_name(),
        "look_ups": [BY_NAME[name].title for name in context.tools if name != WHOAMI.name],
    }
    if user.client_id is not None:
        data["organization"] = user.client.name
    else:
        groups = set(user.groups.values_list("name", flat=True))
        data["roles"] = [ROLE_LABELS[role] for role in ROLES if role in groups]
    return Result(data)


WHOAMI = Tool(
    "whoami",
    gettext_noop("See whom this connection acts for"),
    "Read the name and staff roles of the person this connection acts for, or the client "
    "organization of a portal account, the laboratory's name and the look-ups this connection "
    "may use now.",
    (),
    "all",
    {},
    {
        "name": Field("Account holder", Disclosure.FACTS),
        "roles": Field("Staff roles", Disclosure.FACTS, many=True),
        "organization": Field("Portal organization", Disclosure.FACTS, nullable=True),
        "laboratory": Field("Laboratory", Disclosure.FACTS),
        "look_ups": Field("Look-ups available", Disclosure.FACTS, many=True),
    },
    _whoami,
)
TOOLS = (WHOAMI, *lookups.TOOLS)
BY_NAME = {tool.name: tool for tool in TOOLS}
AUDIENCES = {"staff": "Staff", "portal": "Portal accounts", "all": "Staff and portal accounts"}


def policy_classes(policy):
    return (Disclosure.FACTS, *(key for key in OPTIONAL_CLASSES if key in policy.classes))


def _groups(policy):
    return frozenset(group for group in Group.values if group in policy.groups)


def _enabled(tool, policy, groups):
    return (
        policy.is_enabled
        and (not tool.groups or bool(groups.intersection(tool.groups)))
        and (tool.audience != "portal" or policy.allow_portal)
    )


def catalog(policy):
    """Every look-up, whether it is on and the fields it returns under the settings as they
    stand, from the declarations the server itself uses."""
    groups = _groups(policy)
    classes = policy_classes(policy)
    rows = []
    for tool in TOOLS:
        enabled = _enabled(tool, policy, groups)
        rows.append(
            {
                "name": tool.name,
                "title": tool.title,
                "description": tool.full_description(),
                "audience": AUDIENCES[tool.audience],
                "groups": [Group(group).label for group in tool.groups] or ["Always"],
                "enabled": enabled,
                "fields": list(labels(tool.fields, classes)) if enabled else [],
            }
        )
    return rows


def _allowed(user, policy):
    """The look-ups the person may use under the policy; eligibility is checked before."""
    audience = "portal" if user.client_id is not None else "staff"
    groups = _groups(policy)
    return tuple(
        tool
        for tool in TOOLS
        if tool.audience in {"all", audience} and _enabled(tool, policy, groups)
    )


def offer(user, policy):
    """What the approval page offers this eligible person under the policy as it stands: the
    look-ups and the optional classes at least one of them returns."""
    tools = _allowed(user, policy)
    allowed = policy_classes(policy)
    returned = {key for tool in tools for key in _offered_classes(tool.fields, allowed)}
    classes = tuple(key for key in OPTIONAL_CLASSES if key in returned)
    return Offer(
        tuple(tool.name for tool in tools),
        classes,
        tuple(tool.title for tool in tools),
        tuple(Disclosure(key).label for key in classes),
    )


def _effective(connection, policy):
    """What the connection may use now: what was approved, narrowed by the policy now."""
    if connection.ended_at is not None:
        return {}, frozenset(), frozenset()
    tools = {
        tool.name: tool
        for tool in _allowed(connection.user, policy)
        if tool.name in connection.tools
    }
    classes = frozenset(policy_classes(policy)).intersection(
        {Disclosure.FACTS, *connection.classes}
    )
    return tools, classes, _groups(policy)


def list_tools(connection, policy):
    tools, classes, _groups_now = _effective(connection, policy)
    return [tool.describe(classes) for tool in tools.values()]


def _error(outcome, message):
    return Invocation({"isError": True, "content": [{"type": "text", "text": message}]}, outcome)


@sensitive_variables()
def invoke(connection, policy, name, arguments):
    tools, classes, groups = _effective(connection, policy)
    if not isinstance(name, str) or name not in tools:
        raise UnknownTool()
    tool = tools[name]
    try:
        args = tool.arguments_of(arguments)
    except InvalidArguments:
        return _error(Activity.Outcome.INVALID, "Check the look-up's arguments.")
    context = Context(connection.user, classes, groups, tuple(tools))
    try:
        # A look-up only reads. The savepoint keeps a failure from spoiling the call's record.
        with transaction.atomic():
            result = tool.handler(context, args)
            data, sent = tool.project(result, classes)
    except Unavailable, Http404, PermissionDenied:
        return _error(Activity.Outcome.NOT_FOUND, "Record not found.")
    record = result.record
    return Invocation(
        {
            "content": [
                {"type": "text", "text": json.dumps(data, ensure_ascii=False, allow_nan=False)}
            ],
            "structuredContent": data,
            "isError": False,
        },
        Activity.Outcome.ALLOWED,
        object_type=tool.record_type if record is not None else "",
        object_id=str(record.pk) if record is not None else "",
        row_count=len(data["items"]) if tool.many else None,
        classes=sent,
    )
