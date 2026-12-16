"""Reject oversized declared bodies before CSRF or views parse uploaded data.

This is a Content-Length guard, not a streaming limit. The HTTP server/proxy must
also bound bodies with missing or inaccurate lengths before passing them to Django.
A non-empty length containing anything but ASCII digits is refused with HTTP 400.

Django's DATA_UPLOAD_MAX_NUMBER_FIELDS is one number for every form. A form whose field count
follows its record (lines on an order, selected revisions in a call) names in FIELD_LIMITS
a function of the request and the route's keyword arguments giving the most fields
that record's form posts for that caller: None unless the caller may use the form (a cheap access
decision on the signed-in account, first) and the record takes that form now (an order open for
entry), and never above FIELDS_CAP. For a URL-encoded POST to such a
route this middleware reads the form itself in process_view (after authentication, before CSRF's
own process_view reads it), with that limit when it is the higher; every other request, every
other caller, and a multipart body keep the setting.
"""

from urllib.parse import parse_qsl

from django.conf import settings
from django.core.exceptions import TooManyFieldsSent
from django.http import HttpResponse, QueryDict
from django.utils.cache import add_never_cache_headers
from django.utils.datastructures import MultiValueDict
from django.utils.module_loading import import_string

# By URL name, the dotted path of a function of (request, **the route's keyword arguments): the
# most fields that record's form posts for that caller, or None (a caller who may not use the
# form, or an unknown record: the setting applies).
FIELD_LIMITS = {
    "results:enter": "results.forms.posted_fields",
    "results:record-call": "results.call_forms.posted_fields",
    "results:correct-call": "results.call_forms.posted_fields",
    "reports:amend": "reports.amendment_forms.posted_fields",
    "billing:publish": "billing.forms.posted_fields",
}
# Whatever a route's function says, no form is read with more fields than this.
FIELDS_CAP = 20_000

# The largest supported upload is 10 MiB; leave room for multipart/form fields.
DEFAULT_MAX_REQUEST_BODY_BYTES = 12 * 1024 * 1024


class RequestBodyLimitMiddleware:
    """Place after request logging and before any middleware that can read the body."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.limit = str(
            getattr(settings, "MAX_REQUEST_BODY_BYTES", DEFAULT_MAX_REQUEST_BODY_BYTES)
        )

    def __call__(self, request):
        length = request.META.get("CONTENT_LENGTH", "")
        if length and not (length.isascii() and length.isdigit()):
            return _refusal("The request length is invalid. Reload the page and try again.\n", 400)
        length = length.lstrip("0")
        # Compare decimal text so even a declared length with thousands of digits
        # can be rejected without Python's integer-string conversion limit.
        if len(length) > len(self.limit) or (
            len(length) == len(self.limit) and length > self.limit
        ):
            return _refusal(
                "Request body is too large. Reduce the upload or form data and try again.\n", 413
            )
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        """After authentication and before CSRF reads the body: a registered route's form."""
        _read_form(request)
        return None


def _field_limit(request):
    """The field limit of the route `request` posts to, when it is above the setting, or None."""
    if request.method != "POST" or request.content_type != "application/x-www-form-urlencoded":
        return None
    match = getattr(request, "resolver_match", None)
    path = FIELD_LIMITS.get(match.view_name) if match is not None else None
    default = settings.DATA_UPLOAD_MAX_NUMBER_FIELDS
    if path is None or default is None or hasattr(request, "_post"):
        return None
    limit = import_string(path)(request, **match.kwargs)
    if limit is None:
        return None
    limit = min(limit, FIELDS_CAP)
    return limit if limit > default else None


def _read_form(request):
    """Read a URL-encoded form with its route's own field limit (as Django's QueryDict does with
    the setting's): a form over it is refused as Django refuses one over the setting (400)."""
    limit = _field_limit(request)
    if limit is None:
        return
    encoding = request.encoding or settings.DEFAULT_CHARSET
    body = request.body
    try:
        text = body.decode(encoding)
    except UnicodeDecodeError:
        text = body.decode("iso-8859-1")
    try:
        pairs = parse_qsl(text, keep_blank_values=True, encoding=encoding, max_num_fields=limit)
    except ValueError as exc:
        raise TooManyFieldsSent(
            "The number of POST parameters exceeded the most this form posts."
        ) from exc
    data = QueryDict(mutable=True, encoding=encoding)
    for key, value in pairs:
        data.appendlist(key, value)
    data._mutable = False
    request._post, request._files = data, MultiValueDict()


def _refusal(text, status):
    """A refusal that precedes every other middleware: never stored (a module address's
    responses never are, and this one is decided before the address is known)."""
    response = HttpResponse(text, status=status, content_type="text/plain; charset=utf-8")
    add_never_cache_headers(response)
    return response
