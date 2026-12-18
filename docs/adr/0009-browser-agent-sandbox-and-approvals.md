# ADR 0009: ERI's browser — a separate sandboxed service, approvals only for consequential steps

- Status: **accepted, implemented** (proposed 2026-11-05) by SPEC §157: the `browser-agent` service

## Context

ERI could read the web but not act on it. Acting (forms, logins, checkouts, downloads behind a page)
needs a real browser with JavaScript. Three questions had to be decided together: where the browser
runs, what may reach the network, and which steps the owner must approve. The owner was explicit on
the last one: an approval for every click makes the feature useless («se no lo faccio io»).

## Decision

1. **A dedicated service, not brain-assist and not ERI Code's sandbox.** `browser-agent` is its own
   image (Playwright + Chromium, ~1 GB): brain-assist stays small and never runs a browser engine in
   the process that holds every person's tokens. ERI Code's sandbox/egress was not reused: its egress
   proxy only speaks to the LLM and package registries, while a browser needs the open web.
2. **Egress through one vetting proxy, on an internal network.** Chromium sends every request to a
   forward proxy (`browser-egress`) that resolves each name once, refuses any non-public address
   (unless the owner allowed a network or host) and connects to the vetted address. `browser-agent`
   sits only on an `internal: true` network, so even a compromised renderer has no route to the LAN.
3. **The service executes, brain-assist judges.** The policy (what asks the phone) is pure code in
   brain-assist (`assist/browser/policy.py`); the service only guarantees that what runs is what was
   judged (an element fingerprint checked at execution).
4. **Approvals only for consequential, hard-to-undo steps** — payments and orders, sends that commit
   the person, deletions, legal terms, account settings, stored credentials, and sending data out
   after a private read — detected from the element, its form and the page, plus a model-declared
   intent that can only make a step stricter. When a POST form gives no clearer signal, it asks. The
   card carries a screenshot with the element outlined; «allow for this session» exists for sends and
   form submits on one site, never for payments, deletions, credentials, terms or settings.
5. **ERI never sees a password.** The person logs in once in a live view; the site's cookies are kept
   encrypted per person and reused only after an approval.
6. **Agents only.** The tools sit outside plain ERI's tool block and are offered to an agent that
   lists them; the «ERI Browser» agent is data, not code.

## Consequences

- One more optional image and two compose services behind `--profile browser`; brain-assist joins the
  internal network (it was on `default` implicitly; both are listed now).
- The classifier is a heuristic: a button with no accessible name in a single-page app is judged
  «ordinary». The model's intent, the «unsure → ask» rule for forms and Enter outside forms, and the
  screenshot on every card are the mitigations; the rules are table-tested and meant to grow.
- Unattended (scheduled) browser runs are not possible: the tools count as private-data tools and
  egress at once, so the unattended filter removes them.
