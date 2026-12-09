"""Helpers of the page tests: invented records, the posts the forms take and small readers of a
rendered page. Not fixtures: each test calls what it needs."""

import re
from datetime import timedelta

from django.urls import reverse

from animals.models import Species, TaxonomicGroup
from core.models import AuditEvent
from terminology.models import CodeMap

CREATE = reverse("terminology:map-create")
LIST = reverse("terminology:map-list")
IMPORT = reverse("terminology:map-import")
TEMPLATE = reverse("terminology:map-import-template")
UNMAPPED = reverse("terminology:unmapped")


def detail(code_map):
    return reverse("terminology:map-detail", args=[code_map.pk])


def edit(code_map):
    return reverse("terminology:map-edit", args=[code_map.pk])


def species(code="DOG", name="Dog", **extra):
    return Species.objects.create(
        code=code, common_name=name, group=extra.pop("group", TaxonomicGroup.CANINE), **extra
    )


def create_post(day, **over):
    """What the new-map form posts for a valid map, from thirty days ago, with no end."""
    data = {
        "local_kind": "species",
        "local_code": "DOG",
        "system": "Example terms",
        "code": "EX-0001",
        "display": "Dog (example)",
        "system_release": "2026.1",
        "valid_from": (day - timedelta(days=30)).isoformat(),
        "valid_to": "",
        "note": "",
    }
    data.update(over)
    return data


def edit_post(code_map, **over):
    """What the edit form posts, changing the display text, at the map's current revision."""
    code_map.refresh_from_db()
    data = {
        "code": code_map.code,
        "display": code_map.display + " corrected",
        "system_release": code_map.system_release,
        "valid_to": code_map.valid_to.isoformat() if code_map.valid_to else "",
        "note": code_map.note,
        "expected_revision": str(code_map.revision),
        "reason": "Corrected the display text",
    }
    data.update(over)
    return data


def state():
    """Everything a refused request must leave as it was."""
    return (
        sorted(
            CodeMap.objects.values_list(
                "pk", "code", "display", "system_release", "note", "valid_to", "revision"
            ),
            key=lambda row: row[0],
        ),
        AuditEvent.objects.count(),
    )


def text(response):
    return response.content.decode()


def content(response):
    """What is inside <main>: the page's own content, not the sidebar or the help dialog, which
    names the same buttons and states in its own words."""
    body = text(response)
    start, end = body.find("<main"), body.find("</main>")
    return body[start:end] if start >= 0 and end > start else body


def field_value(response, name):
    """The posted value a form field is drawn with: an input's value, or a textarea's text."""
    body = text(response)
    match = re.search(rf'<input[^>]*name="{name}"[^>]*>', body)
    if match:
        value = re.search(r'value="([^"]*)"', match.group(0))
        return value.group(1) if value else ""
    match = re.search(rf'<textarea[^>]*name="{name}"[^>]*>(.*?)</textarea>', body, re.S)
    return match.group(1).strip() if match else None


def rows(response):
    """The local codes of the list page, in the order shown."""
    return [code_map.local_code for code_map in response.context["page_obj"]]
