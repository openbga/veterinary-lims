---
date: 2026-12-08
type: added
impact: high
title: Sign in through the laboratory's own single sign-on
---
Where the laboratory sets up its OpenID Connect provider, staff can sign in with **Sign in with**
the provider's name on the sign-in page. Each staff member links their own account first, from
Single sign-on in the account menu: they confirm it is them, then sign in once at the provider. No
one else can link a person's account, and the provider never creates an account or gives a role.
The account's authenticator app is still asked for after the provider, and sessions follow the
laboratory's session limits, Where you are signed in and Sign-in history, which names single
sign-on. A person unlinks their account on the same page; a superuser can unlink it, with a
reason, on the account's page in the admin console. Linking, unlinking and each sign-in this way
are kept in the audit history. Client portal accounts sign in with their password. Security
settings shows whether single sign-on is on. The public demonstration has no provider, so it shows
single sign-on as not configured.

## Technical notes

Off unless `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` are all set (setting only some
stops start-up). Optional: `OIDC_PROVIDER_NAME`, `OIDC_SCOPES`, `OIDC_TOKEN_AUTH_METHOD`,
`OIDC_PROMPT`, `OIDC_ENDPOINT_HOSTS` and `OIDC_SECOND_FACTOR_AT_PROVIDER` (default `false`); see
Single sign-on in docs/operations.md. Register `https://<host>/accounts/single-sign-on/callback/`
at the provider as a confidential client with PKCE. New dependencies: Authlib (with joserfc) and
Requests (with urllib3, idna, charset-normalizer and certifi). Migration
`accounts.0004_single_sign_on` adds the table `accounts_singlesignonlink` with database rules that
refuse deleting a link or changing what it links, and adds the new sign-in factors to the choices
of the session and sign-in history columns; it changes no existing row. Unapplying it is refused
while any link, or any audit event of single sign-on, exists; an empty database unapplies cleanly.
