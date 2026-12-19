"""Panels a later app adds to a page of an app above it, without that app importing it.

An app imports only from the apps above it (docs/architecture.md), so an accession's page cannot
import the results app. As core.seeding runs the apps' seeds by name, a page asks this module for
the panels registered for it: each entry names a function `panel(record, roles) -> dict` of
context, which the page calls inside its own reading (core.concurrency.one_reading) so the panel
agrees with the rest of the page, and the template the page includes for it (`extra_panels`, in
order).
"""

from importlib import import_module

from django.apps import apps

PANELS = {
    "animals.animal": (("reports.panels.animal_panel", "reports/_animal_panel.html"),),
    "results.comparison": (("reports.panels.comparison_panel", "reports/_comparison.html"),),
    "accessions.accession": (
        ("results.panels.accession_panel", "results/_accession_panel.html"),
        ("reports.panels.accession_panel", "reports/_accession_panel.html"),
        ("submissions.panels.accession_panel", "submissions/_accession_panel.html"),
        ("custody.panels.accession_panel", "custody/_accession_panel.html"),
        ("billing.panels.accession_panel", "billing/_accession_panel.html"),
    ),
    "runs.run": (
        ("imports.panels.run_panel", "imports/_run_panel.html"),
        ("holds.panels.run_panel", "holds/_run_panel.html"),
    ),
    "accessions.order": (
        ("referrals.panels.order_panel", "referrals/_order_panel.html"),
        ("results.panels.order_panel", "results/_order_panel.html"),
    ),
    # The client portal's home (record: the signed-in portal account).
    "portal.home": (
        ("reports.portal_panels.home_panel", "reports/portal/_home_panel.html"),
        ("submissions.panels.home_panel", "submissions/_home_panel.html"),
        ("billing.portal.home_panel", "billing/portal/_home_panel.html"),
    ),
}


def page_panels(page, record, roles):
    """The context of every panel registered for `page`, and `extra_panels`, their templates."""
    context, templates = {}, []
    for path, template in PANELS.get(page, ()):
        if not apps.is_installed(path.partition(".")[0]):
            continue
        module, name = path.rsplit(".", 1)
        context.update(getattr(import_module(module), name)(record, roles))
        templates.append(template)
    context["extra_panels"] = templates
    return context
