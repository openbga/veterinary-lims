"""Panels: a named set of catalog tests a supervisor keeps, ordered on a specimen in one step.

A panel has a code that never changes once saved, a name, the tests it orders and the species it
is offered for (none chosen: every species). It is retired, never deleted. Every change to what the
panel is (its name, tests or species) freezes its next revision (PanelRevision), as a test's
change freezes a TestRevision: an order placed from a panel keeps the revision that was current
when it was ordered, so it shows the panel as it stood then, whatever the panel becomes later.
Retiring or reactivating a panel writes no revision.

Every change goes through catalog.panels, which audits it; ordering a panel is
accessions.orders.order_panel. The database refuses a change of a code or an id, any deletion, and
any change to a revision (migration 0008).
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone

from animals.models import CODE_MAX, CODE_PATTERN, code_format
from core.blank_text import NOT_BLANK_PATTERN

PANEL_NAME_MAX = 120


class Panel(models.Model):
    code = models.CharField(
        max_length=CODE_MAX,
        unique=True,
        validators=[code_format],
        help_text="The laboratory's short code. Letters are saved as capitals. It never changes "
        "once saved. For example WELLNESS.",
        error_messages={"unique": "Another panel already uses this code."},
    )
    name = models.CharField(
        max_length=PANEL_NAME_MAX,
        help_text="The name staff order it by, for example Canine wellness screen.",
    )
    tests = models.ManyToManyField(
        "catalog.Test",
        related_name="panels",
        verbose_name="Tests it orders",
        help_text="Each test is ordered on the specimen when the panel is.",
    )
    species = models.ManyToManyField(
        "animals.Species",
        blank=True,
        related_name="catalog_panels",
        verbose_name="Offered for species",
        help_text="Leave empty to offer the panel for every species.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)
    # The revision new orders are made from: the newest (catalog.panels.freeze_panel). The
    # database keeps it a revision of this panel that never goes back to an earlier one.
    current_revision = models.ForeignKey(
        "PanelRevision",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        editable=False,
    )

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                condition=Q(is_active=True),
                name="panel_active_name",
                violation_error_message="Another active panel already has this name.",
            ),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="panel_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
            models.CheckConstraint(
                condition=Q(name__regex=NOT_BLANK_PATTERN),
                name="panel_name_given",
                violation_error_message="Give the panel's name.",
            ),
        ]

    def __str__(self):
        return self.name


class PanelRevision(models.Model):
    """A panel as it was after one saved change, frozen as JSON (catalog.panels.panel_content:
    schema `vl.panel-revision/1`): its code and name, its tests by id, code and name, and its
    species by id, code and common name. Append-only: the database refuses any change or
    deletion."""

    panel = models.ForeignKey(Panel, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveIntegerField()
    content = models.JSONField()
    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["panel", "-number"]
        constraints = [
            models.UniqueConstraint(fields=["panel", "number"], name="panelrevision_panel_number"),
            models.CheckConstraint(condition=Q(number__gte=1), name="panelrevision_number"),
        ]

    def __str__(self):
        return f"{self.code} revision {self.number}"

    @property
    def code(self):
        return self.content["panel"]["code"]

    @property
    def name(self):
        return self.content["panel"]["name"]

    @property
    def test_ids(self):
        return [test["id"] for test in self.content["tests"]]
