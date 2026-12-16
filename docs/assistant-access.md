# Assistant access

A laboratory can let people connect an AI assistant to OpenBGA Veterinary LIMS through the Model
Context Protocol (MCP). The assistant acts as the person who approved the connection and as
nobody else. The laboratory decides who may connect and which assistants they may use. The
application calls no AI model itself.

In this release an assistant can ask one thing: whom the connection acts for. The answer gives the
person's name and staff roles, or the client organization of a portal account, the laboratory's
name and the kinds of look-up the connection may use (none yet). Nothing from an accession, an
animal, a specimen, a result or a report leaves the laboratory. Look-ups of records are planned
([roadmap](roadmap.md#assistant-access-mcp-part-2-look-ups)).

## Set up the deployment

1. Set `PUBLIC_URL` to the laboratory's public HTTPS origin, for example `https://lab.example`,
   with no path, query or fragment. It is the OAuth issuer; the server's address is that origin
   followed by `/mcp`. Assistant access needs this setting even where the host supplies an
   address for email links.
2. Serve the application at that origin with the addresses below at its root. With a TLS proxy,
   have it set `X-Forwarded-Proto: https` on secure requests and overwrite any value the visitor
   sent. The protocol and token addresses accept an `Origin` header only when it is exactly the
   configured origin; a client that sends none is accepted.
3. Run with `DEBUG=false`. Configure each proxy, platform access log and monitoring service to
   leave out query strings, headers and bodies on the OAuth and MCP addresses: the authorization
   step carries its parameters in the browser's address. The application's request log records
   the route and the request ID only ([operations](operations.md#logs)).

| Address | What it is |
| --- | --- |
| `/mcp` | The MCP server: one JSON-RPC request per HTTPS POST and one JSON answer, with a bearer access token |
| `/.well-known/oauth-protected-resource/mcp` | Protected resource metadata (RFC 9728) |
| `/.well-known/oauth-authorization-server` | Authorization server metadata (RFC 8414) |
| `/oauth/authorize` | The approval page a person signs in to |
| `/oauth/token` | Exchanges an authorization code, and renews with a refresh token |

While assistant access is off, or `PUBLIC_URL` is not an HTTPS origin, every one of these addresses
answers 404 Not Found. On a sealed public demonstration the operator must also list the exact
client IDs allowed in `ASSISTANT_DEMO_CLIENTS`, separated by commas; an empty list allows none,
and each listed ID must still be allowed by the laboratory's settings.

## Choose who may connect

In **Setup → Assistant access**, an administrator opens **Edit assistant access**. Every change
asks the administrator to confirm it is them, takes a reason and is kept in the page's history
with the values before and after. **Security settings** shows whether assistant access is on and
who last turned it on or off.

| Setting | At the start | What it does |
| --- | --- | --- |
| Enable assistant access | Off | Turning it off ends every connection; turning it on again needs new approvals |
| Staff roles | None | A staff account must hold a selected role directly. An administrator who wants to connect needs a selected role too |
| Allow portal accounts | No | Only portal accounts with current portal access can connect |
| Metadata hosts | None | Hosts whose client ID metadata documents are accepted |
| Maximum lifetime | 30 days | From approval, 1 to 90 days |
| End after inactivity | 7 days | From the last call or the approval, 1 to 30 days |
| Calls per minute | 60 | For each connection |

Nobody can connect until the laboratory names a role (or allows portal accounts) and an assistant.
An assistant is allowed in one of two ways:

| Way | What the administrator gives |
| --- | --- |
| **Add assistant** | A name, the exact public client ID and at least one exact return address. A registration takes precedence over metadata for the same client ID, also while inactive. The client ID cannot be changed later |
| **Metadata hosts** | One exact public DNS name per line. The client ID must then be an HTTPS address with a path on a listed host, on port 443, with no query |

The server fetches a client's metadata document over HTTPS from public addresses only, follows no
redirect and stops at 64 KiB or five seconds. It accepts only public clients that use the
authorization code flow. Return addresses must match exactly, path, query and port included. They
use HTTPS with a DNS name, or for a program on the person's own computer plain HTTP on
`127.0.0.1` or `[::1]` with a fixed port.

A change that narrows access ends the connections it no longer allows: a role or portal accounts
no longer selected, a removed host, a registration made inactive, renamed or without the return
address a connection used, or shorter limits that a connection has already passed. Widening
access again never revives an ended connection.

## How a person connects

1. The person starts the connection in their assistant, which opens the approval page in their
   browser. They sign in as they always do, through single sign-on where their account uses it and
   with the second factor their account needs.
2. The page names the assistant, its client ID, the host the decision goes back to and what the
   assistant will be able to read. It warns when the decision goes back to a program on their own
   computer. The request lasts ten minutes.
3. The person confirms it is them (password and authenticator code as their account has them) and
   selects **Approve connection**, or **Decline**, which needs no confirmation.

The application is the authorization server for this one address. It accepts the authorization
code flow with PKCE (S256) only, matches return addresses exactly and returns the issuer with the
code (RFC 9207). Tokens are issued for this deployment's `/mcp` address (RFC 8707) and refused for
any other. An access token lasts at most 15 minutes. A refresh token is replaced at each use;
presenting a replaced one again, or a used code again, ends the connection. Codes and tokens are kept only as SHA-256
digests. Registration of clients by the clients themselves and tokens copied by hand are not
supported.

## Every call is checked

The server speaks MCP revision 2026-07-28 over HTTPS: one POST, one JSON answer, no session and
no stream. It checks that the request's `Mcp-Method` and `Mcp-Name` headers match its body and that
its `Origin`, if any, is the deployment's. Clients of the earlier revisions that open with an
`initialize` handshake are answered too. Browser cookies are removed before the server reads the
request, so a signed-in browser session is never accepted there.

Each call and renewal is checked as the person stands at that moment. A call gets no answer
(401) and a renewal is refused (400, `invalid_grant`), and the connection ends, when the account is deactivated, no longer holds a role allowed to
connect, has a password marked as compromised, lacks a second factor the laboratory's rule
requires of it, or, for a portal account, when its portal access has ended. The connection also
ends at its next use if, since it was approved, the person's password changed, the account was
deactivated or its password was marked as compromised, even when the account has since been
restored, as these end the person's sessions too. An ended connection is never revived; the
assistant asks for a new approval. A role or portal access removed and given back before the
connection is next used does not end it. A connection past
its lifetime or inactivity limit, or whose assistant is no longer allowed, ends. Only an accepted
request counts as use for the inactivity limit. A connection over its calls per minute gets 429
with `Retry-After: 60`.

## Connections and activity

Each person sees their own connections under **Assistant connections** in the account menu, with
the assistant, the day approved, the last use and when it ends, and ends any of them at once.
Administrators see every connection under **All assistant connections** and end one after
confirming it is them, with a reason.

**Assistant activity** lists, for administrators, every approval, refusal, token exchange,
renewal, ended connection and call: the time, the account, the assistant and connection, the
event, what was asked for by name, the outcome and the request ID. It never holds the content of a
request or of an answer. A request that names neither an account nor a connection, such as one
with an unknown token, is not kept there, since anyone can send one; the request log has it. Nor
is a code or token of a connection that has already ended, whose ending is recorded. A refused or
rate-limited call, and a refused token exchange or renewal, is kept once a minute for each
connection and outcome; repeats within that minute are left to the request log. The list filters by person, assistant, event, outcome and date, and
**Export CSV** downloads the same rows. The database refuses to change or delete an activity
record, an ended connection or the terms a connection was approved on.
