"""What an assistant may ask, declared once in code.

Part 1 of assistant access offers one question, whom the connection acts for. Look-ups of
records come with part 2 (docs/roadmap.md) and register here. Only authorize_call may supply a
connection: it holds the account, the policy and the connection until the answer and its
history are ready together.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass

from django.views.decorators.debug import sensitive_variables

from accounts.roles import ROLE_LABELS, ROLES
from jobs.outbox import lab_name

from .models import Activity

LOOK_UP_KINDS = ()  # (code, label) of each kind of look-up; none in part 1


class UnknownTool(Exception):
    """An unknown tool and one the connection may not use get the same answer."""


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    output: dict
    handler: Callable

    def describe(self):
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "outputSchema": {
                "type": "object",
                "properties": self.output,
                "required": sorted(self.output),
                "additionalProperties": False,
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
        }


@dataclass(frozen=True)
class Offer:
    tools: tuple[str, ...]
    descriptions: tuple[str, ...]


@dataclass(frozen=True)
class Invocation:
    result: dict
    outcome: str


def _whoami(user):
    data = {
        "name": user.get_full_name() or user.get_username(),
        "roles": [],
        "organization": None,
        "laboratory": lab_name(),
        "look_ups": [label for _code, label in LOOK_UP_KINDS],
    }
    if user.client_id is not None:
        data["organization"] = user.client.name
    else:
        groups = set(user.groups.values_list("name", flat=True))
        data["roles"] = [ROLE_LABELS[role] for role in ROLES if role in groups]
    return data


_TEXT = {"type": "string"}
_TEXTS = {"type": "array", "items": _TEXT}
WHOAMI = Tool(
    "whoami",
    "See whom this connection acts for",
    "Read the name and staff roles of the person this connection acts for, or the client "
    "organization of a portal account, the laboratory's name and the kinds of look-up the "
    "connection may use. Nothing from an accession or any other record.",
    {
        "name": _TEXT,
        "roles": _TEXTS,
        "organization": {"type": ["string", "null"]},
        "laboratory": _TEXT,
        "look_ups": _TEXTS,
    },
    _whoami,
)
TOOLS = (WHOAMI,)
BY_NAME = {tool.name: tool for tool in TOOLS}


def offer(user, policy):
    """What the approval page offers this eligible person under the policy as it stands."""
    tools = TOOLS if policy.is_enabled else ()
    return Offer(tuple(tool.name for tool in tools), tuple(tool.title for tool in tools))


def _effective(connection):
    if connection.ended_at is not None:
        return {}
    return {name: tool for name, tool in BY_NAME.items() if name in connection.tools}


def list_tools(connection):
    return [tool.describe() for tool in _effective(connection).values()]


@sensitive_variables()
def invoke(connection, name, arguments):
    tools = _effective(connection)
    if not isinstance(name, str) or name not in tools:
        raise UnknownTool()
    if arguments not in ({}, None):
        return Invocation(
            {"isError": True, "content": [{"type": "text", "text": "This takes no arguments."}]},
            Activity.Outcome.INVALID,
        )
    data = tools[name].handler(connection.user)
    return Invocation(
        {
            "content": [
                {"type": "text", "text": json.dumps(data, ensure_ascii=False, allow_nan=False)}
            ],
            "structuredContent": data,
            "isError": False,
        },
        Activity.Outcome.ALLOWED,
    )
