"""The language of the interface: each person's own choice, English until they make one.

A person chooses on the Language page (core.language_views), reached from the user menu, and the
choice is kept with their other presentation preferences (core.preferences, key LANGUAGE_KEY), so
it follows them to any workstation and never to the next person on a shared one. A shared
demonstration account, which anyone can sign in to, keeps it in the browser's session. Visitors
who are not signed in, and people who have not chosen, get English; the browser's language is not
read.

The choice changes words only: what a person may open, and every record and identifier, stay as they
are. The catalogues in locale/ translate the application's frame (top bar, menus, navigation, shared
form and list parts and notices, a History panel's tools, the warning before an automatic sign-out,
the notice on typing given back, what the browser says about a request, and the words of date
fields, choice and file pickers and search boxes), the error pages, this page, the staff Dashboard
(core.dashboards), Accessions list, Specimens list with a specimen's page, the forms of received,
derived and pooled specimens and Receipt decisions (accessions.specimen_wording), Worklists and
section worklists and Pathology cases (accessions.wording), Turnaround and Monthly turnaround,
Result entry with each section's list, Review results, Returned results, Critical results without a
call, Client organizations with an organization's page, timeline and form and the forms of its
sites, contacts, portal access, groups, animals and animals' identifiers, a group's page, an
animal's page and the Species list with a species' page and the forms of species and breeds
(clients.wording, animals.wording), an external identifier's page and forms, Find by identifier and
the External systems list with a system's page and form (external_ids.wording), Submission requests
(submissions.selectors) with a request's page (submissions.comparison), Report deliveries
(reports.deliveries), Send-outs (accessions.wording) with an order's referral and its forms
(referrals.wording), Referral laboratories with a laboratory's page (referrals.history) and form,
Holds with a hold's page and forms, Affected reports with a version's recipients (reports.display),
Runs with a run's page and forms (runs.wording), Control materials with their forms, the client
portal's home, Requests (with a request's page and New request), Reports, submission, Invoices and
Preferences pages, each account's own session, sign-in history, Single sign-on and held sign-in
pages (accounts.single_sign_on_views, accounts.compromised, accounts.enrolment) with the password
rule, django-allauth's pages for a signed-in person (accounts.allauth_messages), the pages where an
assistant is approved, listed and ended (assistants.consent, assistants.connection_views), and the
email notices and django-allauth's emails (a sign-in code, a password reset link), which are worded
in the receiving account's language (of_account, accounts.adapter); text a catalogue leaves out is
shown in English. Arabic and Urdu are written right to left, and the frame mirrors for them
(templates/layouts/document.html).
"""

from django.conf import settings
from django.utils import translation

from core import preferences

LANGUAGE_KEY = preferences.LANGUAGE_KEY
DEFAULT = "en"


def codes():
    """The codes a person can choose, in the order the page lists them (settings.LANGUAGES)."""
    return [code for code, _name in settings.LANGUAGES]


def valid(value):
    """Whether `value` is a code a person can choose."""
    return isinstance(value, str) and value in codes()


# Where a shared demonstration account keeps the choice instead (accounts.middleware): anyone can
# sign in to it, so a choice kept with the account would change the language of every visitor.
SESSION_KEY = "vr_language"


def _shared(user):
    return bool(getattr(user, "credentials_locked", False))


def chosen(request):
    """The signed-in person's chosen language code, or None (English): read with the request's
    other preferences, once; for a shared demonstration account, from this browser's session."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return None
    if _shared(user):
        code = request.session.get(SESSION_KEY)
        return code if valid(code) and code != DEFAULT else None
    return preferences.for_request(request).get(LANGUAGE_KEY)


def of_account(user):
    """The language `user`'s account keeps (an account or its id), DEFAULT when none: for email
    notices, which are worded away from any request (jobs.outbox). A shared demonstration account
    keeps its choice in one browser's session, so its notices are in English."""
    pk = getattr(user, "pk", user)
    if pk is None:
        return DEFAULT
    value = (
        preferences.UserPreference.objects.filter(
            user_id=pk, key=LANGUAGE_KEY, user__credentials_locked=False
        )
        .values_list("value", flat=True)
        .first()
    )
    return preferences.clean(LANGUAGE_KEY, value) or DEFAULT


def save(request, code):
    """Store `code` as the signed-in person's language; English stores nothing. A shared
    demonstration account keeps it in this browser's session only. Raises ValueError for a code
    that cannot be chosen."""
    if not valid(code):
        raise ValueError("Choose one of the listed languages.")
    if _shared(request.user):
        if code == DEFAULT:
            request.session.pop(SESSION_KEY, None)
        else:
            request.session[SESSION_KEY] = code
        return
    preferences.save(request, LANGUAGE_KEY, None if code == DEFAULT else code)


class LanguageMiddleware:
    """Answer each request in the signed-in person's chosen language, English otherwise.

    After authentication, which tells whose choice it is. The language is active while the
    view and the layers inside this one run, and English is put back once the answer is ready,
    so nothing that runs later in the same thread (an outer layer, the next request) inherits
    it. A page names its language in Content-Language.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        code = chosen(request) or DEFAULT
        translation.activate(code)
        request.LANGUAGE_CODE = code
        try:
            response = self.get_response(request)
        finally:
            translation.deactivate()
        # Pages only: a file, a download or JSON is the same whoever asked for it.
        if response.get("Content-Type", "").startswith("text/html"):
            response.headers.setdefault("Content-Language", code)
        return response
