[Index](README.md)

# Agent ledger

A shared, per-project record of what agents **tried** on a project and how it **ended**: worked, failed or
partly worked. Before starting on a file, a ticket or a topic, an agent asks "has this already been tried?";
after an attempt it records the outcome. Several agents on the same project (ERI Code, a coding CLI through the
coding MCP, a crew step) then share what worked and, above all, what did **not**, instead of each one repeating
the same dead end.

It is **off by default** (`AGENT_LEDGER_ENABLED`, see [how to turn it on](#turning-it-on)). This page is the
contract of phase 1: the registry, the routes, the tools and the rules that keep it safe.

## What is stored

Four tables (migration `0047_agent_ledger`, rollback in `packages/brain_core/db/rollback/`):

| Table | One row is |
|---|---|
| `agent_ledger_subject` | the thing attempts are about: `kind:key` such as `file:src/app/db.py`, `ticket:KEY-12`, `service:name`, `topic:short phrase` |
| `agent_ledger_entry` | one outcome of one approach on one subject, with trust, confidence, a time to live and a code fingerprint |
| `agent_ledger_evidence` | one **reference** that supports an entry (a commit, a PR, a check name, a file, a ticket, a run, a test) |
| `agent_ledger_use` | one "did it help?" answer from an agent |

Rows are keyed by **owner** (the person, or the work space for a space token) and **scope** (a project slug;
`person` exists in the schema for a later phase and has no route). There is no global scope and no shared
"family" scope.

## Rules decided by code, never by a model

* **Identity.** The subject key is normalised by code (`./` and backslashes removed, `..` refused, lowercase
  for non-paths). The approach key is a hash of `method + target + the set of arguments` when the caller gives
  them, otherwise of the set of significant words of the label. The same attempt described by two agents in
  different words lands on one row.
* **Deduplication.** The same (subject, approach, outcome) is one live row. A repeat adds a reference and
  raises a counter; it does not add a row. The primary key of the evidence table means a replayed event cannot
  inflate the support of an entry.
* **Trust.** A client cannot set `trust` or `confidence`: a report that arrives over HTTP or through a tool is
  `agent_reported`, starts at confidence **0.4** and never goes above **0.5** by itself. Only platform code that
  holds a machine signal (a test exit code, a CI conclusion, a merged PR) calls the store with
  `trust="machine_verified"` (start 0.7). Confidence is derived: base, plus 0.1 per extra independent
  reference, minus 0.2 per contradiction, clamped to 0.1 to 0.9.
* **Evidence is required**, as references only (`commit:abc1234`, `pr:12`, `test:tests/test_db.py`): a value
  that is not a short identifier is refused, so content cannot be smuggled in. A failed attempt also needs a
  short reason.
* **Expiry.** Failed and partial entries live 45 days, worked ones 90, refreshed by every repeat. An entry is
  withdrawn when it is marked wrong by use twice, or when the same approach later **works at a newer code
  fingerprint** (the failure was at older code). When the two outcomes of one approach exist at the same
  fingerprint, both are kept and both lose confidence.
* **Quotas.** 2000 live entries per project and 500 new entries per owner per day; a batch of references is
  capped at 8; text fields are capped (approach 300 characters, reason 200).

## Scope and privacy

* Every read and write filters on `owner`, `scope_kind` and `scope_key` **in the SQL statement**, before any
  ordering or limit. Another person's project with the same slug, another project of the same person, and a
  `person` row are all invisible. This is proven on a real database in `tests-realdb/test_agent_ledger_real.py`.
* The coding MCP derives the owner and the project **from the token** (`_require_coding`); its tools have no
  `user_id` argument. A member of a work space limited to some projects reaches only those.
* A token narrowed to capabilities cannot reach the ledger: the routes map to no capability, which is refused
  (fail-closed). Sandboxed code sessions reach `ledger_*` only for their own project (the egress guard treats
  them like the other project tools; `ledger_preflight` and `ledger_search` are reads).
* Text is redacted (secrets, emails, phone numbers, IPs, host paths) and sanitised before it is stored, and
  sanitised again when read.
* Raw capture events, which remain the evidence behind a run, keep their own 30-day retention (also for failed
  runs); the ledger stores references, not copies.

## The ledger is data, not instructions

Entries are written by agents and read by other agents, so they are the textbook place for an injected
instruction. The defences:

* what comes back is wrapped as **untrusted recalled data** (a fence with a random per-call marker; look-alike
  markers and control characters removed), by the API and again by the MCP tool if a server ever answers
  unwrapped text;
* it is returned as a **tool result**, never merged into a system prompt;
* an entry cannot grant a permission, change an allow-list, an approval policy or a scope: it can only inform,
  and an agent may retry an approach that is recorded as failed;
* tests plant an invented instruction and forged fence markers in an entry and check that they come back only
  inside one real fence (`eri-brain-api/tests/test_agent_ledger.py`).

## API (eri-brain-api)

All routes need an unrestricted credential for the person (the coding MCP's service credential names the
owner; a personal token is its own owner) and answer 503 `ledger.disabled` while the flag is off, 503
`ledger.unavailable` while the migration is missing.

| Route | Does |
|---|---|
| `GET /v1/ledger/preflight?project=&subject=` | What already failed or worked on the subject and, for a file, its parent folders. Failed first, then partial, then worked; then trust, confidence, recency. Returns a fenced `text` capped at about 1500 characters (about 400 tokens) and the entries. `fingerprint=` flags older entries as stale. |
| `POST /v1/ledger/entries` | Record an outcome (`outcome`, `approach`, `reason`, `evidence[]`, optional `method`, `target`, `args`, `run_id`, `fingerprint`, `agent`). |
| `GET /v1/ledger/search?project=&q=` | Full-text search of approaches and reasons inside the project. |
| `POST /v1/ledger/feedback` | `{project, entry, helped}`; wrong twice withdraws the entry. |
| `GET /v1/ledger/stats?project=` | The value counter, below. |
| `POST /v1/ledger/claims` | **Planned, not implemented**: always 501 `ledger.claims_disabled`. |

MCP tools (eri-coding-mcp): `ledger_preflight`, `ledger_record`, `ledger_search`, `ledger_feedback`.

## The counter that shows whether it pays

`GET /v1/ledger/stats` returns `same_failure_again` (how many times a recorded failed approach was recorded
failing again) and `same_failure_again_after_warning` (those repeats that happened **after** a preflight had
shown the entry). The second number is the one to watch: it should stay near zero when agents call
`ledger_preflight` and heed it. Compare it with the first to see how often the warning was missing or ignored.

## Turning it on

1. Make sure migration `0047_agent_ledger` is applied: the upgrade script applies pending migrations
   ([upgrade guide](../operate/upgrade.md)); until then the routes answer 503 `ledger.unavailable`.
2. Set `AGENT_LEDGER_ENABLED=1` for `eri-brain-api` (see
   [`docs/operate/env/brain-api-and-core.md`](../operate/env/brain-api-and-core.md)) and recreate it.
3. Tell agents to call `ledger_preflight` before starting and `ledger_record` after an attempt.

To switch it off again set the variable to `0`; nothing is deleted. To remove the data run the rollback file
(it drops only the four tables).

## Automatic recording: where it hooks in (not wired yet)

The store already has the entry point for platform code with a machine signal:
`brain_core.agent_ledger.record(..., trust="machine_verified")`. It is **not** called anywhere yet, because no
place that exists today carries a structured outcome:

* capture events (`/v1/capture/events`) carry text, a tool name and files, but no exit code, so a failed test
  cannot be told from a mention of one without guessing from text, and guessing is exactly what this layer must
  not do;
* the CI conclusion and the pull-request state are read by ERI Code for display (`code/forge_view.py`) but are
  not delivered to the brain as events.

The three hook points to wire next, each a single call after the fact is known: the end of a capture session
(`finish_session`, for sessions that report a test run), the CI check conclusion of a branch, and the end of a
crew step. Each must pass a reference (commit, check, run) as evidence and the code fingerprint of the subject.

## Planned: advisory claims for parallel agents

When crews run steps in parallel, two agents may start the same approach at the same time. The plan is an
advisory, short-lived claim on (subject, approach) that a second agent can see and route around; it never
blocks a person. Phase 1 only reserves the route (`POST /v1/ledger/claims`, 501); there is no table and no
lease logic.

## Extending to personal memory (design only, no code)

The same registry can serve a person's own know-how ("what worked for me with X"). The pieces that exist
already: `scope_kind='person'` in the schema and every filter, and the rule that the owner and the scope come
from the credential. What a personal extension would add, and what it must **not** do:

* Routes and tools for the `person` scope, with the owner always the signed-in person; an agent working for
  Alice never reads Bob's rows, and no project member sees a person's rows.
* No `family` or shared scope. Something a person wants to share is promoted by that person, as a copy into a
  project, never read across.
* Entries are separate from the personal Brain's memories, journal and facts: a different table, never mixed in
  recall, never embedded into the memory store, never returned by `ask_brain`.
* Subjects are topics and services rather than files; evidence stays references (a journal entry id, a document
  id), never the content of a private document, a mail or a contact.
* A person can list, confirm (raises trust to `person_confirmed`), withdraw and export their rows, and the
  existing erase tooling must cover them.
* Because personal text is more sensitive than code notes, it is stored only after redaction, and nothing from
  it ever leaves for a cloud model unless the person's privacy settings already allow that for the Brain.
