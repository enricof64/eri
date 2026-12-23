# ERI Mail core in Rust (`eri-mail`)

The owner chose option B (2026-12-23): Rust owns the mail store and `/v1/mail`; Python stays for the AI only (triage, summaries, drafts,
agent tools), reading and writing through HTTP. Evaluation and the G1 gate: `_plans/audit-20261219/eri-mail-rust-eval-20261223.md`,
`eri-mail-rust-g1-20261223.md`. The HTTP contract and the golden fixtures are `docs/dev/eri-mail-core-contract.md` and
`shared/mail-golden/` (written by the M2a work; this PR is stacked on #248, and `materialise.py` needs the M2a oracle).

## State of this slice

| Piece | State |
|---|---|
| `crates/eri-mail-core` | crypto of the store format v1 (byte for byte that of `mailclient/crypto.py`), read-only store at schema v2, conversation list, hydrate, counts, one conversation, unified merge with cursors, **search** (query parser, FTS5 over the attached `fts.db`, BM25 x recency, keyset paging, highlights), sender pins |
| `bins/eri-mail` (bin `eri-mail serve`) | `/v1/mail/inbox`, `/inbox/counts`, `/search`, `/conversations/{mailbox}/{cid}`, `GET|PUT /senders/categories`, `/health` |
| not yet | the writer (ckey grouping, `conv` maintenance, migrations, sync adapters, outbox), semantic search, `live` mailbox mode, rate limits |
| golden | `bins/eri-mail/tests/golden.rs` replays all 55 steps of `shared/mail-golden/expected.json` over HTTP: 55 pass. It works on a copy of the fixture stores because the pin steps write. |

The only write is the sender pin, behind `ERI_MAIL_PIN_WRITES` (off by default; off answers `403 mail.writes_disabled`). Python writes the same store, so turn it on only when Python no longer pins: one DML statement (`INSERT ... ON CONFLICT` / `DELETE`) on the existing `sender_pref` table through a
separate read-write connection. There is no DDL anywhere in this slice; the stores are otherwise opened `SQLITE_OPEN_READ_ONLY`
and `fts.db` is attached `mode=ro`.

The golden stores are written by the **Python oracle** (`crates/eri-mail-core/tests/materialise.sh <dir>`, which runs `materialise.py`
in the brain-assist image) and opened by Rust. Loading the dataset from Rust is the writer slice, so for now a CI job needs the image once:

```
rust/crates/eri-mail-core/tests/materialise.sh /tmp/mailfix
cd rust && ERI_MAIL_GOLDEN_STORE=/tmp/mailfix cargo test -p eri-mail-server --test golden -- --nocapture
```

Without `ERI_MAIL_GOLDEN_STORE` the golden test skips and says so, and it is NOT wired into CI yet (the Rust job of `tests.yml` has no oracle image step), so the 55/55 is verified locally only. `cases.json` has one case, `inbox_page4_last`, that asks for the
page after the last one (the cursor is null, so the oracle replays page 1); the harness mirrors that, the case should be fixed on the M2a side.

## Port

`eri-mail` listens on **8799** (`ERI_MAIL_LISTEN`, default `127.0.0.1:8799`). 8798 is taken by `eri-finance-engine` and
`eri-finance-match`; 8795 and 8797 are used elsewhere in this repository. 8799 was free in the repository, in the host's compose
projects and in `ss -ltn` on 2026-12-23. Re-check before the first compose entry.

## The exception to "Rust never runs DDL" (approved 2026-12-23)

Scope: **only** the per-mailbox SQLite stores of ERI Mail (`meta.db`, `fts.db`). Everything else (Postgres, every other SQLite) keeps the
rule of `rust.md`.

1. The schema of those stores belongs to `eri-mail-core`: versioned migrations on `PRAGMA user_version`, **one-way** (no down
   migrations), each one in a single transaction together with the version bump.
2. Before the **first** migration of a **real** store, `eri-mail` copies the store (`meta.db`, `fts.db`, `keys.json`) next to it and keeps
   the copy until the next successful start; no copy, no migration.
3. A reader refuses a store whose version is **below** what it needs (`store_unavailable`) and never migrates it; migrating is an explicit
   step of the writer process, never a side effect of a GET.
4. The migration numbers continue the Python ones (1 base, 2 conversations) and the format stays readable by the Python oracle until the
   Python store is removed.
5. **No DDL against any real mailbox until the core is reviewed and the owner gives the go for the real stores.** Until then everything runs
   on invented copies. This slice contains no DDL at all: the stores are opened with `SQLITE_OPEN_READ_ONLY`.

## Trust and placeholders

- The person and the actor kind come from `X-ERI-Person` / `X-ERI-Actor-Kind` headers. That is a **placeholder** for the signed actor of
  `eri-authz` / `eri-actorsig`. **Risk:** anyone who can reach the port can read any person's mail by naming them in a header. Until the
  signed actor is wired, port 8799 must not be published (no host port mapping, no reverse-proxy route, not on `caddy-network`); it may
  be reached only from the container that calls it, over a private network, and the default bind is `127.0.0.1`.
- The person -> mailbox chips come from `mailboxes.json` (`ERI_MAIL_MAILBOXES_FILE`), until the Brain API provides them.
- Mailbox `mode` (`live` / `index`) is not read yet: every listed mailbox is treated as `index`; `live` -> `included:false` is next.
- Logs carry no mail text, address or query; errors carry stable `mail.*` codes.
