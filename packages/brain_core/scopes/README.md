# brain_core.scopes: who sees what

Visibility resolution for ERI, **multi-tenant**. It replaces
the implicit rule that today is scattered in `eri-brain-api/server.py`
(`merge_scopes()`, the block inside `verify_mcp_token()`, `/v1/users/by-email`)
and in `brain_core.auth.actor.Registry.expand_scopes()`.

| file | content | imports FastAPI |
|---|---|---|
| `resolver.py` | `ScopeResolver`, `Grant`, `Statement`, the pure SQL functions | no |
| `test_scopes.py` | unit tests, no network/DB/containers | no |
| `labels.py` | who **owns** an ingested item (calendar, SiYuan, Paperless, Nextcloud, Wealthfolio) | no |
| `test_labels.py` | unit tests of `labels.py` | no |
| `spaces.py` | personal and work spaces: ids, roles → capabilities, a space's scope, administrator access | no |
| `test_spaces.py` | unit tests of `spaces.py` and of the rule "work never merges" | no |

The module is a **library**: it imports nothing from `server.py`, opens no
connections, knows nothing about the web. The user registry and the grants arrive as
injected callables (the same convention as `brain_core.auth`) and are
called at most once every `ttl` seconds (60 by default, like
`registry()`).

---

## The model

**Isolation is the default.** A user, just created, sees themselves and nothing
more: they do not know the others exist. Every crossing is an **explicit
grant**, a row in a single table:

```
brain_scope_grants(subject, object, mode, granted_by, created_at)
```

| `mode` | meaning | constraint | example |
|---|---|---|---|
| `member` | `subject` **belongs to** the shared container `object` | `object` must be `kind='shared'` | `alice → family` |
| `reader` | `subject` **can read the data of** `object` | `subject` cannot be `shared` | `alice → assistant` |

### The difference between `member` and `reader`

They are two different relations, not two shades of the same one.

* `member` concerns a **container**: `family` is a drawer in which data that
  truly belongs to several people is deposited (the mortgage, the house).
  Being a member gives access to the drawer, **not** to the other members. `family`
  is not a bridge: Alice and Bob are both members and still do not
  see each other.
* `reader` concerns a **subject**: it gives access to *that* account's data, and must be
  granted one person at a time. This is how an agent becomes visible.

No transitivity, in either mode. `scopes_of()` does not recursively expand the
object's grants: if it did, granting `reader` on a user would hand over by rebound everything
that user has received, and nobody could tell what they had granted by looking at a row.

### The administrator

`brain_users.is_admin` sees everything: `scopes_of()` returns the union of
all active accounts. It is a **shortcut computed from the same data**, not
a separate logical branch: whoever can rewrite the registry can grant themselves every grant at once
anyway, and hiding it from them would only give a
false sense of isolation. With a single, non-negotiable exception: other
people's emails never leave `visible_users()`, not even for them (see below).

### Why isolation is the default

1. **A missing permission is noticed, an extra one is not.** If it is missing, somebody
   asks for it at once; if it is in excess, nobody notices: someone simply
   reads data they should not have, and there is no signal.
2. **A grant is readable.** "Who can see my data?" is a one-row query
   (`grants_of()`, direction `incoming`). With visibility inferred from
   co-membership it had to be reconstructed by crossing three tables and
   remembering the exceptions.
3. **Because the real case could not be expressed.** See below.

---

## The case the old model could not express

> "The assistant is visible to Alice but not to Bob."

Before, an agent's visibility was **inferred from co-membership in a
group**: `alice`, `bob` and `assistant` are all three in `family`, so
the agent was visible to *all* members or to *none*. The only way to
exclude Bob was to remove the assistant from `family`, and then it vanished for
Alice too.

Now they are two independent facts:

```sql
INSERT INTO brain_scope_grants(subject, object, mode, granted_by)
VALUES ('alice', 'assistant', 'reader', 'root');   -- this row is all it takes
```

`test_agent_visible_to_one_person_only()` verifies it, and does so on a registry
snapshot that still contains the old memberships: if the resolver
read them, that test would fail.

---

## The two questions

```python
from brain_core.scopes import ScopeResolver, SELECT_GRANTS_SQL

scopes = ScopeResolver(registry_reader=registry, grants_reader=read_grants)
```

### 1. Whose data can I read?

```python
scopes.scopes_of("alice")          # {'alice', 'family', 'assistant'}
scopes.can_read("bob", "assistant") # False
scopes.relation("alice", "assistant") # 'reader'
```

An **unknown or deactivated user gets the empty set**, and a grant
*towards* a deactivated account does not count. Deactivation is the only
immediate revocation lever the administrator has (the OIDC session is issued by the proxy),
so it must work without having to clean that user's rows by hand.

### 2. Whose existence can I know about?

```python
scopes.visible_users("alice")
# [{'user_id': 'alice', 'display_name': 'Alice', 'kind': 'human',
#   'active': True, 'is_admin': False, 'is_primary': True,
#   'emails': ['owner@example.com'],          ← only their own
#   'memberships': ['family'], 'relation': 'self', 'is_self': True},
#  {'user_id': 'family', 'display_name': 'Family', 'kind': 'shared',
#   'active': True, 'relation': 'member', 'is_self': False},
#  {'user_id': 'assistant', 'display_name': 'Assistant', 'kind': 'agent',
#   'active': True, 'relation': 'reader', 'is_self': False}]
```

The shape is **deliberately asymmetric**: oneself with all the registry's fields,
the others with only the four that a selector needs. In
particular **never other people's emails, under any privilege, administrator
included**: the full administrative list remains `GET /v1/users/`, which is a
*configuration* endpoint; here we answer "what goes in the dropdown",
and a dropdown does not need addresses.
Not even `memberships` is exposed for others: it would indirectly reveal who else
is in a group, which is exactly what isolation hides.

---

## Compatibility with `eri-brain-api/server.py`

`ScopeResolver.merge_scopes(user)` has **identical signature and return type** to
`merge_scopes()` in `server.py` (`List[str]`, the user always first),
so the replacement is mechanical:

```python
_scopes = ScopeResolver(registry, read_grants)

def merge_scopes(user: str) -> List[str]:
    return _scopes.merge_scopes(user)
```

Differences, all intended:

| | `server.py` today | here |
|---|---|---|
| source | `brain_user_groups` | `brain_scope_grants` with `mode='member'` |
| deactivated user | returns `[user]` | returns `[]` |
| group order | that of the JOIN | that of reading the grants (hence the `ORDER BY` in `SELECT_GRANTS_SQL`) |

`expand_scopes(user)` replaces both `Registry.expand_scopes()` and the block
inside `verify_mcp_token()` that adds the agents: same role, but the agents
come from `reader` grants instead of co-membership.

### Transition

`grants_from_legacy_registry(reg)` derives the `member` grants from the old
memberships, so the resolver can be mounted **before**
`brain_scope_grants` is populated without changing behaviour, then adding the
`reader` grants one at a time. It does not convert the rule about agents: that is
exactly the one we want to stop applying, and generating it here would secretly reintroduce
the "all or nothing" case.

---

## Writes

The module **opens no connections**. `grant()` and `revoke()` return a
`Statement` (SQL + parameters) and, if given a connection, execute it on
that one, **without commit**: the transaction belongs to whoever owns the
connection, and a grant is often written together with other things.

```python
stmt = scopes.grant("alice", "assistant", "reader", granted_by=act.user_id)
with conn, conn.cursor() as cur:
    stmt.execute(cur)
scopes.invalidate()          # automatic if conn=… is passed
```

`grant()` validates against the registry (both active, `member` only towards a
`shared`, a `shared` cannot be a subject, no self-grants) and
raises `ScopeError`, a `ValueError`, not an `HTTPException`: the translation
to 422 is done by the web edge. `revoke()` instead validates nothing: revoking
must always be possible, even towards a user meanwhile deactivated.

`grants_of(user_id)` returns both directions annotated
(`outgoing` = what I see, `incoming` = who sees me). They must be shown separately: it is
the second one that people want to check.

---

## How to feed the readers

```python
from brain_core.scopes import SELECT_GRANTS_SQL

def read_grants():
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(SELECT_GRANTS_SQL)
            return cur.fetchall()          # tuples: Grant.parse accepts them
    finally:
        conn.close()
```

Rows can be positional tuples, dictionaries (`dict_row`) or already built
`Grant` objects. A malformed row (unknown mode, empty id) is **ignored,
never interpreted**.

---

## Tests

```sh
cd /srv/second-brain
python3 -m pytest packages/brain_core/scopes/test_scopes.py -q
```

31 tests, no database: registry and grants are literal dictionaries.

---

## `labels.py`: who owns what (multi-user audit 2026-10-11)

`resolver.py` decides who **sees** a scope; `labels.py` decides which scope an item
**belongs to** when it comes in. It is used by eri-brain-ingest (under which user to
index) and eri-brain-api (which live data to serve to whoever asks): two copies that
diverge show one person's data to another with no error.

Single rule: **shared only if explicitly shared**. What no rule recognises belongs
to the holder of the credential that read it (the primary user for
environment credentials) or stays out (quarantine). Never,
silently, to the shared scope or to a third person.

| source | default | shared opt-in | variables |
|---|---|---|---|
| Calendar (CalDAV) | the environment account belongs to `CALDAV_OWNER` = primary user (was `family`) | collections listed in `CALDAV_FAMILY_CALENDARS` (name or URI segment) → `family`; eri-brain-api lets `family` read them from the owner's agenda, and **only those** | `CALDAV_OWNER`, `CALDAV_FAMILY_CALENDARS` (eri-brain-api **and** eri-brain-ingest, same value) |
| SiYuan | unmapped notebook → `SIYUAN_OWNER` = primary user (was `family`) | per-notebook map from the dashboard (`siyuan_notebook_owners`) | `SIYUAN_OWNER`; the `knowledge` layer of /v1/ask and the graph filter by notebook owner |
| Paperless | Paperless owner of the document → `PAPERLESS_USER_MAP`; the token's account = `INGEST_USER`; without an owner → `PAPERLESS_UNOWNED_USER` | the tags in `PAPERLESS_TAG_USERS` are an explicit override | unmapped owner → `PAPERLESS_UNMATCHED` (`quarantine` = not indexed, old copy and distillates removed) |
| Nextcloud | every file belongs to the account holder | per-folder rules (`NC_USER_RULES`) **only** on the accounts in `NC_SHARED_ACCOUNTS` | same value in eri-brain-ingest and brain-assist |
| AFFiNE | unmapped workspace → `INGEST_USER` | `AFFINE_WS_OWNERS=family=<ws-id>` for a family workspace | format `user=ws1,ws2;user2=ws3` |
| Tasks | Each person's store (CalDAV or their Vikunja, `tasks` connector) via brain-assist (`/v1/internal/tasks`, SPEC §36.11): /v1/ask, /v1/today, /v1/timeline, /v1/tasks/* read ONLY the requested user's, and only if the actor can write there (`_may_see_tasks`, `require_writable_user`: a `reader` grant does not open the tasks) | — | — |
| Wealthfolio | URL **and** password from the user's connection; env/file only for `WEALTHFOLIO_OWNER` | — | session cookie cached per (user, instance) |

When a document changes owner the ingest removes the previous owner's RAG copy
**and** the memories distilled from that document
(`POST /v1/internal/distilled/purge`, service token only). Memories
distilled before `source_doc_id` existed (about 500 on the reference brain)
cannot be attributed to a document and remain.

### Migrating existing data

`scripts/relabel-ownership.py` (dry run by default, `--commit` in one
transaction) moves the `family` calendar to the primary user, relabels the
SiYuan documents according to the notebook map (unmapped → primary user,
Projects → primary user), removes the distilled facts of the moved documents
(`--distilled relabel` to move them instead), marks as `superseded` the
distillation candidates of the old owner and updates
`doc_graph_cache`. Afterwards: rebuild the graphs (`POST /v1/graph/rebuild?user_id=`).

---

## `spaces.py`: work spaces (spaces-and-work design, Phase 1 PR 1)

Every request acts in a **space**: the **personal** one (`personal:<uid>`, i.e.
exactly what this module resolves today, `family` included) or a **work**
space (`ws_<ulid>`), whose memory scope is a row of
`brain_users` with `kind='work'` (`w-<8 base32>`) plus its agent scope
`<scope>-agents`. Design: [`docs/design/spaces-and-work.md`](../../../docs/design/spaces-and-work.md).

The rule that matters here: **a work scope never enters**
`merge_scopes`, `scopes_of` (not even with the administrator shortcut),
`readable_of`, `writable_of`, `memberships`, `expand_scopes`, even if a grant
or group row named it; `grant()` refuses it. You enter only as a member
of the space (`brain_space_members`), and only when that space is active
(`spaces.space_scopes`). `test_spaces.py` verifies that, adding to today's registry
a work space with "wrong" grants, every answer for every
person stays identical, value for value.

| function | answers |
|---|---|
| `can(membership, capability, project_id)` | the §3.1 matrix: owner / admin / member / guest / service, selected projects, role in the project, expiry |
| `ensure(...)` | like `can`, but raises `SpaceError` (404 `space.not_found` for the non-member, 403 `space.forbidden`) |
| `space_scopes(space, membership, personal_readable=…)` | readable/writable scopes in the space; in the personal one it passes today's unchanged |
| `spaces_enabled(env)`, `visible_spaces(...)` | flag `SPACES_ENABLED` (off by default): off = only the personal space |
| `default_admin_read_all(reg)`, `resolve_admin_read_all(...)`, `admin_access(...)` | the `spaces.admin_read_all` setting (§3.3) |

## Rust port and golden vectors

`rust/crates/eri-authz/src/scopes.rs` is the same resolver in Rust (D1 of the data plane). The contract is
`shared/authz-golden/scopes.jsonl`: worlds (a registry and its grants) with the queries asked of them and the
answers of this module, written by `shared/authz-golden/scopes_gen.py` from a seeded generator and checked by
`gen.py --check`. Changing a rule here means regenerating that file in the same commit. The TTL cache is not in
the vectors (an injected clock: unit tests in both languages), and neither is running a `Statement` on a
connection.
