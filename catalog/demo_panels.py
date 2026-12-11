"""Demonstration panels (core.seeding, through catalog.seed), written through catalog.panels by the
demonstration's supervisor, in the run that seeds the test catalog, when the laboratory has no
panel: a canine wellness screen (the chemistry profile and the heartworm antigen, for dogs), which
the order seed orders on the practice's dog's serum; a liver profile for dogs and cats, first the
chemistry profile alone and then with bile acids added, so its earlier revision is kept; and a
feline screen, retired. Each panel stands or falls alone in its own savepoint; one the
laboratory's own records refuse (a test or species retired or missing) is left out and counted.
Every name is invented.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import User
from animals.models import Species

from .demo_catalog import REASON, SEED_ACTOR
from .models import Test
from .panel_models import Panel
from .panels import create_panel, update_panel

WELLNESS = "WELLNESS"
# (code, name, test codes, species codes)
DEMO_PANELS = (
    (WELLNESS, "Canine wellness screen", ("CHEM", "HW-AG"), ("DOG",)),
    ("LIVER", "Liver profile", ("CHEM",), ("DOG", "CAT")),
    ("FELINE", "Feline screen", ("CBC", "CHEM"), ("CAT",)),
)
# (code, changes, reason), each made after the panels are added.
CHANGES = (
    ("LIVER", {"tests": ("CHEM", "BILE-ACIDS")}, "Demonstration seed: bile acids added"),
    (
        "FELINE",
        {"is_active": False},
        "Demonstration seed: the practices order these tests one by one",
    ),
)


def _ids(model, codes):
    """Ids of the records with these codes, or None when one is missing."""
    found = dict(model.objects.filter(code__in=codes).values_list("code", "pk"))
    return None if set(found) != set(codes) else sorted(found.values())


def _example(step):
    try:
        with transaction.atomic():
            return step()
    except ValidationError:
        return None


def _add(actor, code, name, test_codes, species_codes):
    tests, species = _ids(Test, test_codes), _ids(Species, species_codes)
    if tests is None or species is None:
        return None
    return create_panel(
        actor=actor, code=code, name=name, tests=tests, species=species, reason=REASON
    )


def _change(actor, panel, changes, reason):
    values = dict(changes)
    if "tests" in values:
        values["tests"] = _ids(Test, values["tests"])
        if values["tests"] is None:
            return None
    panel = Panel.objects.get(pk=panel.pk)
    return update_panel(
        actor=actor,
        panel_id=panel.pk,
        expected_revision=panel.revision,
        reason=reason,
        **values,
    )


def seed_demo_panels(ctx):
    """Add the demonstration's panels once, in the run that added its tests, when none exists.
    When the laboratory keeps panels of its own already, none is added and the seed says so (an
    upgraded demonstration, whose tests were added by an earlier run, gets them at its next
    reset)."""
    if not ctx.created.get("catalog_tests"):
        return
    if Panel.objects.exists():
        if ctx.stdout is not None:
            ctx.stdout.write(
                f"Left out {len(DEMO_PANELS)} example panels: the laboratory keeps panels of its "
                "own."
            )
        return
    actor = User.objects.get(username=SEED_ACTOR)
    panels = {}
    for code, name, test_codes, species_codes in DEMO_PANELS:
        panel = _example(
            lambda code=code, name=name, tests=test_codes, species=species_codes: _add(
                actor, code, name, tests, species
            )
        )
        if panel is not None:
            panels[code] = panel
    left_out = len(DEMO_PANELS) - len(panels)
    for code, changes, reason in CHANGES:
        if code in panels and (
            _example(
                lambda panel=panels[code], changes=changes, reason=reason: _change(
                    actor, panel, changes, reason
                )
            )
            is None
        ):
            left_out += 1
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example panel{'s' if left_out != 1 else ''} or change"
            f"{'s' if left_out != 1 else ''} the laboratory's own records refuse."
        )
