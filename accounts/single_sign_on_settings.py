"""The checks on single sign-on's deployment settings (config/settings.py), made when the settings
load, and the address rules the provider's endpoints must keep (accounts.single_sign_on).

Standard library only: config/settings.py calls check_settings while Django is still loading.
"""

import re
from urllib.parse import urlsplit

AUTH_METHODS = frozenset({"client_secret_basic", "client_secret_post"})
# The prompt values a sign-in may send (OpenID Connect Core 1.0 section 3.1.2.1); "none" would
# never show the provider's sign-in, so it is not one of them.
PROMPTS = frozenset({"login", "consent", "select_account"})
ISSUER_LENGTH = 255
# A host name as DNS writes it: labels of letters, digits and hyphens.
HOST = re.compile(
    r"(?=.{1,253}\Z)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*"
)
LOOPBACK = frozenset({"localhost", "127.0.0.1"})


def secure_url(value):
    """Whether `value` is an absolute https URL with a host, no user information and no fragment
    (plain http only on this machine's loopback address, for a provider beside the application)."""
    if not isinstance(value, str) or not value or len(value) > 2048:
        return False
    try:
        url = urlsplit(value)
        url.port  # noqa: B018 - raises ValueError for a port that is not a number
    except ValueError:
        return False
    # "#" itself, even with nothing after it, is a fragment.
    if not url.hostname or url.username is not None or url.password is not None or "#" in value:
        return False
    return url.scheme == "https" or (url.scheme == "http" and url.hostname in LOOPBACK)


def check_settings(*, issuer, scopes, auth_method, prompt, hosts):
    """Raise RuntimeError, naming the setting, for a configuration single sign-on cannot use."""
    if len(issuer) > ISSUER_LENGTH or not secure_url(issuer) or "?" in issuer:
        raise RuntimeError(
            "OIDC_ISSUER must be an https address without a query or fragment, at most "
            f"{ISSUER_LENGTH} characters (http only on localhost)."
        )
    if "openid" not in scopes:
        raise RuntimeError("OIDC_SCOPES must include openid.")
    if auth_method not in AUTH_METHODS:
        raise RuntimeError(
            "OIDC_TOKEN_AUTH_METHOD must be client_secret_basic or client_secret_post."
        )
    if not set(prompt.split()) <= PROMPTS:
        raise RuntimeError("OIDC_PROMPT may hold only login, consent and select_account.")
    for host in hosts:
        if not HOST.fullmatch(host):
            raise RuntimeError(
                f"OIDC_ENDPOINT_HOSTS holds a value that is not a host name: {host!r}."
            )
