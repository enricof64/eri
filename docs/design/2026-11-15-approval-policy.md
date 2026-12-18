# Approval policy: fewer questions, same safety (2026-11-15)

Status: **design with measurements** (2026-11-15). The contract and what shipped are in SPEC §225 (`docs/brain-assist/spec/0225-approval-policy-fewer-questions-same-safety.md`); this note keeps the measurements behind it.

Goal: ask the owner fewer authorization questions without weakening safety. SPEC §225.

## 1. Measurement (last 30 days, aggregates only)

Source: the approvals store, opened read-only. Counts and class names only; no content. 166 requests.
"Answered" means approved or denied by a person; an expiry is NOT an approval.

| Class (kind / verb or tool) | Requested | Executed | Denied | Expired | Median answer |
|---|---|---|---|---|---|
| code / tool (ERI Code permissions) | 117 | 101 | 0 | 15 (+1 cancelled) | 9 s |
| mcp / media.conferma_rimozione_download | 14 | 1 | 0 | 13 | 10 s |
| mcp / media.ricontrolla_torrent | 8 | 1 | 0 | 7 | 37 s |
| code / full_auto | 6 | 5 | 0 | 1 | 2 s |
| mcp / media.controlla_sabnzbd | 5 | 0 | 0 | 5 | none answered |
| code / direct | 4 | 4 | 0 | 0 | 3 s |
| mcp / media.importa | 3 | 3 | 0 | 0 | 35 s |
| mcp / media.crea_collezione | 3 | 2 (+1 failed) | 0 | 0 | 12 s |
| mcp / media.conferma_rimozione_torrent | 2 | 2 | 0 | 0 | 178 s |
| mcp / media.conferma_rimozione_sospetto | 2 | 1 | 0 | 1 | 26 s |
| mcp / media.aggiorna_libreria | 1 | 1 | 0 | 0 | 24 s |
| code_project / fork | 1 | 1 | 0 | 0 | 6 s |
| ops (server actions) | 0 | | | | no data |
| browser | 0 | | | | no data |

Totals: 42 expired of 166 (25%). Nobody denied anything in 30 days. Answered requests: median 9 s, 90th percentile 61 s.
Inside ERI Code, the "tool" class splits by what the runner asked: interpreter code 28 (22 executed, 6 expired), server
commands about 45 (all but 2 executed), git remote operations 8 (all executed), network tool 7, package install 4,
file write 4. The runner sends no structured category on the row (the label embeds the command), so the policy cannot
key on it: ERI Code classes stay `ask`.

### Why approvals expire

Of the 42 expiries, 26 are MCP media tools (all pushed to the phone, none shown in a chat) and 16 are ERI Code.
* **Repeats.** 22 of the 26 MCP expiries had an earlier expired or denied request for the same tool in the previous
  30 minutes, and 19 came from an automatically resumed turn (the turn that continues by itself after an outcome and
  asks again). The existing "recently refused" guard only matched an identical argument set, so the same tool with
  another torrent hash slipped through. 14 of the 26 are removals: the owner must keep being asked about those.
* **Time of day** (server local time). Expired / created: 00-06 h 7/20, 06-12 h 0/13, 12-18 h 3/66, 18-24 h 32/67.
  Evening and night hold 39 of 42 expiries: a phone that is not in hand. The 15-minute lifetime is not the bottleneck
  (answered requests take seconds).
* **Delivery.** All expired rows were handed to the push service (`pushed=1`); none was cancelled as undelivered.
  Server-side delivery succeeded; whether the phone showed it is not measured (Android Doze at night would give this
  pattern). A single push that is missed is never repeated.

## 2. Policy design

Four actions per class: `ask`, `auto`, `auto_after_first`, `never`. Deterministic table, no model.

* Class key = approval kind + registry name (`mcp:<server>.<tool>`), never the label, title or body (LLM-written or
  containing raw command text).
* Decision inputs: kind, class, the structural fingerprint of the arguments (key names and value types), who asks, and
  whether it is a confirm step, has a token argument or a destructive tool annotation. No values, no text.
* Bar for `auto` (written before applying it): at least 5 answered requests in 30 days, 100% approved (expired counts
  as not approved), and provably read-only or a preview. Applying it: **no class qualifies.** The largest candidates
  fail: `ricontrolla_torrent` 1/8 approved, `controlla_sabnzbd` 0/5; ERI Code `tool` is not structured; `ops` and
  browser have no rows. Shipped rules are therefore EMPTY. That is a valid result: the data does not justify auto.
* `auto_after_first` is derived from the approvals table: the owner approved the same class by hand in the last 24 h
  and has not refused it since (a policy row never counts as a person's yes). No new state, survives restarts.
* Hard `never` (not configurable): every kind except `mcp` (server actions, ERI Code, browser, forks, tasks); MCP
  tools whose name says delete/remove/send/pay/publish/share/install/reset/credentials/confirm/import/create/update and
  similar; confirm steps of two-step tools; calls with a token argument; `destructiveHint` tools. The never list wins
  over any rule, and the API refuses to store such a rule.
* Only where the requester could have approved with one tap (`can_approve`: the owner's approver token or real web login; never the LAN principal, another agent's token or a service token), on an interactive channel (not WhatsApp, proactive, schedule, MCP callers or an auto-resumed turn: auto is never stronger than `trusted`), personal scope, no `acting_user`. Otherwise `ask`.
* Rules are configuration (`approval_policy.json`), changed through `PUT /v1/app/approval-policy`. Turning it on or
  widening a rule needs the owner's approver token; turning it off is open to any token of the person. Every change is
  logged (file history and server log). The model has no tool and no argument that touches it.
* Kill switch: `enabled` is read at every decision; `false` makes everything `ask` at once. Default: OFF.
* Cap: at most 30 automatic runs per hour per owner, then `ask`.

### Audit and visibility

An automatic run inserts a normal approvals row with `decided_by = policy:<action>:<class>`, status executed/failed, then
runs the same executor. No push and no automatic turn (nothing was asked); the tool result tells the model it ran by
policy. `GET /v1/app/approval-policy` lists the recent automatic runs; `public()` carries `auto_rule`; `digest_lines()`
returns the list for a digest. Policy rows do not count toward the per-window question limits.

### What the owner could opt into after reading this

Nothing is recommended today. If `media.ricontrolla_torrent` and `media.controlla_sabnzbd` only read state (check the
media server's code; the name alone proves nothing, "recheck" may force a hash check), the right fix is the registry's
existing read-only override for those two tools (they would then need no approval at all), not a policy rule. For ERI
Code, a future structured category (read-only command allowlist) would be the first real candidate: about 45 server
commands, nearly all approved in 3-12 s.

## 3. Cheap fixes for expiry

Implemented (small, only ever ask less or once more):
1. **Class-level dedup for automatic turns** (MCP): an auto-resumed turn does not re-ask the same tool while one such
   request is pending (`duplicate`) nor within 30 minutes of an expiry or denial (`recently_refused`), whatever the
   arguments. Of the 22 repeats, 11 were asked while the earlier request was still pending (caught by the first rule),
   the other 11 after it had expired (second rule).
2. **One reminder push**: a request still pending after 5 minutes, pushed and not shown in a chat, with at least 2 minutes
   left, gets one "Ancora in attesa" push (flag in the row's params JSON, no schema change).

Proposed, not done:
3. Group the pending approvals of one task into one card (needs an app change).
4. Quiet hours: do not start background media checks that need an approval in the evening/night unless the owner is
   active; queue them for the morning.
5. Raise the pending limit only if reminders show people answer late rather than never.

## 4. Not verified

No production run; reminder rendering on the phone is untested. The morning brief gets an `azioni_senza_chiedere`
fact (only when something ran automatically in the last 24 h); the ERI-side wording of that fact is not checked.
There is no settings UI: the owner switches it on with `PUT /v1/app/approval-policy {"enabled": true}` (owner token).
