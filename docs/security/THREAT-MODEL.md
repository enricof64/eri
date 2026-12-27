# ERI threat model

Who could hurt an ERI installation, what they would go after, and which line of code or
which test stands in the way. It is one page you can cite: every adversary has an ID
(`A1`...), every claim has an ID (`C1`...), and every claim says where it is enforced,
what proves it, and what it does **not** cover. IDs are stable: a retired item is marked
retired, never renumbered, so a review, an ADR or a PR can say "C7" and mean the same
thing next year.

Scope: the stack in this repository run with the default Compose file on one machine
that its owner controls, with the web and mobile apps as clients. Related reading:
[`docs/dev/security.md`](../dev/security.md) (the rules a change must follow),
[`SECURITY.md`](../../SECURITY.md) (how to report), the dated review
[`2026-11-16-review-of-the-day.md`](2026-11-16-review-of-the-day.md), and
[privacy and security](../privacy-and-security.md) (what leaves the machine).

This document describes the code at the time it was written. Where the code and this page
disagree, the code is right: fix the page in the same PR.

## What is being protected

| Asset | Where it lives | Why it matters |
|---|---|---|
| Personal data of every person on the install: memories, documents, mail, health, money, location | PostgreSQL/pgvector, the Markdown mirror, the conversation store | The product exists to hold it |
| Credentials a person pastes in (service tokens, mail passwords, model API keys) | Encrypted columns (`connector_crypto`), `MCP_SECRET_KEY_FILE`, key files | A leak is a leak at the third party too |
| The authority to act: sending, deleting, paying, running on the host | Approvals, the broker's signing key, the operations token | A wrong action is not undone by restoring a backup |
| The host itself and the LAN behind it | Docker, the network | A foothold here reaches everything above |

## Trust boundaries

1. **Internet or LAN to the edge** (reverse proxy, OIDC proxy). Everything past it is reached with a bearer token (`sbmcp_*`) or a proxy-vouched identity.
2. **Person to person** inside one install. People share a server, not data (SPEC §31).
3. **brain-assist to a tool server** (OpenAPI/MCP): a signed identity goes out, a person's connector secrets go only to servers the operator trusts.
4. **The model to the world.** What the model reads (mail, web pages, documents, tool output) is not instructions; what it asks for (a write, a send) is a request, not an act.
5. **A file or a page from outside to a parser or a browser**: separate containers with no route to the rest.

## Adversaries

The ID says who; "can" says what they start with. Nobody here is assumed to break
cryptography or the Linux kernel.

| ID | Adversary | Can | Cannot |
|---|---|---|---|
| A1 | Anonymous network attacker (reaches an exposed port) | send any request, spray tokens, scan routes | present a valid token |
| A2 | A person on the same install (a household member, a colleague) | use their own token and every API with it | read or write another person's data without a grant |
| A3 | Holder of a leaked or stolen token | everything that token's scope allows, until it is revoked | exceed the token's scope; keep access past revocation (cache TTL 60 s) |
| A4 | Author of content the assistant reads (a sender of mail, a web page, a document, a tool's output) | put text in front of the model | speak as the owner; approve anything |
| A5 | A malicious or compromised third-party tool server (MCP/OpenAPI) | return anything, change its tools between calls, ask for connector secrets | receive secrets it did not declare or the operator did not trust |
| A6 | Sender of a hostile file (attachment, import archive, uploaded document) | exploit a parser, carry text aimed at the model | have an agent open the file |
| A7 | A prompt-injected agent (the model itself, steered by A4) | choose tool calls and their arguments | pass an approval; widen a policy; read another person's data |
| A8 | Someone with read access to backups, a database dump or logs | read stored rows and log lines | read connector secrets without the key file |
| A9 | A compromised container (renderer, code sandbox, converter) | run code in that container | reach the LAN, other containers or credentials outside it |
| A10 | A malicious contributor or dependency | land code through a PR or a package | merge without CI and a review; ship an unpinned image |

## Claims

Status: **held** = enforced in code and covered by a test; **partial** = enforced, with a
named gap; **open** = a known hole, tracked. "Test" paths are relative to the repository root.

| ID | Claim | Stops | Enforced in | Proof | Does not cover |
|---|---|---|---|---|---|
| C1 | Every route of `eri-brain-api` and `eri-rag-api` needs a valid token whose scope covers the route; the default mode is `enforce`. | A1 | `shared/rest_auth.py` (one global middleware, no per-route decorator) | `tests/test_rest_auth_default.py`, `tests/test_rest_auth_flood.py` | The few public paths (`/health`, `/v1/about`, `eri-brain-api` token verify, `/metrics`); `REST_AUTH_MODE=log\|off` is an operator choice. **partial** |
| C2 | A flood of invalid tokens cannot grow memory, cannot lock valid users out, and unknown tokens are throttled per client address. | A1 | `brain-assist/assist/auth.py` (bounded LRU grant and denial tables, `FailureWindow`, `ASSIST_AUTH_FAIL_LIMIT`); `shared/rest_auth.py` | `tests/test_rest_auth_flood.py`, `brain-assist/tests/test_auth.py` | Distributed sprays from many addresses; behind a proxy without `ASSIST_TRUSTED_PROXIES` the address is the proxy's. **partial** |
| C3 | *Reserved* for per-person request budgets (tiered rate limits), added with their own PR so the claim and its proof land together. | | | | | open |
| C4 | A request acts for the caller only: identity comes from the verified token or the proxy-vouched identity, never from a parameter, a prompt or an unsigned header. | A2 | `packages/brain_core/auth/`, `Principal.ensure` in `brain-assist/assist/auth.py`; the OIDC header is read only when `BRAIN_TRUST_IDENTITY_HEADER=1` (default `0`) | `brain-assist/tests/test_multiuser_scopes.py`, `brain-assist/tests/test_scope.py`, `brain-assist/tests/test_cross_site_authority.py` | A misconfigured proxy that forwards a forged identity header with the proxy secret known. **held** |
| C5 | Reading is wider than writing: a `reader` grant never allows a write or a delete, and grants are not transitive. | A2 | `Principal.writable`, `writable_scopes()` in `brain-assist/assist/auth.py` | `brain-assist/tests/test_multiuser_scopes.py` | Shared-scope content is visible to every member by design. **held** |
| C6 | A person's live external services (mail, finance, health, location) are never reachable through someone else's grant. | A2 | `Principal.ensure_own` | `brain-assist/tests/test_multiuser_scopes.py` | A person who deliberately shares a connection (`shared_with`). **held** |
| C7 | Connector secrets are encrypted at rest with AES-256-GCM, bound to (owner, row, field); a ciphertext moved to another row does not decrypt. | A8 | `packages/brain_core/connector_crypto.py`, key from `CONNECTOR_KEY_FILE` | `packages/brain_core/test_connector_crypto.py`, `eri-brain-api/tests/test_connector_crypto_api.py` | A reader of the running process or of the key file; secrets in memory while in use. **partial** |
| C8 | Tokens are stored only as SHA-256; the plaintext leaves the process never (brain-assist sends the hash to verify). | A8, A3 | `brain-assist/assist/auth.py` `verify_token`; eri-brain-api token store | `brain-assist/tests/test_auth.py` | A token copied from a client device. **held** |
| C9 | A tool server receives a signed, short-lived identity (Ed25519, audience-bound) and only the connector secrets it declares and the operator trusts. | A5, A2 | `packages/brain_core/broker.py`, `MCP_BROKER_TRUSTED` | `packages/brain_core/test_broker.py`, `brain-assist/tests/test_broker.py` | A trusted server that misuses what it was given. **partial** |
| C10 | Outbound URLs from users, connectors or documents are fetched only after resolution to a public address, with the connection pinned to the vetted IP, no redirects and metadata addresses always blocked. | A4, A5, A7 | `packages/brain_core/netguard.py` (re-exported by `brain-assist/assist/mcp_client/netguard.py`); the browser's egress proxy | `packages/brain_core/test_netguard_cache.py`, `tests/test_infra_security.py` | A new fetch path that forgets to call the guard: this is the rule a reviewer checks. **partial** |
| C11 | A write runs only after an approval from the owner's approver; a "yes" typed in chat is not an approval. | A4, A7 | `brain-assist/assist/approvals.py`, two-step drafts with `confirm_id` | `brain-assist/tests/test_approvals.py`, `brain-assist/tests/test_web_approvals.py` | Tools the owner marked `trusted`; an approval screen the person taps through without reading. **partial** |
| C12 | The approval policy is a table, never a model: it does not read labels, bodies or tool output, a tool argument cannot widen it, `auto` needs a read-only declaration, and the server-action, code and browser kinds are always asked. | A7 | `brain-assist/assist/approval_policy.py` | `brain-assist/tests/test_approval_policy.py` | Argument-carried exfiltration through an `auto` read tool, and a tool that changes meaning under the same name (see Known gaps G2, G3). **partial** |
| C13 | Text from outside the owner (mail, web, documents, tool output, recalled memories) reaches the model wrapped as data with its provenance, with the closing tag neutralised. | A4, A7 | `brain-assist/assist/untrusted.py` `wrap_untrusted` | `brain-assist/tests/test_fastlane_memories_untrusted.py`, `brain-assist/tests/test_harness_untrusted_authz.py` | Wrapping lowers the odds; it cannot make a model obey. The real barrier is C11, not C13. **partial** |
| C14 | The agent never opens an attachment. A file goes through size cap, quarantine, name and magic-byte policy (before the antivirus), clamd, a one-shot sandbox container, schema validation and an audit line; the agent gets a safe extract marked untrusted. | A6, A9 | `attachment-gate/`, `attachment-sandbox/`, `packages/brain_core/attachments/` | `attachment-gate/tests/test_server.py`, `packages/brain_core/test_attachments.py` | The gate is off until configured; clamd signature coverage. **partial** |
| C15 | The browser runs in its own container on an internal network; every request goes through one egress proxy that refuses non-public addresses; the policy is code in brain-assist and consequential steps ask the phone. | A4, A9 | `browser-agent/`, `docs/adr/0009-browser-agent-sandbox-and-approvals.md`, `brain-assist/assist/browser/policy.py` | `browser-agent/tests/`, `brain-assist/tests/test_approval_policy.py` | Anything the person approves. **partial** |
| C16 | ERI Code never holds credentials: pushes run in the runner, the MCP bearer is added by the egress proxy, and the runner refuses to start a session in the wrong network regime. | A7, A9 | `code-runner/`, `code-docker-proxy/`, ADR 0004, ADR 0005 | `code-runner/tests/test_policy.py`, `code-runner/tests/test_policy_golden.py` | Code a person approves for execution on the host. **partial** |
| C17 | Secrets do not reach logs or URLs: tool logs drop secret-looking argument names, no `print`, secret scanning on every PR. | A8, A10 | `brain-assist/assist/toollog.py`, gitleaks in CI, `docs/dev/security.md` section 3 | `tests/test_infra_security.py` | A secret under an innocent argument name. **partial** |
| C18 | No real personal data enters the repository, commits or PR text. | A10 | `privacy-guard` (git and agent hooks, runner, required CI check) | `tests/test_privacy_guard.py`, `tests/test_privacy_guard_hook.py`, `tests/test_privacy_guard_prepublish.py` | Data that matches no rule and is not on the owner's blocklist. **partial** |
| C19 | Nothing installed by an image or a workflow floats: base images, packages and actions are pinned and hashed; every `runs-on` has a fork guard and `pull_request_target` is not used. | A10 | `.github/scripts/pin-check.py`, `.github/scripts/runner-guard-check.py`, [`docs/dev/pinning.md`](../dev/pinning.md) | the checks themselves, run in `checks.yml` | A compromised upstream release that is pinned before it is found out. **partial** |
| C20 | The interactive API documentation, which maps every route, is off unless `ERI_API_DOCS=1`; responses carry `nosniff` and no-referrer. | A1 | `brain-assist/assist/secure_defaults.py` | `brain-assist/tests/test_secure_defaults.py`, `tests/test_secure_defaults.py` | Clickjacking: `X-Frame-Options` is left off on purpose because artifacts render in frames. **partial** |
| C21 | After a private read in a turn the web egress tools stay refused; the one exception, `public_web_search` (off by default, `PUBLIC_SEARCH_SUBAGENT`), runs no model and sees no private context, and its query is checked by code: never an address, number, key or parameterised link; names and numbers only if the owner typed them in this conversation, otherwise the exact text goes to the owner for a yes in a later message. Results are untrusted data and the refusal of the other egress tools is unchanged. | A4, A7 | `brain-assist/assist/public_search.py`, `brain-assist/assist/egress.py` | `brain-assist/tests/test_public_search.py`, `brain-assist/tests/test_private_read_egress.py` | A word from context that reached the model without a tool call (prefetched memories) is only caught if capitalised (bounded by length and count limits). **partial** |

## Known gaps

These are not hidden: each is in the dated review or is a limit stated above. Closing one
means changing its row in the table and adding a regression test, not editing this list away.

| ID | Gap | Affects | Status |
|---|---|---|---|
| G1 | `/health` and `/health/deep` answer without a token and expose activity counters. Harmless unless the edge publishes them. | A1, C1 | Needs the owner's edge check (review F3) |
| G2 | An `auto` rule is keyed by tool name, not by the tool's schema; a server that changes a tool keeps the rule. | A5, C12 | Plausible, no fix yet (review F5) |
| G3 | An `auto` read tool lets a prompt-injected model carry data in its arguments (a search query to an external service). | A7, C12 | Plausible; `auto` on an external-service tool is an egress decision (review F6) |
| G4 | The onboarding import filter is lexical; a paraphrased instruction passes as a candidate. Nothing is saved without a per-item choice. | A4, C13 | Mitigated, residual (review F7) |
| G5 | An authenticated person has no general request budget yet (only per-feature limits and the invalid-token throttle). | A3, A7, C3 | Open; being closed by the tiered limiter |
| G6 | No single place records which attacks were tried and now fail; the proof column is mostly ordinary tests, not attack regressions. | all | Direction below |

## Out of scope

- The operator's own machine, the host OS, Docker and the network the install sits on. The host user who can read the key files **is** the owner.
- Third-party services chosen by the owner (a cloud model, a mail provider): what they do with the data they are sent is theirs. The table in [privacy and security](../privacy-and-security.md) lists what is sent.
- Physical access to a client device, and malware on it.
- Denial of service by a determined attacker with real bandwidth: the limiter keeps an honest client from hurting itself, it is not a shield.
- End-to-end encryption against the operator: ERI's server holds the data in a form it reads, on purpose, because retrieval needs it. The owner is the operator.

## How to use and change this page

- **Reviewing a PR** that touches identity, scopes, approvals, outbound fetches, files from outside or the model's input: find the claims it can affect and check the proof still holds. A PR that weakens a claim says so in its description.
- **Adding a feature** with a new entry point (a route, a webhook, a connector, a tool server): ask which adversary reaches it and add or extend a claim, with a test, in the same PR.
- **Finding a hole**: report it privately ([`SECURITY.md`](../../SECURITY.md)). When fixed, add or change the row, name the regression test, and leave the ID.
- **Confidence ladder.** A claim is only as good as its proof. Treat "held" as: the code path was read and a test fails if the guard is removed. Anything else stays "partial" until a test that tries the attack exists.
- **Direction (G6).** Keep one attack test per claim that matters, written as the attacker would write it, marked as an expected failure while the hole is open and turned into a normal test when it is fixed, so the claim cannot quietly regress. Not started.
