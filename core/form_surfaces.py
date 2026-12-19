"""Editing surface metadata for progressive enhancement, never authorization policy."""

import re
from dataclasses import dataclass
from functools import cache

from django.urls import URLResolver, get_resolver

# Dedicated editing pages only. Record pages with inline actions remain record pages.
FORM_SURFACES = {
    "portal_reports:preferences": "lg",
    "clients:client-create": "lg",
    "clients:client-edit": "lg",
    "clients:contact-create": "lg",
    "clients:contact-edit": "lg",
    "clients:site-create": "lg",
    "clients:site-edit": "lg",
    "clients:portal-access-edit": "lg",
    "animals:species-create": "lg",
    "animals:species-edit": "lg",
    "animals:breed-create": "lg",
    "animals:breed-edit": "lg",
    "catalog:csv-import": "xl",
    "catalog:section-create": "lg",
    "catalog:section-edit": "lg",
    "catalog:specimen-type-create": "lg",
    "catalog:specimen-type-edit": "lg",
    "catalog:unit-create": "lg",
    "catalog:unit-edit": "lg",
    "animal:create": "lg",
    "animal:edit": "lg",
    "animal:group-create": "lg",
    "animal:group-edit": "lg",
    "animal:identifier-add": "lg",
    "animal:identifier-edit": "lg",
    "catalog:test-create": "lg",
    "catalog:test-edit": "lg",
    "catalog:method-create": "lg",
    "catalog:method-edit": "lg",
    "catalog:method-correct": "lg",
    "catalog:evidence-create": "lg",
    "catalog:evidence-withdraw": "lg",
    "catalog:method-approve": "lg",
    "catalog:method-retire": "lg",
    "catalog:method-file-withdraw": "lg",
    "catalog:panel-create": "lg",
    "catalog:panel-edit": "lg",
    "catalog:component-create": "lg",
    "catalog:component-edit": "lg",
    "catalog:choice-list-create": "lg",
    "catalog:choice-list-edit": "lg",
    "catalog:choice-value-create": "lg",
    "catalog:choice-value-edit": "lg",
    "accessions:receive": "xl",
    "accessions:bulk-receive": "xl",
    "submissions:receive": "xl",
    "portal_submissions:new": "xl",
    "accessions:correct": "lg",
    "accessions:official-form": "lg",
    "accessions:cancel": "lg",
    "custody:mark": "lg",
    "custody:record": "lg",
    "custody:correct": "lg",
    "custody:handover": "lg",
    "accessions:numbering": "lg",
    "terminology:map-create": "lg",
    "terminology:map-edit": "lg",
    "catalog:interval-create": "lg",
    "catalog:interval-edit": "lg",
    "catalog:breakpoint-create": "lg",
    "catalog:breakpoint-end": "lg",
    "catalog:organism-group-create": "lg",
    "catalog:organism-group-edit": "lg",
    "accessions:specimen-add": "lg",
    "accessions:pool-add": "lg",
    "accessions:pool-correct": "lg",
    "accessions:specimen-decide": "lg",
    "accessions:specimen-correct": "lg",
    "accessions:derived-add": "lg",
    "accessions:derived-correct": "lg",
    "accessions:rejection-reason-create": "lg",
    "accessions:rejection-reason-edit": "lg",
    "accessions:order-add": "lg",
    "accessions:order-panel": "lg",
    "accessions:order-cancel": "lg",
    "external_ids:add": "lg",
    "external_ids:correct": "lg",
    "external_ids:end": "lg",
    "external_ids:system-create": "lg",
    "external_ids:system-edit": "lg",
    "labels:size": "lg",
    "turnaround:weekdays": "lg",
    "turnaround:holiday-create": "lg",
    "turnaround:holiday-edit": "lg",
    "turnaround:target-edit": "lg",
    "retention:set-class": "lg",
    "retention:location": "lg",
    "retention:correct-location": "lg",
    "retention:review": "lg",
    "retention:disposal": "lg",
    "retention:withdraw": "lg",
    "referrals:laboratory-create": "lg",
    "referrals:laboratory-edit": "lg",
    "referrals:refer": "lg",
    "referrals:ship": "lg",
    "referrals:receive": "lg",
    "referrals:withdraw": "lg",
    "billing:publish": "xl",
    "billing:add": "lg",
    "billing:resolve": "lg",
    "billing:new-invoice": "lg",
    "billing:invoice-export": "lg",
    "billing:credit": "lg",
    "reports:recipient-add": "lg",
    "reports:recipient-replace": "lg",
    "reports:recipient-revoke": "lg",
    "reports:delivery-record": "lg",
    "reports:amend": "xl",
    "indicators:recount": "lg",
    "authorizations:grant": "lg",
    "authorizations:withdraw": "lg",
    "authorizations:notice": "lg",
    "runs:create": "lg",
    "runs:add-orders": "lg",
    "runs:add-control": "lg",
    "runs:remove": "lg",
    "runs:enter": "xl",
    "imports:import": "xl",
    "imports:mapping-new": "lg",
    "imports:mapping-edit": "lg",
    "runs:record-controls": "xl",
    "runs:decide": "lg",
    "runs:material-edit": "lg",
    "holds:place": "lg",
    "holds:place-orders": "lg",
    "holds:place-run": "lg",
    "holds:lift": "lg",
    "results:enter": "xl",
    "results:bulk-entry": "xl",
    "results:comment": "lg",
    "results:file-add": "lg",
    "results:image-edit": "lg",
    "results:file-withdraw": "lg",
    "results:complete": "lg",
    "results:case-assign": "lg",
    "results:case-take": "lg",
    "results:preliminary-deadline": "lg",
    "results:case-open": "lg",
    "results:case-summary": "lg",
    "results:case-disposition": "lg",
    "conditions:condition-create": "lg",
    "conditions:condition-revise": "lg",
    "conditions:condition-retire": "lg",
    "conditions:notification-record": "lg",
    "conditions:notification-correct": "lg",
    "conditions:notification-withdraw": "lg",
    "results:record-call": "lg",
    "results:correct-call": "lg",
    "results:snippet-create": "lg",
    "results:snippet-edit": "lg",
    "results:snippet-retire": "lg",
    "exports:target-create": "lg",
    "exports:target-edit": "lg",
    "exports:resend": "lg",
    "announcement-create": "lg",
    "announcement-edit": "lg",
    "lab-profile-edit": "lg",
    "lab-logo-edit": "lg",
    "lab-certificate-create": "lg",
    "lab-certificate-edit": "lg",
    "lab-contact-edit": "lg",
    "session-limits-edit": "lg",
    "second-factor-edit": "lg",
    "assistants:edit": "lg",
    "assistants:client-add": "lg",
    "assistants:client-edit": "lg",
    "assistants:end": "lg",
}


@dataclass(frozen=True)
class FormSurface:
    size: str


def surface_for_request(request):
    """Return presentation metadata for an already resolved request."""
    match = getattr(request, "resolver_match", None)
    size = FORM_SURFACES.get(match.view_name) if match is not None else None
    return FormSurface(size) if size else None


@cache
def form_route_patterns():
    """Return JavaScript-compatible path regexes from Django's canonical routes.

    The current application's converters use regex syntax shared by Python and JS.
    Remove Python's named-group spelling and end anchor before exposing the patterns.
    Callers match URL.pathname, without its query string or fragment.
    """
    result = []

    def visit(resolver, prefix="", namespaces=()):
        for route in resolver.url_patterns:
            regex = route.pattern.regex.pattern.removeprefix("^")
            if isinstance(route, URLResolver):
                child_namespaces = namespaces + ((route.namespace,) if route.namespace else ())
                visit(route, prefix + regex, child_namespaces)
                continue
            name = ":".join((*namespaces, route.name)) if route.name else ""
            if name not in FORM_SURFACES:
                continue
            pattern = re.sub(r"\(\?P<[^>]+>", "(?:", prefix + regex)
            pattern = pattern.replace(r"\Z", "$")
            if not pattern.endswith("$"):
                pattern += "$"
            result.append({"pattern": "^/" + pattern, "size": FORM_SURFACES[name]})

    visit(get_resolver())
    return result
