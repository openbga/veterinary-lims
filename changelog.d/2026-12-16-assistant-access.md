---
date: 2026-12-16
type: added
impact: high
title: Connect an AI assistant that acts as you
area: Assistant access
link: assistants:settings
---
Administrators can turn on assistant access in Setup > Assistant access. It starts off and nobody
can connect until they choose the staff roles or portal accounts allowed and the assistants, by
registering one with its exact return addresses or by accepting the hosts of client metadata
documents. They also set how long a connection lasts, when an unused one ends and how many calls it
may make a minute. Every change asks the administrator to confirm it is them, takes a reason and is
kept in the page's history, and Security settings shows whether assistant access is on and who
turned it on or off.

A person then connects an AI assistant through the Model Context Protocol. They sign in as usual,
confirm it is them and approve a page that names the assistant and where the decision goes back to,
with a warning when that is a program on their own computer. The assistant acts as them and nobody
else. In this release it can ask only whom it acts for: their name and roles or organization, the
laboratory's name and the kinds of look-up it may use. Nothing from an accession or any other record
leaves. Every call is checked against the account as it stands then. A connection the person can no
longer use ends, and so does one whose person changed their password or was deactivated or marked
compromised since approving it. **Assistant connections** in the account menu lists a person's
connections and ends any of them. Administrators end anyone's connection with a reason and list and
export every approval, refusal, renewal, end and call under **Assistant activity**, without the
content of what was asked or answered. A refused or rate-limited call, exchange or renewal is kept once a
minute for each connection.

## Technical notes

Assistant access needs `PUBLIC_URL` set to the laboratory's public HTTPS origin, with no path; the
server is `<PUBLIC_URL>/mcp`, and `/oauth/authorize`, `/oauth/token`,
`/.well-known/oauth-protected-resource/mcp` and `/.well-known/oauth-authorization-server` answer
404 while it is off. Keep query strings, headers and bodies on those addresses out of proxy and
platform logs. A sealed public demonstration allows only the client IDs listed in the new optional
setting `ASSISTANT_DEMO_CLIENTS` (comma-separated). The new `assistants` app adds migrations
`assistants.0001_initial` and `assistants.0002_protect_history` (database rules that keep the
activity record and the terms of each approval unchanged); unapplying them is refused once a
setting, a registration, a connection or an activity record exists. A new middleware,
`assistants.middleware.ProtocolBoundaryMiddleware`, sits before the security middleware. No new
dependencies. See docs/assistant-access.md.
