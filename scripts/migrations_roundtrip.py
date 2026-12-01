#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Round trip of every migration on a scratch Postgres (throwaway container).

    python3 scripts/migrations_roundtrip.py

1. applies every migrations/*.sql in order, recording each in schema_migrations
   like migrate.py does, and a SECOND time (a migration must be idempotent);
   it keeps the schema (pg_dump --schema-only) from before each one;
2. goes back down, newest first, with rollback/NNNN_*.sql, and after EACH down
   the schema must equal the one from before that migration, and its row must be
   gone from schema_migrations. It stops at the first irreversible migration
   (nothing below it can be undone, by definition);
3. applies the ups again: the schema must equal the one of step 1.

The image is the pgvector one of docker-compose.yml (same digest). The container
has no published port and a memory cap; it is removed on exit. Needs docker only
(the SQL goes in through `docker exec psql` on stdin, so a remote Docker daemon
works too). No real database is ever touched.
"""
from __future__ import annotations

import difflib
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "packages" / "brain_core" / "db"
sys.path.insert(0, str(DB))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import migrate  # noqa: E402
import migrations_gate as gate  # noqa: E402

NAME = f"eri-migrations-rt-{secrets.token_hex(4)}"
PW = secrets.token_hex(16)


# Tables a live install has because mem0-api creates them at start (the rollbacks
# rightly leave them alone), but the baseline does not: 0006 says so itself.
# Created first, so "the schema from before the migration" is what production had.
APP_CREATED = """
CREATE TABLE IF NOT EXISTS brain_settings (
    key        text PRIMARY KEY,
    value      jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at timestamptz NOT NULL DEFAULT now()
);
"""


def image() -> str:
    m = re.search(r"^\s*image:\s*(pgvector/pgvector:\S+)", (ROOT / "docker-compose.yml").read_text(), re.M)
    if not m:
        sys.exit("no pgvector image in docker-compose.yml")
    return m.group(1)


def docker(*args: str, stdin: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True, check=check)


def psql(sql: str) -> None:
    r = docker("exec", "-i", NAME, "psql", "-U", "rt", "-d", "rt", "-v", "ON_ERROR_STOP=1",
               "--single-transaction", "-q", "-f", "-", stdin=sql, check=False)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip()[-1500:])


def query(sql: str) -> str:
    return docker("exec", "-i", NAME, "psql", "-U", "rt", "-d", "rt", "-v", "ON_ERROR_STOP=1", "-qAt",
                  "-c", sql).stdout.strip()


def schema() -> list[str]:
    out = docker("exec", NAME, "pg_dump", "-U", "rt", "-d", "rt", "--schema-only", "--no-owner",
                 "--no-privileges").stdout
    return [l for l in out.splitlines() if l.strip() and not l.startswith("--") and not l.startswith("\\")]


def diff(a: list[str], b: list[str], what: str) -> str:
    return what + "\n" + "\n".join(list(difflib.unified_diff(a, b, "expected", "got", lineterm="", n=1))[:40])


def record(version: str) -> str:
    return f"\nINSERT INTO schema_migrations (version, checksum) VALUES ('{version}', 'roundtrip') ON CONFLICT DO NOTHING;\n"


def main() -> int:
    classes, problems = gate.classify(ROOT)
    if problems:
        print("\n".join(problems)); return 1
    migs = migrate.discover_migrations(DB / "migrations")
    docker("run", "-d", "--rm", "--name", NAME, "--memory", "1g", "-e", f"POSTGRES_PASSWORD={PW}",
           "-e", "POSTGRES_USER=rt", "-e", "POSTGRES_DB=rt", image())
    failures: list[str] = []
    try:
        for _ in range(90):   # the image restarts once after its init scripts
            if docker("exec", NAME, "psql", "-U", "rt", "-d", "rt", "-qAt", "-c", "select 1", check=False).stdout.strip() == "1":
                time.sleep(2)
                if docker("exec", NAME, "psql", "-U", "rt", "-d", "rt", "-qAt", "-c", "select 1", check=False).stdout.strip() == "1":
                    break
            time.sleep(1)
        else:
            print("postgres did not start"); return 1
        psql(migrate.SCHEMA_MIGRATIONS_DDL)
        psql(APP_CREATED)
        broken = False

        before: dict[str, list[str]] = {}
        for m in migs:
            before[m.version] = schema()
            sql = (DB / "migrations" / f"{m.version}.sql").read_text(encoding="utf-8")
            psql(sql + record(m.version))
            once = schema()
            psql(sql)                                   # second run: a no-op
            if schema() != once:
                failures.append(diff(once, schema(), f"{m.version}: applying it twice changes the schema (not idempotent)"))
            print(f"up    {m.version}")
        top = schema()

        undone: list[str] = []
        for m in reversed(migs):
            kind, info = classes[m.version]
            if kind != "down":
                print(f"stop  {m.version}: irreversible ({info[:60]}...) — nothing below it can be undone")
                break
            psql((DB / "rollback" / f"{m.version}.sql").read_text(encoding="utf-8"))
            if query(f"SELECT count(*) FROM schema_migrations WHERE version='{m.version}'") != "0":
                failures.append(f"{m.version}: its down left the schema_migrations row")
            got = schema()
            if got != before[m.version]:
                failures.append(diff(before[m.version], got, f"{m.version}: after its down the schema is not the one from before it"))
                broken = True
                break
            undone.append(m.version)
            print(f"down  {m.version}")

        for v in ([] if broken else reversed(undone)):
            psql((DB / "migrations" / f"{v}.sql").read_text(encoding="utf-8") + record(v))
            print(f"up    {v} (again)")
        if not failures and schema() != top:
            failures.append(diff(top, schema(), "after down + up again the schema differs from the first one"))
    except RuntimeError as e:
        failures.append(f"SQL error: {e}")
    finally:
        docker("rm", "-f", NAME, check=False)
    if failures:
        print("\nFAILED\n" + "\n\n".join(failures))
        return 1
    print(f"\nok: {len(migs)} migrations up (idempotent), {len(undone)} undone newest-first with the schema "
          f"restored at every step, and re-applied to the same schema")
    return 0


if __name__ == "__main__":
    sys.exit(main())
