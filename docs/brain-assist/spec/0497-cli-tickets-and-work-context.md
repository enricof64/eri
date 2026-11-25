## 497. Tickets and work context in the `eri` CLI, for one work space the person names (2026-11-25, branch `feat/cli-work-context`)

Follows §482 (work-first Brain window), §483 (`X-Brain-Space`) and §66 (the agents' door to tickets). §482.3 left tickets out because the only door
was a space-bound MCP token; this section adds the door **without** such a token.

### 497.1 The window: `assist/code/cli_work.py`

Off unless `CODE_CLI_BRAIN=1`; writes also need `CODE_CLI_BRAIN_WRITE=1`. The CLI keeps its ordinary device token and names the space with
`X-Brain-Space` (profile `space`, `--space`, `ERI_SPACE`). Server side:

- **membership is checked by the server**: `require_principal` narrows the token's person to the space through mem0-api (`spaces.apply`); a
  non-member, or a space that does not exist, gets the same `404 space.not_found`. No header = `422 cli_work.space_required` (no fallback to the
  personal space, no guess). No route accepts a person, a user or a space in a body or query field; every call to mem0-api is `as_user=<token's person>`
  inside the space of the header, so role and project scope (§53-§55) are mem0-api's own.
- **ERI Code's rule for a space** (`service.require_code`, §55): an owner/admin, or a member with the `code` permission, from the person's own client
  (`eri-cli-<person>-*`): otherwise `403 code.space_forbidden`.
- **the space's agent policy applies to the writes** (§66): `allow` runs, `approve` creates the phone approval and answers `approval_pending`, `deny`
  is `403 agent.denied`; the burst rule and the human-only completion (§423, `proposed_done`) apply unchanged: the CLI is one more agent of that person.

| Route | What |
|---|---|
| `GET /v1/code/cli/work` | allowlist and the space (`id`, `name`, `role`); write tools listed only with `CODE_CLI_BRAIN_WRITE=1` |
| `GET …/context?project=` | projects, the person's open tickets, the project's latest decisions (one project: the named one, or the only one) |
| `GET …/tickets?project=&status=&q=&assignee=me\|any&limit=` | tickets (own open ones by default, ≤ 20) |
| `GET …/tickets/{ref}` | one ticket: fields, latest 5 comments, links |
| `GET …/recall?project=&ticket=` | ≤ 2000 characters for the start of a session: the ticket of `--ticket` (absent, not visible or of another space: just omitted), else the person's open tickets |
| `POST …/tickets/{ref}/claim`, `…/transition {status, note?}`, `…/comments {body}` | the three writes |

Text is returned as one delimited, neutralised block (`untrusted.wrap_untrusted`, `untrusted: true`) because ticket text is written by other
people; a comment or note that still looks like a secret is refused (`422 cli_brain.secret`); 30 requests a minute per token (shared with §482);
nothing is logged.

### 497.2 In the terminal

`eri --space ID` / `ERI_SPACE` / the profile's `space` give the session a work space. Without one nothing changes and not one extra request is made.
With one, the session start probes the work window and asks its recall **in parallel with the §482 requests** (same 1.5 s, no retry); offline, an
older server, a refusal or a non-member register no work tool and print nothing. Tools (names the approval policy classifies):
`eri-coding_get_work_context`, `eri-coding_list_tickets`, `eri-coding_get_ticket` (reads: allowed, count as private reads for the exfiltration
guard) and `eri-coding_claim_ticket`, `eri-coding_transition_ticket`, `eri-coding_comment_ticket` (**every call asks** in Ask/Auto/Plan, and runs in
Bypass, the mode the person chose; the space's policy can still ask again on the phone). The work routes carry `X-Brain-Space`; the personal
routes of §482 never do. A ticket reference is validated (`^[A-Za-z0-9_-]{1,40}$`) before it reaches a URL. `--ticket ID` now loads that ticket
into the recall block «Work context in the chosen work space» when a space is set (and still labels the mirrored session as in §482).

### 497.3 Not done, on purpose

Creating, editing, assigning others, linking or handing off tickets from the CLI (the gateway has them; the CLI offers the three everyday verbs);
a space picker (`eri space`); semantic search of the space's documents. **Owner action:** none beyond §482's `CODE_CLI_BRAIN=1`; `CODE_CLI_BRAIN_WRITE=1`
(see §498) to allow the three writes. A reverse proxy that allowlists paths needs `/v1/code/cli/work`.

### 497.4 Tests

`brain-assist/tests/test_code_cli_work.py` (fictional alice member with code, carol member without, bob member of ANOTHER space, dave nobody:
off by default; no space = 422 and no call; member reads as themselves in the named space; non-members and the other space's members get 404 and
**no ticket call is made**; a ticket of the other space is unreachable through this one; no code permission = 403; user/space fields ignored; the
recall loads `--ticket`; writes off by default; claim/comment/transition follow the policy including `approval_pending` and `deny`; secrets and
empty bodies refused), `eri-pi/core/test/brain.test.ts` (no space = no extra request; space = work probe and recall in parallel, header only on work
routes; only what the server offers; older/off/offline adds nothing; ref validation and body whitelist; error texts; policy classification).
**Not verified:** a real mem0-api (the field names of tickets and decision docs are read defensively from the gateway's own usage; the tests fake them);
a real terminal session; the phone approval end to end.
