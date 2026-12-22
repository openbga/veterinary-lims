from django.conf import settings
from django.contrib import admin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, resolve_url
from django.urls import include, path
from django.views.decorators.cache import never_cache

from accounts import compromised, enrolment, session_views, single_sign_on_views
from core import (
    announcement_views,
    history_views,
    lab_profile_views,
    language_views,
    lookups,
    preferences,
    security_settings_views,
    views,
)


@never_cache
def admin_login(request, extra_context=None):
    """Send admin sign-in to the application's sign-in page.

    Django's own admin login accepts a password alone, so it would skip the sign-in rate limits
    and an enrolled second factor. It is never called: anonymous visitors go to the normal
    sign-in, and a signed-in account either may use the admin or is refused.
    """
    if not request.user.is_authenticated:
        target = request.GET.get("next") or resolve_url("admin:index")
        return redirect_to_login(target, resolve_url(settings.LOGIN_URL))
    if request.user.is_active and request.user.is_staff:
        return redirect("admin:index")
    raise PermissionDenied


admin.site.login = admin_login

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("health/", views.health, name="health"),
    path("whats-new/", views.whats_new, name="whats-new"),
    path("account/session/", session_views.session_status, name="account-session"),
    path(
        "account/session/continue/",
        session_views.session_continue,
        name="account-session-continue",
    ),
    path("account/session/keep/", session_views.keep_typing, name="account-session-keep"),
    path("account/second-factor/", enrolment.enrolment_page, name="account-second-factor"),
    path("account/new-password/", compromised.new_password_page, name="account-new-password"),
    path("account/sessions/", session_views.sessions_page, name="account-sessions"),
    path("account/sign-ins/", session_views.sign_in_history_page, name="account-sign-ins"),
    path("account/language/", language_views.language_page, name="account-language"),
    # Single sign-on (accounts.single_sign_on): routes matched only while it is configured.
    single_sign_on_views.configured_path(
        "account/single-sign-on/",
        single_sign_on_views.single_sign_on_page,
        name="account-single-sign-on",
    ),
    single_sign_on_views.configured_path(
        "accounts/single-sign-on/",
        single_sign_on_views.sign_in_start,
        name="account-sso-start",
    ),
    single_sign_on_views.configured_path(
        "accounts/single-sign-on/callback/",
        single_sign_on_views.callback,
        name="account-sso-callback",
    ),
    path(
        "account/sessions/others/sign-out/",
        session_views.sign_out_other_sessions,
        name="account-sessions-sign-out-others",
    ),
    path(
        "account/sessions/<uuid:session_id>/sign-out/",
        session_views.sign_out_session,
        name="account-session-sign-out",
    ),
    path("lab/record-retention/", views.record_retention, name="record-retention"),
    path("lab/announcements/", announcement_views.announcement_list, name="announcement-list"),
    path(
        "lab/announcements/new/",
        announcement_views.announcement_edit,
        name="announcement-create",
    ),
    path(
        "lab/announcements/<int:pk>/",
        announcement_views.announcement_edit,
        name="announcement-edit",
    ),
    path(
        "lab/announcements/<int:pk>/withdraw/",
        announcement_views.announcement_withdraw,
        name="announcement-withdraw",
    ),
    path("lab/export-outbox/", include("exports.urls")),
    path("lab/scheduled-jobs/", include("jobs.urls")),
    path("lab/profile/", lab_profile_views.lab_profile, name="lab-profile"),
    path("lab/profile/edit/", lab_profile_views.lab_profile_edit, name="lab-profile-edit"),
    path("lab/profile/logo/", lab_profile_views.lab_logo_edit, name="lab-logo-edit"),
    path("lab/profile/logo/remove/", lab_profile_views.lab_logo_remove, name="lab-logo-remove"),
    path(
        "lab/profile/logo/<str:sha256>/",
        lab_profile_views.lab_logo_image,
        name="lab-logo-image",
    ),
    path(
        "lab/profile/certificates/new/",
        lab_profile_views.lab_certificate_edit,
        name="lab-certificate-create",
    ),
    path(
        "lab/profile/certificates/<int:pk>/",
        lab_profile_views.lab_certificate_edit,
        name="lab-certificate-edit",
    ),
    path(
        "lab/profile/certificates/<int:pk>/remove/",
        lab_profile_views.lab_certificate_remove,
        name="lab-certificate-remove",
    ),
    path(
        "lab/contacts/<slug:kind>/",
        lab_profile_views.lab_contact_edit,
        name="lab-contact-edit",
    ),
    path(
        "lab/security/",
        security_settings_views.security_settings_page,
        name="security-settings",
    ),
    path(
        "lab/security/second-factor/",
        security_settings_views.second_factor_edit,
        name="second-factor-edit",
    ),
    path(
        "lab/security/sessions/<slug:audience>/",
        security_settings_views.session_limits_edit,
        name="session-limits-edit",
    ),
    path("ready/", views.ready, name="ready"),
    path("lookups/<slug:name>/", lookups.lookup, name="lookup"),
    path("preferences/", preferences.preference, name="preference"),
    path("preferences/history-order/", history_views.history_order, name="history-order"),
    # allauth's pages that change the person's sign-in factors, at its paths and names, with the
    # audit event and the email notice in the change's transaction (accounts.mfa_views).
    path("accounts/2fa/", include("accounts.mfa_urls")),
    path("accounts/", include("allauth.urls")),
    path("admin/", admin.site.urls),
    path("clients/", include("clients.urls")),
    path("species/", include("animals.urls")),
    path("", include("catalog.urls")),
    path("animals/", include("animals.record_urls")),
    path("accessions/", include("accessions.urls")),
    path("code-maps/", include("terminology.urls")),
    path("external-identifiers/", include("external_ids.urls")),
    path("turnaround/", include("turnaround.urls")),
    path("indicators/", include("indicators.urls")),
    path("authorizations/", include("authorizations.urls")),
    path("results/", include("results.urls")),
    path("portal/", include("clients.portal_urls")),
    path("portal/", include("reports.portal_urls")),
    path("portal/", include("billing.portal_urls")),
    path("attachments/", include("attachments.urls")),
    path("labels/", include("labels.urls")),
    path("reports/", include("reports.urls")),
    path("submissions/", include("submissions.urls")),
    path("portal/requests/", include("submissions.portal_urls")),
    path("conditions/", include("conditions.urls")),
    path("retention/", include("retention.urls")),
    path("custody/", include("custody.urls")),
    # Assistant access: the protocol's and OAuth's own addresses at the root, as they must be,
    # and its pages under lab/ and account/ (assistants.middleware hides them while off).
    path("", include("assistants.urls")),
    path("referrals/", include("referrals.urls")),
    path("billing/", include("billing.urls")),
    path("runs/", include("runs.urls")),
    path("holds/", include("holds.urls")),
    path("imports/", include("imports.urls")),
]
