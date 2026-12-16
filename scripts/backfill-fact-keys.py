#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Retroactively assign fact_key to already-stored distilled memories, then
collapse each single-valued fact to exactly one live value.

WHY THIS EXISTS
---------------
Until 2026-07-27 the document distiller had no notion of a single-valued fact.
Every monthly payslip from Paperless produced its own timeless memory, so the
brain ended up holding 34 live, mutually contradictory answers to "what is
Alice's salary". The weekly full-consolidation could not help: it collapses
near-identical duplicates, and these are genuinely *different values of the same
fact*, which is a different problem.

ingest.py now asks the model for a `fact_key` and eri-brain-api retires the previous
value on write (_supersede_by_fact_key). This script applies the same treatment
to the memories that were stored before that existed.

DATE HANDLING — read this before trusting the ordering
------------------------------------------------------
The winner of a fact_key group is the one with the newest valid_from. For these
old memories valid_from is unreliable: eri-brain-api stamped it with the ingestion
date, and the real document date is NOT recoverable — distill_candidates only
covers 7 of 428 of them, and the markdown mirror records the export time, not the
document date. So the only real evidence left is the fact text itself, which very
often carries its own period ("net salary for May 2030 is 1000.00"). The LLM
is therefore asked to extract a date from the text, and we only overwrite
valid_from when it finds one AND the stored value looks like an ingestion stamp
(within a day of created_at). Where no date can be recovered we fall back to
created_at ordering and label that group as a guess in the output.

SAFETY
------
Postgres is reached through `docker exec psql`, the same pattern as
full-consolidation.py and backfill-categories.py — deliberately, not by
convenience: the mem0 database publishes no host port and lives on an internal
docker network, so a psycopg2 connection to a guessed host reaches *a different
Postgres*. Ask me how I know.

Memory is bounded by construction (a few hundred rows, small LLM batches), but
run it behind a limit anyway — this host has been frozen once by an unbounded
allocation:

    bash -c 'ulimit -v 4000000; python3 backfill-fact-keys.py --apply'

Nothing is ever deleted. Losers are soft-marked with tags += 'superseded' plus
superseded_by/superseded_at, exactly like full-consolidation.py, and eri-brain-api's
search already filters that tag out. Re-runs are safe: rows already tagged are
skipped.

Default is a DRY RUN. Pass --apply to write.
"""
import argparse, json, os, re, subprocess, time, urllib.request
from datetime import datetime, timezone
import _secrets

LLM_URL = _secrets.llm_chat_url()
LLM_KEY = _secrets.llm_key()
LLM_MODEL = _secrets.llm_model()

PROMPT = """You are classifying already-stored personal memories so duplicates of the same fact can be collapsed.

For EACH numbered fact below decide two things.

1. `fact_key`: is this a SINGLE-VALUED fact — something the person has exactly one of at a time, where a newer value REPLACES the older one rather than coexisting with it? Salary, home address, employer, phone number, bank account, contracted electric power, health insurer are single-valued. If yes, return a stable snake_case key that MUST be identical for every fact describing the same thing, whatever the value: salary_gross_monthly, salary_net_monthly, home_address, employer, electricity_power_kva, health_insurer, bank_iban. Distinguish gross from net, monthly from annual — they are different facts.

A fact_key names ONE ATOMIC VALUE — a number, an amount, a date, an address, a single name — never a topic, a category, or a bundle of clauses. Test it like this: two facts may share a key ONLY if they are different VALUES of the same measurable thing, such that stating both at once would be a contradiction. "Salary is 1000" and "salary is 1100" contradict: same key. "The notice period is N months" and "the contract has a non-compete clause" do NOT contradict — they are separate clauses that coexist, so they get NO key, even though both concern the employment contract. Never invent umbrella keys like employment_contract_terms, insurance_details, account_info: collapsing those destroys real facts. When in doubt return null — a duplicate is a nuisance, a deleted fact is a loss.

If the fact legitimately accumulates (a distinct commitment, a distinct asset, a distinct relationship, a distinct contractual clause, a one-off event), return null.

2. `valid_from`: does the TEXT ITSELF state when the fact became true or which period it covers? "net salary for May 2030" -> 2030-05-31. "contract started on March 1, 2030" -> 2030-03-01. "bill for December 2029-January 2030" -> 2030-01-31. Use the LAST day of the period when only a month is given. Return null if the text carries no period at all. Never invent, never guess from context you do not have.

Return JSON only: an array of objects {"i": <number>, "fact_key": <string or null>, "valid_from": "YYYY-MM-DD" or null}. One object per input fact, same numbering, no commentary.

FACTS:
%s
"""


UMBRELLA = re.compile(r"(_terms|_details|_info|_conditions|_clauses|_data|_settings)$")


def sql(query):
    return subprocess.run(
        ["docker", "exec", "-i", _secrets.pg_container(), "psql", "-U", "mem0",
         "-d", "mem0", "-t", "-A"],
        input=query, capture_output=True, text=True, check=True).stdout


def _sql_str(s):
    return "'" + str(s).replace("'", "''") + "'"


def llm(prompt, max_tokens=4000):
    req = urllib.request.Request(
        LLM_URL, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {LLM_KEY}"},
        data=json.dumps({
            "model": LLM_MODEL, "max_tokens": max_tokens, "temperature": 0,
            # gemma is a reasoning model: with thinking on it spends the whole
            # budget in reasoning_content and returns an EMPTY content — a silent
            # failure. Measured 2026-07-27: 45s vs 3.6s per call. This is
            # classification; there is nothing to think about.
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": prompt}]}).encode())
    with urllib.request.urlopen(req, timeout=600) as r:
        msg = json.load(r)["choices"][0]["message"]
    return msg.get("content") or ""     # never the thought (reasoning_content): a draft is not an answer


def fetch(limit):
    """One JSON document out of psql: memory text can contain tabs and newlines,
    so column-separated output is not safe here."""
    out = sql(
        "SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM ("
        "  SELECT id::text AS id, payload->>'user_id' AS user_id, payload->>'data' AS data,"
        "         payload->>'valid_from' AS valid_from, payload->>'created_at' AS created_at"
        "  FROM mem0_memories"
        "  WHERE (payload->>'distilled')='true'"
        "    AND NOT (payload ? 'fact_key')"
        "    AND NOT COALESCE(payload->'tags' ?| array['superseded'], false)"
        "  ORDER BY payload->>'created_at'"
        f" LIMIT {int(limit)}) t;")
    return json.loads(out.strip() or "[]")


def looks_like_ingest_stamp(valid_from, created_at):
    """valid_from within a day of created_at == eri-brain-api's default, not evidence."""
    if not valid_from or not created_at:
        return True
    try:
        vf = datetime.strptime(valid_from[:10], "%Y-%m-%d").date()
        ca = datetime.fromisoformat(created_at.replace("Z", "+00:00")).date()
        return abs((vf - ca).days) <= 1
    except (ValueError, TypeError):
        return True


def classify(rows):
    listing = "\n".join(f"{i}. {(r['data'] or '')[:300]}" for i, r in enumerate(rows))
    out = llm(PROMPT % listing)
    m = re.search(r"\[.*\]", out, re.DOTALL)
    if not m:
        raise RuntimeError("no JSON array in LLM reply")
    return json.loads(m.group())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write to the DB (default: dry run)")
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--batch", type=int, default=20)
    ap.add_argument("--include-guesses", action="store_true",
                    help="also collapse groups whose winner has no real date (default: skip them)")
    args = ap.parse_args()

    rows = fetch(args.limit)
    by_id = {r["id"]: r for r in rows}
    print(f"memorie distillate vive senza fact_key: {len(rows)}")
    if not rows:
        return

    decided = {}
    for start in range(0, len(rows), args.batch):
        chunk = rows[start:start + args.batch]
        try:
            items = classify(chunk)
        except Exception as e:
            print(f"  batch {start}-{start+len(chunk)}: FALLITO ({e}) — saltato")
            continue
        n = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            try:
                idx = int(it.get("i"))
            except (TypeError, ValueError):
                continue
            if not 0 <= idx < len(chunk):
                continue
            fk = re.sub(r"[^a-z0-9_]", "",
                        str(it.get("fact_key") or "").strip().lower().replace(" ", "_"))[:60]
            # Belt and braces against umbrella keys. The first dry run produced
            # `employment_contract_terms` grouping 14 facts that coexist happily —
            # probation period, non-compete, confidentiality, collective agreement —
            # and would have deleted 13 of them. The prompt now forbids this; this
            # guard catches the cases where it slips through anyway.
            if UMBRELLA.search(fk):
                print(f"      [guard] scartata chiave ombrello '{fk}'")
                fk = ""
            vf = str(it.get("valid_from") or "").strip()
            if vf and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", vf):
                vf = ""
            decided[chunk[idx]["id"]] = (fk, vf)
            n += 1
        print(f"  batch {start}-{start+len(chunk)}: {n} classificate")
        time.sleep(0.2)

    keyed = {k: v for k, v in decided.items() if v[0]}
    print(f"\nfatti a valore singolo riconosciuti: {len(keyed)} su {len(decided)} classificati")

    # 1) fact_key, plus a better valid_from when the fact text supplied one
    stmts, dates_fixed = [], 0
    for mid, (fk, vf) in decided.items():
        row = by_id[mid]
        patch = {}
        if fk:
            patch["fact_key"] = fk
        if vf and looks_like_ingest_stamp(row["valid_from"], row["created_at"]):
            patch["valid_from"] = vf
            dates_fixed += 1
        if patch:
            stmts.append("UPDATE mem0_memories SET payload = payload || "
                         f"{_sql_str(json.dumps(patch))}::jsonb WHERE id = {_sql_str(mid)};")
    print(f"valid_from recuperati dal testo del fatto: {dates_fixed}")

    # 2) collapse each fact_key group to one live value
    # Evidence beats artefact. A memory whose date was recovered from its own text
    # (or whose stored valid_from is not just the ingestion stamp) outranks one
    # still carrying mid-July 2026 because that is when it happened to be scanned.
    # Without this the undated ones win every group by construction — their fake
    # date is always the most recent — and the dry run showed exactly that: a
    # partial-month payslip superseding the previous full month's real value.
    groups = {}
    for mid, (fk, vf) in keyed.items():
        row = by_id[mid]
        eff = vf or (row["valid_from"] or "")
        dated = bool(vf) or not looks_like_ingest_stamp(row["valid_from"], row["created_at"])
        groups.setdefault((row["user_id"], fk), []).append(
            (mid, eff, row["created_at"] or "", (row["data"] or "")[:70], dated))

    total_sup = 0
    print("\ngruppi con piu' di un valore vivo:")
    for (user, fk), members in sorted(groups.items()):
        if len(members) < 2:
            continue
        members.sort(key=lambda m: (m[4], m[1], m[2]))   # dated first, then date
        keep, losers = members[-1], members[:-1]
        if not keep[4] and not args.include_guesses:
            # No real date anywhere in the group: the winner would be decided by
            # ingestion order, i.e. a coin flip. The third dry run showed why that
            # is not acceptable — under bank_iban the coin flip archived the only
            # memory actually containing the IBAN, because those three "facts" were
            # three different payment arrangements rather than one evolving value.
            # Mis-grouping and no-date correlate: both mean the evidence is thin.
            # A duplicate is a nuisance, a wrongly archived fact is a loss.
            print(f"  {user}/{fk}: {len(members)} valori → SALTATO (nessuna data reale, "
                  f"scelta arbitraria) — usa --include-guesses per forzare")
            continue
        guess = ""
        print(f"  {user}/{fk}: {len(members)} valori → tengo [{keep[1] or '?'}] \"{keep[3]}\"{guess}")
        for lo in losers:
            print(f"      superseded [{lo[1] or '?'}] \"{lo[3]}\"")
        total_sup += len(losers)
        stamp = json.dumps({"superseded_by": keep[0],
                            "superseded_at": datetime.now(timezone.utc).date().isoformat()})
        for lo in losers:
            stmts.append(
                "UPDATE mem0_memories SET payload = payload || " + _sql_str(stamp) + "::jsonb "
                "|| jsonb_build_object('tags', COALESCE(payload->'tags','[]'::jsonb) || "
                + _sql_str(json.dumps(["superseded"])) + "::jsonb) "
                f"WHERE id = {_sql_str(lo[0])} "
                "AND NOT COALESCE(payload->'tags' ?| array['superseded'], false);")

    if args.apply and stmts:
        sql("BEGIN;\n" + "\n".join(stmts) + "\nCOMMIT;")

    print(f"\n{'APPLICATO' if args.apply else 'DRY RUN'}: {total_sup} memorie superseded, "
          f"{len(keyed)} fact_key assegnati, {dates_fixed} date corrette")
    if not args.apply:
        print("Rilancia con --apply per scrivere.")


if __name__ == "__main__":
    main()
