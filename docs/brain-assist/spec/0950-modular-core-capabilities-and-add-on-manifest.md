## 950. Modular core: capabilities, ERI_CATEGORIES, module table, add-on manifest (2026-12-17, branch `feat/modular-core`)

First step of the 3-class model (core, assistant, add-ons): the core says which optional modules the install has, one setting replaces the
personal category list, brain-assist loads finance only when asked, and an add-on describes itself in one document. Everything is additive
and default-compatible: an install that sets none of the new variables behaves as before, except the default category list (950.2).
Owner of this contract: the core (the dashboard, erase/export and the MCP gating read it; brain-assist is one more consumer).

Not done, on purpose: removing the core finance/health/location feeds (they stay; the Finanza and Salute tabs still use them), erase/export
layers from the module table, MCP toolsets from capabilities, automatic tool-server registration from a manifest (`register.py` stays the way),
the other module mounts of brain-assist (mail, crews, needs-you already answer 404 behind their own switch).

### 950.1 `GET /v1/capabilities` (eri-brain-api, any authenticated caller)
```
{"version": 1,
 "modules":  {"assist": true, "finance": true, "health": false, "crm": ..., "map": ..., "news": ..., "wiki": ..., "mail": ...,
              "crews": ..., "work": ..., "tasks": ..., "needs_you": ..., "tarot": ..., "ops": ..., "<add-on capability>": true},
 "sources":  {"finance": "addon|env|config|default", ...},
 "addons":   [{"id", "name", "version", "kind", "capabilities", "needs", "pages", "tools": <count>, "ok": true} | {"id", "ok": false, "error"}],
 "assist":   {"reachable": true},
 "categories": ["personal", ...], "categories_configured": false}
```
Rule per module (`brain_core.modules.resolve`), first that applies: an add-on that declares the capability is registered and answers (on, `addon`);
`ERI_MODULES` names it (on, `env`); a configuration signal says so (on or off, `config`); `ERI_MODULES` is a list that does not name it (off, `env`);
otherwise **on** (`default`). `ERI_MODULES` empty or `all` means unset; words that are not module names (`memory`) are ignored here.
Signals computed by the API: finance (`WEALTHFOLIO_URL` set, a saved Wealthfolio connection, or brain-assist's finance switch/tool server; false when
brain-assist answered and none holds; unknown when it did not), health (`WEARABLES_URL`, a saved connection, a registered health tool server), crm
(`MONICA_URL`/`MONICA_TOKEN` or a saved Monica connection), map (`DAWARICH_URL` or a saved connection; never false), wiki (`WIKI_ENABLED`, `SIYUAN_URL`
or a saved SiYuan connection), mail / crews / needs_you (brain-assist's switches; false when brain-assist is unreachable, as the old probes were).
Unknown never hides anything. Cached 20 s; the brain-assist call has a 2.5 s timeout.
brain-assist serves its part at `GET /v1/internal/capabilities` (internal service token, not in the dashboard allowlist): `signals`, `addon_capabilities`,
`modules`, `addons`.

### 950.2 `ERI_CATEGORIES`
One comma-separated list of lowercase words (`[a-z0-9][a-z0-9_-]{0,31}`, at most 24), read by ingest (auto-tag prompt and validation), the MCP server (guide
and tool text), brain-assist (extraction prompt and fallback, `remember` enum, the CLI window), the API (`/v1/about` conventions, `/v1/capabilities`) and the
dashboard (the new-memory form). Default `personal, work, health, finance, travel`; free tags carry anything finer. A category that is stored but not in the
list is never rewritten, and the dashboard's filter chips come from the data. The fallback bucket for an extractor answer outside the list is `personal`
when listed, else the first word. **An install that used the former seven words (`homelab`, `coding` among them) sets
`ERI_CATEGORIES=personal,finance,health,homelab,work,travel,coding` in its private environment to keep offering them to writers.**

### 950.3 Module table (brain-assist `assist/modules.py`)
`main.py` loads the finance routers (`finance_source`, `finance_writes`, `finance_portfolio_switch`, `finance_view`, in that order) and the three tool
modules they register only when `FINANCE_VIEW_ENABLED` is truthy or `ERI_MODULES` names `finance`. Decided at import (a flag change needs a restart);
the handlers keep their own 404 when switched off. A process without it has no `/v1/finance/*` route and no `finance_*` tool; `/v1/app/finance` (the
read-only Finanza feed of the apps) is unaffected. The suite sets `ERI_MODULES=finance` in `tests/conftest.py`.

### 950.4 Add-on manifest
Every add-on serves `GET /.well-known/eri-addon.json`, unauthenticated (names and versions only), at most 256 KiB:
```
{"schema": 1, "id": "finance", "name": "ERI Finance", "version": "1.0.0", "kind": "agent|infra",
 "transport": {"type": "openapi|mcp", "path": "/openapi.json"},
 "tools": [{"name": "...", "description": "..."}],            # at most 400
 "capabilities": ["finance"],      # module names it provides: makes the module (and its pages) appear
 "needs": ["assist"],              # modules it requires
 "pages": [{"id": "finanza", "module": "finance"}],            # dashboard tab ids it brings
 "hooks": {"health": "/health", "erase": "/...", "export": "/..."}}   # optional, relative paths
```
Validation: `brain_core.addons.validate`. Registry in the environment: `ERI_ADDONS=finance,health`, `ERI_ADDON_<ID>_URL`, `ERI_ADDON_<ID>_TOKEN` or
`_TOKEN_FILE` (the token is sent as a Bearer header; the manifest does not require it). `./install.sh --add NAME --addon-url URL [--addon-token-file F]`
writes them to `.env` and `brain-assist.env` and starts nothing. The reader (`brain_core.addons.fetch`) caches 60 s (15 s after a failure), times out at 3 s and
reports a dead or invalid add-on as `ok: false`: it contributes nothing and breaks nothing. Served today by finance-agent, health-agent and chef-agent
(`integrations/*/**/addon.py`; chef declares `chef`, no pages). The erase/export hooks are reserved names, not called yet. `register.py`, `MCP_BROKER_TRUSTED`
and the `FINANCE_VIEW_*` variables keep working unchanged; the manifest adds capabilities and pages, it does not replace tool registration.

### 950.5 Dashboard
The dashboard loads `/v1/capabilities` once at start (`js/capabilities.js`, never throws) and filters with ONE rule (`js/capabilities-model.js`):
an item that carries `needs: ['finance']` is hidden when the server says that module is `false`; an unknown answer (older server, failed request) or a
module the server does not mention hides nothing; the three optional entries (Serve a te, Crews, Posta; `optional: true`, `after: <tab>`) are listed
only when their module is explicitly `true`. This replaces `withNeedsYou`, `withCrews` and `withPosta` (`shell-model.js: withModules`); without
capabilities the three old probes still run and feed the same map, so a new dashboard on an old API behaves as before. Gated tabs: Finanza (`finance`),
Salute (`health`), CRM (`crm`), Mappa (`map`), News (`news`), Wiki (`wiki`), the project group (`work`). Settings cards served by brain-assist
(status, setup, chat prefs, keys, safety, proactive, models, automations, instance) carry `needs: ['assist']`. The new-memory form offers
`categories` from the same answer. An old link to a hidden card still lands on a page the person can see.

### 950.6 Tests and what is verified
- `packages/brain_core/test_{categories,modules,addons}.py`, `tests/test_categories_parity.py` (the MCP copy), `eri-brain-ingest/test_autotag_categories.py`,
  `brain-assist/tests/test_{categories_setting,modules_table}.py`, `eri-brain-api/tests/test_capabilities.py`, `tests/test_addon_manifests.py`,
  `tests/test_add_addon.py`, `eri-brain-dashboard/tests/capabilities.test.mjs` (all-present = today's shell item for item; each absent module hides only its tab).
- The golden `eri-brain-api/tests/golden_flag_off.json` changes in one place: the `/v1/about` conventions text, which now lists the install's category list.
- Not verified: a live install, the headless settings smoke (the fixture gained a `/v1/capabilities` answer; Playwright was not available where this was written).
