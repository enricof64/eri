## 426. Agents: triggers P4, webhook / event / mail, through the funnel (2026-11-19, branch `feat/agents-w6-triggers`)

Work package W6 of `docs/design/2026-11-19-agents-proactive-contracts.md` (section 7). It builds on §226 (the event funnel), §264 (autonomy levels, proposals), §424 (checks) and §425 (caps, home channel). **Everything is OFF by default; off = today's behaviour, byte for byte** (tests prove it: the routes answer 404, the runner hooks return their argument, no row is written anywhere). This is the largest new attack surface of the agents plan, so it ships shadow-first.

### 426.1 Flags

| Flag | Default | Effect |
|---|---|---|
| `AGENT_TRIGGERS_ENABLED` | `off` | `off` (also empty, `0`, `false`, anything unknown): `/v1/agents/{id}/hooks...` and `/v1/hooks/agent/{id}` answer 404. `shadow`: a trigger is verified, counted and RECORDED, the agent never runs. `on`: it runs. `1`/`true`/`yes` mean **`shadow`**, never `on` by accident. |
| `AGENT_TRIGGERS_SHADOW` | unset | `1` forces `shadow` even when the flag says `on`; `0` makes `1`/`true` mean `on`. (The work order had two flags; this is the mapping.) |
| `AGENT_MAIL_TRIGGER` | `0` | the e-mail trigger (426.5); needs the flag above too. Also `AGENT_MAIL_DOMAIN`, `AGENT_MAIL_AUTHSERV_ID`, optional `AGENT_MAIL_LOCAL` (default `agent`). |
| `AGENT_TRIGGERS_PER_HOUR` / `_PER_DAY` | `12` / `60` | the person's own funnel budget for trigger runs (426.4). |
| `AGENT_TRIGGERS_AGENT_PER_MIN` | `12` | per-agent rate limit across its hooks (a hook also has its own `rate_per_min`, default 6, at most 60). |

### 426.2 Threat model in one table

| Threat | Mitigation |
|---|---|
| Forged webhook | per-hook HMAC-SHA256 secret; a bad signature is 401 and counted, whether or not the hook exists as disabled |
| Replay | signed timestamp within +-5 min **and** each signature accepted once (primary key in `agent_hook_seen`, pruned after 10 min, survives a restart) |
| Flood | rate limit per hook and per agent (429), a per-person hourly and daily cap, one funnel audit row per hook and hour (a flood is a counter, not a row per request), body at most 64 KB (also without `Content-Length`) |
| Prompt injection in the payload | only the fields the hook NAMES reach the prompt, clipped (500 chars each, 2000 in all), inside one `<dati_esterni>` block in the **user** message; never the system prompt, never the task text; a forged closing tag is neutralised |
| A trigger raises privileges | it cannot: the run is the agent's own unattended run at its stored level (`read` / `propose`; `act` is `propose` while §264.2 stands), the W4 checks and W5 caps apply (a trigger is not `manual`), every write is a proposal that a person approves |
| Waking an agent that may not work alone | autonomy `off` is refused (409 `autonomy_off`); in shadow it is recorded as «would not run» |
| Reaching it from the internet | the route is not in the dashboard edge's allowlist and not on the webhook-only listener (both tested): brain-assist's own port, LAN or VPN |
| A model creating or firing hooks | no tool exists for it (canary test); management is a person's PATCH, a service token is refused |
| Secret leak | shown once (creation or rotation), stored as Fernet ciphertext bound to the hook id, absent from every response, log line and dump (tested); with no encryption key a hook cannot be made (503 `triggers.no_key`) |

### 426.3 Webhook

`POST /v1/hooks/agent/{hook_id}` (no bearer token: the HMAC is the credential). Headers `X-Timestamp` (unix seconds) and `X-Signature: sha256=<hex HMAC-SHA256(secret, timestamp + "." + raw body)>`. Answers: `202 {"status":"queued","run":"<id>"}` (or `"deferred":"quiet"|"cap_hour"` when the funnel holds it), `202 {"status":"shadow","would_run":bool}`, `200 {"status":"coalesced"}`; errors are `{"error":{"code","message"}}`: 400 `triggers.payload`, 401 `triggers.bad_signature` / `expired` / `replayed`, 403 `triggers.disabled` (only after a valid signature), 404 (unknown id or flag off), 409 `autonomy_off`, 413, 429 `triggers.rate_limited` / daily cap, 503 `triggers.no_key`.

Management (a person, the agent's own owner, personal agents only; work-space agents answer 422 `triggers.space_unsupported` for now): `GET/POST /v1/agents/{id}/hooks`, `PATCH|DELETE /v1/agents/{id}/hooks/{hid}`, `POST .../{hid}/rotate`. `POST` takes `{"kind":"webhook|event|mail","name","fields":[...],"allow":[...],"rate_per_min"}`, creates it **disabled** and returns the secret once. A rotation keeps the previous secret valid for 10 minutes (`previous_valid_for_s`). `agents/.*` is already in the edge's allowlist, so the web Studio can reach these; `hooks/agent` is deliberately not.

Storage is migration **8** `agent_hooks` of the agents store (additive: a new table `agent_hooks` and `agent_hook_seen`; old code never reads them; tested on a file with migrations 1-7 only). The contract's DDL gained `name`, `fields`, `prev_secret_ref`, `prev_until`, `address`, `trigger_schedule`. `secret_ref` holds the ciphertext, not a reference: the server needs the key itself to verify a signature, so «hashed» cannot work.

### 426.4 Through the funnel (§226), not around it

A verified trigger becomes an event of the source `agent_event` in `proactive/store.py`: coalescing while queued, a 30 s cooldown after it was handled, the §226 audit columns, 30 days of history, **shadow rows** (`shadow=1`, left out of the digest and stats, no payload kept). The funnel's own stages are written for mail, documents and infra (`engine.stage2` walks only those; the storm guard counts promoted mail), so `proactive/agent_events.py` adds what an agent trigger needs: the person's **quiet hours** (a due event waits for them to end, `triggers.pump` re-tries), an hourly and daily **budget of its own** (the funnel's model-call budget stays for mail triage), and the **storm audit**. A dispatched event becomes a run row (`trigger = webhook|event|mail`) of a hidden schedule per hook (`kind = 'trigger'`, no `next_run`, listed nowhere, counts once toward `SCHEDULES_MAX_PER_USER`), executed by the existing `run_pending` exactly like a «Run now»; its result lands in the agent's home channel. `agent_events.emit(owner, source, fields)` fires the `event` hooks whose `allow` lists the source (no source is wired yet; sources are added one at a time).

`schedules/runner.py` has **two** one-line hooks (the work order said one): `tick_gated` calls `triggers.pump` and `execute_run` calls `triggers.prepare` (puts the data block in the slot §424 uses; both return at once when the flag is off).

**Shadow:** the event is recorded (class only), `last_fired` is set, and ONE line per hook and hour goes into the agent's own conversation («a webhook trigger arrived; nothing was run»), never payload text. Zero model calls, zero run rows.

### 426.5 E-mail to the agent's own address

Address `<local>+<alias>@<AGENT_MAIL_DOMAIN>` (the agent's @alias; 422 `triggers.mail_alias` / `mail_domain` without them). `mail_trigger.evaluate(headers, hook, ...)` is pure and refuses with a CODE, never mail text: `disabled`, `no_authserv`, `bcc` (our address not in To/Cc: a hidden copy), `loop` (our own address, `Auto-Submitted`, the `X-ERI-Agent` marker), `automated` (lists, bulk, `X-Auto-Response-Suppress`, empty `Return-Path`, delivery reports, `noreply`, spam), `not_allowed`, `not_authenticated`. The allowlist is `me` (an address of the owner's own mailboxes), `my-domain`, `@domain`, or one address; empty accepts nobody. **Deviation from the work order, on purpose:** it said «DKIM **or** allowlist»; a From line is free to write, so here a sender must be on the allowlist **and** authenticated: `dmarc=pass` aligned with the From domain, or `dkim=pass` whose `header.d` is aligned with it.

**Which header is trusted, exactly.** `himalaya` joins repeated headers into one string, so a sender's forged `Authentication-Results` rides along with the real one. Only the FIRST segment (a receiving server writes its own at the top) is read, and only when its authserv-id equals `AGENT_MAIL_AUTHSERV_ID` (unset = nothing is accepted). A mis-split can lose a pass, never invent one. `own` for the shared auto-reply rules is OUR addresses only, never the owner's personal ones (or «only me» could never match). The same Message-ID never runs twice.

### 426.6 Tests, and what is NOT done

`tests/test_agent_triggers.py` (50) and `tests/test_agent_mail_trigger.py` (43); the nginx negative case is also in `mem0-dashboard/tests/assist-allowlist.test.mjs`. **Not done / not verified:** (1) no mail poller calls `accept()` yet (the assistant mailbox has its own live auto-reply job; a dedicated account is needed) and whether the receiving server really writes its `Authentication-Results` at the top with a unique authserv-id is unverified; (2) the web Studio «Triggers» panel (`studio-triggers.js`) and the Android/iOS read-only list are not built; (3) work-space agents; (4) no live database was touched, migration 8 was never run on production; (5) deleting an agent leaves its hooks as orphans (they refuse at fire time).
