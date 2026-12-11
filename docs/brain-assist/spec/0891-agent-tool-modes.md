## 891. Per-agent tool authorisation (allow, ask, deny) (2026-12-11, branch `feat/tool-approval-ui`)

A person who gives an agent the tools of an integration (an MCP server such as Wealthfolio's native one, or an
OpenAPI tool server such as `oapi__finance__*`) can now see ALL the tools of that integration and choose, per tool,
whether the agent may run it freely (`allow`), must get the approval card first (`ask`: the phone or computer
confirmation, confirmed with the device unlock, the same card as for any change of data) or may not see it at all
(`deny`). An agent nobody configured behaves exactly as before. Not done on purpose: no change to the Android or
iOS apps (§891.6), no change to what the card says or to how it is approved, no per-tool setting for built-in tools
(they have their own two-step flow, §15).

### 891.1 What exists before this section (verified in the code on 2026-12-11)

- Risk is per server tool: `registry.entries()` gives `read` or `write` from the server's `readOnlyHint` (OpenAPI:
  GET/HEAD = read, anything else = write), a preview step only on a trusted server or where the owner opted in
  (`tool_settings.preview`); the owner can override it per tool (`risk`, `trusted`, `enabled`) in `PATCH
  /v1/mcp/servers/{id}/tools/{tool}`; a write needs the phone approval unless the owner marked it `trusted` (§19.3).
  That setting is PER SERVER, not per agent.
- An agent's `tools` allowlist (§17) names tools or patterns (`oapi__finance__*`); it decides what is offered, not
  whether a call needs a card.
- The approval policy (§225) can make a read-only tool `auto`; the `NEVER_NAME_RX` list there is broad (it also
  matches create/update/write) and is not usable as a floor for «allow».
- The single dispatch point of server tools is `registry.invoke`; the unattended-run rules (§264) sit in it too.

### 891.2 Data model and enforcement

Table `agent_tool_modes(agent_id, user_id, server_id, tool, mode, set_by, at)` and `agent_tool_mode_log` in the
agents store (migration 10, additive). One row = ONE person's choice for ONE tool of ONE server on ONE agent; the
key is the server's id, so renaming a server's slug never loses a `deny`. No row = today's behaviour byte for byte:
the default is NOT recomputed from annotations (a write asks, a read or a `trusted` tool runs), so nothing can flip
by accident.

| Mode | In force |
|---|---|
| `deny` | not offered to the agent's model (`registry.drop_denied` in the turn's tool plan and in scheduled runs); a call that still arrives is refused; an approval card made BEFORE the deny is refused when it is approved (the frozen payload carries the agent id) |
| `ask` | every call produces the approval card, also for a tool the server calls read-only and for a `trusted` tool; the approval policy never makes it automatic; with no approver configured the call is refused. In an unattended run (§264) it becomes a proposal |
| `allow` | on a tool that needs a card today: runs without it, ONLY outside the safety floor, only in the owner's own interactive chat (`app`, `chat`, `web`, `voice`), only when the call runs with the owner's own connector, and never in the automatic continuation after an approval (§26.5) (`allow` is never stronger than `trusted`); on a tool that already runs freely: no change |

Who may set what. `ask` and `deny` only tighten, so any person who can use the agent may set them for themselves;
`allow` on a tool that needs a card widens, so it needs the right to mark a tool `trusted` (`MCP_OWNERS`,
`mcp_client.routes.can_manage`). Rows belong to the caller: on a shared agent each person has their own, and a
service token is refused. Defaults shipped by a template or a preset (`tool_modes`, stored in
`meta.tool_modes_default` by selector `mcp:<slug>:<tool>` / `oapi:<slug>:<op>`) accept `ask` and `deny` only; a
widening default is dropped on import, and a person's own row wins over it.

Kill switch: `AGENT_TOOL_MODES=off` stops enforcing and answers 404 on the routes. `AGENT_TOOL_FLOOR` (globs on the
exposed name or the selector, comma separated) adds tools to the floor.

### 891.3 The safety floor

A tool that needs a card today stays `ask`, whatever its row says, when:

| Reason code | When |
|---|---|
| `name_destructive` | its name says delete, remove, purge, wipe, drop, destroy, trash, forget, void, erase, revoke, truncate, cancel, unlink (also it/fr stems) |
| `name_outbound` | send, mail, publish, post, share, forward, reply, invite, broadcast, notify, sms |
| `name_payment` | pay, buy, purchase, checkout, transfer, withdraw, wire, refund, donate |
| `name_credential` | password, credential, secret, token, key, login, logout, grant, permission, oauth |
| `name_hardware` | lock, unlock, turn, toggle, power, reboot, restart, shutdown, install, deploy, format, flash, arm, disarm, dial, press, exec, shell, command, run |
| `confirm_step` | the confirm step of a two-step tool (a preview exists on the server and the name is `commit_*`, `confirm_*`, `apply_*`, `execute_*`), unless it is in a reversible family below |
| `destructive_hint` | the server marks it `destructiveHint: true` (destructive writes are never automatic, integration contract), unless it is in a reversible family below |
| `token_arg` | the call carries a confirmation token or code (checked on the real call) |
| `schema_changed` | the description or schema changed since the owner accepted it (the rule that suspends `trusted`) |
| `operator_list` | listed in `AGENT_TOOL_FLOOR` |
| `operator_policy` | marked `never` in the approval policy (§225) |
| `not_manager` | the person may not mark tools `trusted` (not a floor of the tool, a limit of the person) |

Names are matched as whole words (`delete_note`, `HassTurnOn`, `commit_activity_deletions`), not substrings. The floor
never touches a tool that runs without a card today (a read, a preview).

**Reversible families** (owner decision 2026-12-11). `agent_modes.REVERSIBLE_FAMILIES` is an explicit list, per server
slug, of tool-name patterns for reversible, low-risk bookkeeping. A tool in it is NOT locked by `confirm_step` or
`destructive_hint`: the list wins over the server's conservative hints. It never frees a name from the name lists, a
call with a token, a changed schema, an operator entry or a `never` policy rule. For `wealthfolio`:
`*categoriz*`, `*transaction_categor*`, `*classification*`, `*spending_*`, `*budget*`, `refresh_market_data`. On the
verified catalogue (table test `test_wealthfolio_catalogue_table_of_free_able_writes`) 14 of the 26 writes can be
freed, each listed here with the reason it is reversible (a re-run or a re-classification restores the state; none
moves money, deletes a record or edits a ledger entry):

| Tool | Server hint | Why it is in the list |
|---|---|---|
| `commit_transaction_categories`, `commit_transaction_category`, `commit_transaction_category_change` | destructive | reclassifying a transaction: the previous category can be set again |
| `commit_categorization_rule`, `commit_categorization_rule_change`, `commit_categorization_preset`, `rerun_categorization_rules` | destructive (rule: not) | rules and presets are metadata; re-running reapplies them |
| `commit_asset_classification_draft` | destructive | a classification label of an asset |
| `commit_spending_splits`, `commit_spending_allocation_clear`, `commit_spending_event`, `commit_spending_event_tag` | destructive | spending splits, events and tags are annotations on transactions |
| `commit_budget_change` | destructive | a budget target, editable again |
| `refresh_market_data` | destructive | re-fetches prices; no ledger entry changes |

Kept locked: `commit_activity_deletions`, `unlink_transfer_activities` (`name_destructive`), `link_transfer_activities`
(`name_payment`), and as `confirm_step`: `commit_account_change`, `commit_holdings_snapshot`, `commit_activity_draft(s)`,
`commit_activity_updates`, `commit_activity_import`, `commit_asset_update`, `commit_alternative_asset`,
`commit_quote_import`. The other 57 tools (33 reads, 24 previews) run free today and still do.

**Previews.** `ask` on a preview step is refused (`422 agents.tool_mode_preview`) and the control is disabled with the
reason: the approved result never reaches the model, so a two-step flow would break. A stored `ask` on a preview
(old data, a template default) is ignored at run time. `deny` on a preview is allowed.

### 891.4 A secret in a file

A connector's header secret can be a FILE on the server instead of a value somebody types: `auth: {"header":
"Authorization", "file": "wf_mcp_read", "prefix": "Bearer "}` in `POST/PATCH /v1/mcp/servers`, or the new
`token_file` field of the Wealthfolio template. `MCP_SECRET_FILES_DIR` names one folder; the file must be
`<dir>/<server owner>/<file>` after `realpath` (a symlink out is refused), a regular file of at most 4 KiB with one line
of text. It is read at CALL time (a rotated token works at once), nothing is copied into the store, and its content is
never returned, logged or put in an error; the API shows only the relative name. Saving the connector checks the file
can be read now. Unset folder = off. `mcp_token.py` already writes the token to a 0600 file: put it in that folder.
Sending a value and a file together is refused. The test before saving (`POST /v1/mcp/test`, `POST /v1/mcp/templates/{id}/test`) reads the file of the calling owner the same way and sends `prefix` plus its content, so «Try» and «Save» agree; a missing or invalid file answers `ok: false` with the stable `mcp.secret_file_*` code, never the content. To turn it on, in a compose override of brain-assist:

```yaml
services:
  brain-assist:
    environment:
      MCP_SECRET_FILES_DIR: /run/mcp-secret-files
    volumes:
      - /srv/eri/mcp-secrets:/run/mcp-secret-files:ro      # one subfolder per person: .../alice/wf_mcp_read
```

and `mcp_token.py create ... --out /srv/eri/mcp-secrets/<user id>/wf_mcp_read`. The brain-assist image runs as root, so
a 0600 file owned by the host user is readable; if you run it as another uid, `chown` the folder to that uid (a file
that cannot be read answers `mcp.secret_file_missing`, which looks like a typo in the name). There is no default bind.
Allowing a tool without the card also needs the owner's own chat: a schedule, a trigger, a mail, WhatsApp or a call
that runs with somebody else's connector (shared conversation) still shows the card, like the approval policy's `auto`. The per-person vault of the builder (§814) stays the way to hand a
secret to an agent in a conversation; this is for the operator's own files.

### 891.5 API

| Route | |
|---|---|
| `GET /v1/agents/{id}/tool-modes` | (`ask_blocked: "preview"` marks a tool that cannot be `ask`) every connected integration the caller sees with ALL its tools: `name`, `selector`, `exposed_name`, `kind` (`read`, `preview`, `write`, `destructive`), `annotations`, `hint` (OpenAPI: `METHOD /path`), `default`, `set`, `source` (`default`, `person`, `template`), `mode` (in force), `locked` (floor code or null), `available`, `offered` (in the agent's allowlist); plus `can_widen`, `approvals_available`, `defaults`. Reads the stored tool list: it never calls a tool or a server |
| `PUT /v1/agents/{id}/tool-modes` | `{"modes": {"mcp:<slug>:<tool>": "allow"\|"ask"\|"deny"\|null}}`, null = back to the default. All or nothing. 422 `agents.tool_unknown`, `agents.tool_mode_invalid`, `agents.tool_mode_floor` (with the reason), 403 `agents.tool_mode_forbidden`, 404 for an agent the caller cannot use or the kill switch, 403 for a service token. Answers the new view plus `changed` |
| `GET /v1/agents/{id}/tool-modes/history` | the caller's own changes: server, tool, before, after, by, via, at (only real changes are logged) |
| `GET /v1/agents/tools` | `autonomy.tool_modes: true` while the feature is on (clients never probe the route) |

Export/import: `to_preset` carries the template defaults (`tool_modes`) and never a person's rows; duplicating an
agent starts with no rows.

### 891.6 What the apps need (not built here, on purpose)

Android and iOS need no change to keep working: the card, the biometric confirmation and the `approval` push are
the existing flow, and a tool the person set to `ask` produces exactly that card. To let a person set modes from
the phone an app needs the Agent edit screen to call the routes above: a list of integrations (expand) with the
three-state control per tool, search, the two bulk actions and the lock reasons (`locked` codes → texts). Estimate
2 to 3 days per platform (Kotlin shared model + Compose screen; SwiftUI screen) plus one APK/TestFlight release each;
strings in the existing catalogues. Settings are web-first (the rule of the owner), so the web is the place to
change them.

### 891.7 Tests and what is verified

`brain-assist/tests/test_agent_tool_modes.py` (listing without calls, no-regression, `ask` over read/trusted/policy,
`deny` in the turn and in a call and after a card, `allow` and the floor, the operator list, per-person isolation on a
shared agent, non-manager cannot widen, history, template defaults tighten only, the secret file confined to the
owner's folder), `mem0-dashboard/tests/studio-toolmodes.test.mjs`. Verified: offline against the fake MCP server and
the existing Wealthfolio fake; the approval card path is the existing, tested one. NOT verified: a real browser pass
of the new section, a real phone approval of an `ask` tool on a device, a real Wealthfolio token file.
