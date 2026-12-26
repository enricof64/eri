# SPDX-License-Identifier: MPL-2.0
"""ERI Mail exporter for scripts/eri-export.py (kind `python`): one person's mailbox copies as mbox (or a bundle of `.eml`
files), through the mail routes brain-assist already has (`POST /v1/mail/mailboxes/{m}/export`, then `GET .../exports/{id}`;
`docs/dev/eri-mail-import.md` for the way back).

    "mail-alice": {"kind": "python", "path": "/opt/eri-export/mail.py", "scope": {"owner": "alice"},
        "opaque": ["mailboxes"],
        "options": {"base_url": "http://brain-assist:8790", "token_file": "/etc/eri-export/alice.token",
                    "person": "alice", "format": "mbox", "dry_run": false},
        "restore": ["python3", "-I", "/opt/eri-export/mail.py", "restore",
                    "--base-url", "http://brain-assist:8790", "--token-file", "/etc/eri-export/alice.token"]}

`token_file` is a person-scoped bearer token (mode 0600, never printed): the routes are the person's own, so one module entry
per person and nothing of anybody else can come back. The mail lives under `mailboxes/<id>/` and is listed under `opaque`
(it is hashed, never parsed). `mailboxes.jsonl` has one row per mailbox: id, mode, message count, format, exported yes/no.
`format`: `mbox` (needs a full copy; one file per mailbox) or `eml` (the same mails, one `.eml` file each). A mailbox that only
keeps an index (no message text) is exported as `index.jsonl` (the server refuses mbox for it); a mailbox that is live-only
has no copy on the server and is listed as not exported.

`dry_run: true` writes ONLY `mailboxes.jsonl` with the counts from the usage route: no message leaves the server, nothing is
created on it. Every export is checked: the number of messages in the file must equal what the server says it exported.
The export route allows 3 exports a minute per person: a 429 is waited out (`rate_wait_s`, default 21, up to `rate_retries`, default 4
times). Each real export also leaves a plaintext copy in the person's mail store on the server for 24 hours (there is no delete
route); `dry_run` creates none. As built, the mail routes accept only the person's OWN interactive session (`require_person`: never a
token an agent holds, never the LAN break-glass), so a bearer token that is not that session is answered 403 and the module reports
it: an unattended run needs a decision (see docs/dev/eri-export.md).
The restore hook uploads the mbox files to the import routes and plans (a dry run on the server, counts only); with
ERI_EXPORT_APPLY=1 it confirms the import into a NEW archive (idempotent: a mail already stored is skipped).
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _exporthelp as H  # noqa: E402

SEP = re.compile(rb"^From MAILER-DAEMON ")
EXPORT_PATH = "/v1/mail/mailboxes"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@-]{0,127}$")


def _auth(options: dict) -> tuple[str, dict]:
    base = H.check_url(options.get("base_url", ""), bool(options.get("allow_insecure_http")))
    tok = H.read_secret_file(options.get("token_file", ""), "token file")
    return base, {"Authorization": f"Bearer {tok}"}


def split_mbox(path: str, eml_dir: str) -> int:
    """Write each message of an mbox (as our export writes it) to eml_dir/NNNNNN.eml. Returns the count."""
    os.makedirs(eml_dir, mode=0o700, exist_ok=True)
    n, buf = 0, None

    def flush():
        if buf is None:
            return
        data = b"".join(buf)
        if data.endswith(b"\n\n"):
            data = data[:-1]                                         # the blank line the writer adds after each message
        fd = os.open(os.path.join(eml_dir, f"{n:06d}.eml"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as g:
            g.write(data)
    with open(path, "rb") as f:
        for line in f:
            if SEP.match(line):
                flush()
                n, buf = n + 1, []
            elif buf is not None:
                buf.append(re.sub(rb"^>(>*From )", rb"\1", line))       # mboxrd: take one `>` off
    flush()
    return n


def count_mbox(path: str) -> int:
    with open(path, "rb") as f:
        return sum(1 for line in f if SEP.match(line))


def _start_export(base: str, hdr: dict, mid: str, kind: str, retries: int, wait: float) -> dict:
    """POST the export. The route allows 3 exports a minute per person (a 429 `mail.rate`): wait a window and try again."""
    for attempt in range(retries + 1):
        try:
            return H.http_json("POST", f"{base}{EXPORT_PATH}/{mid}/export", hdr, {"format": kind})
        except H.ExporterError as e:
            if e.status != 429 or attempt >= retries:
                raise
            time.sleep(wait)
    raise H.fail("export rate limit")


def export(out: str, options: dict) -> dict:
    person = str(options.get("person") or "")
    if not person:
        raise H.fail("option 'person' is needed")
    fmt = options.get("format", "mbox")
    if fmt not in ("mbox", "eml"):
        raise H.fail("format must be mbox or eml")
    base, hdr = _auth(options)
    dry = bool(options.get("dry_run"))
    only = options.get("mailboxes")
    listing = H.http_json("GET", base + EXPORT_PATH, hdr)
    boxes = [b for b in (listing.get("mailboxes") if isinstance(listing, dict) else None) or []
             if isinstance(b, dict) and ID_RE.match(str(b.get("id", ""))) and b.get("owner_kind", "person") == "person"
             and (not only or b["id"] in only)]
    rows, used = [], set()
    for b in boxes:
        mid = b["id"]
        usage = H.http_json("GET", f"{base}{EXPORT_PATH}/{mid}/usage", hdr)
        mode = str(usage.get("mode") or b.get("mode") or "live")
        count = int(usage.get("messages") or 0)
        folder = H.safe_name(mid)
        while folder in used:
            folder += "_"
        used.add(folder)
        row = {"owner": person, "mailbox": mid, "folder": folder, "mode": mode, "messages": count, "format": "none", "exported": False}
        if not dry and mode in ("index", "full") and count > 0:
            kind = "mbox" if mode == "full" else "ndjson"
            job = _start_export(base, hdr, mid, kind, int(options.get("rate_retries", 4)), float(options.get("rate_wait_s", 21)))
            eid, said = str(job.get("export_id", "")), job.get("messages")
            if not re.fullmatch(r"x[0-9a-f]{16}", eid) or not isinstance(said, int):
                raise H.fail("the export answer is not what was expected")
            target = os.path.join(out, "mailboxes", folder, "mail.mbox" if kind == "mbox" else "index.jsonl")
            H.download(f"{base}{EXPORT_PATH}/{mid}/exports/{eid}", hdr, target, int(options.get("timeout", 3600)))
            got = count_mbox(target) if kind == "mbox" else sum(1 for ln in open(target, "rb") if ln.strip())
            if got != said:
                raise H.fail(f"a mailbox file holds {got} messages, the server says {said}")
            row.update(messages=said, exported=True, format=kind)
            if kind == "mbox" and fmt == "eml":
                n = split_mbox(target, os.path.join(out, "mailboxes", folder, "eml"))
                os.remove(target)
                if n != said:
                    raise H.fail("splitting a mailbox lost messages")
                row["format"] = "eml"
        rows.append(row)
    with open(os.path.join(out, "mailboxes.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    return {"records": len(rows), "version": "1", "dry_run": dry}


# ------------------------------------------------------------------ restore hook
def _plan(base: str, hdr: dict, path: str, wait: int) -> dict:
    size = os.path.getsize(path)
    job = H.http_json("POST", f"{base}/v1/mail/import/uploads", hdr, {"filename": "restore.mbox", "size": size})
    up, chunk = job["id"], int(job.get("chunk_bytes") or 8 * 1024 * 1024)
    with open(path, "rb") as f:
        off = 0
        while off < size:
            part = f.read(chunk)
            st, data = H.http("PUT", f"{base}/v1/mail/import/uploads/{up}/chunk?offset={off}", {**hdr, "Content-Type": "application/octet-stream"},
                              part, 600)
            if st >= 400:
                raise H.fail(f"the upload was refused (HTTP {st})")
            off += len(part)
    H.http_json("POST", f"{base}/v1/mail/import/uploads/{up}/plan", hdr, {})
    return _wait(base, hdr, up, ("planned", "plan_failed", "failed"), wait)


def _wait(base: str, hdr: dict, up: str, done: tuple, wait: int) -> dict:
    end = time.time() + wait
    while time.time() < end:
        j = H.http_json("GET", f"{base}/v1/mail/import/uploads/{up}", hdr)
        if j.get("phase") in done:
            return j
        time.sleep(1.0)
    raise H.fail("the server did not finish in time")


def counts_only(rep) -> str:
    if not isinstance(rep, dict):
        return "no report"
    return ", ".join(f"{k}={v}" for k, v in sorted(rep.items()) if isinstance(v, int) and not isinstance(v, bool))


def restore(module_dir: str, apply: bool, base: str, hdr: dict, wait: int = 1500) -> int:
    bad = 0
    idx = os.path.join(module_dir, "mailboxes.jsonl")
    rows = [json.loads(ln) for ln in open(idx, encoding="utf-8") if ln.strip()]
    for r in rows:
        if not r.get("exported"):
            continue
        if r.get("format") != "mbox":
            why = ("an index-only copy holds no message text: there is nothing to import" if r.get("format") == "ndjson"
                   else "the mails are .eml files: join them into one mbox first, or use the file import by hand")
            print(f"mail restore: mailbox #{rows.index(r) + 1} is stored as {r.get('format')}: {why}")
            bad += 1
            continue
        path = os.path.join(module_dir, "mailboxes", r["folder"], "mail.mbox")
        try:
            job = _plan(base, hdr, path, wait)
            print(f"mail restore ({'APPLY' if apply else 'dry run'}): mailbox #{rows.index(r) + 1}: plan {job.get('phase')}: "
                  f"{counts_only(job.get('report'))}")
            if job.get("phase") != "planned":
                bad += 1
            elif apply:
                H.http_json("POST", f"{base}/v1/mail/import/uploads/{job['id']}/start", hdr,
                            {"confirm_token": job["confirm_token"], "label": "Restored"})
                fin = _wait(base, hdr, job["id"], ("done", "failed", "stopped", "canceled"), wait)
                print(f"  import {fin.get('phase')}: {counts_only(fin.get('report'))}")
                bad += fin.get("phase") != "done"
            else:
                H.http("DELETE", f"{base}/v1/mail/import/uploads/{job['id']}", hdr, None, 60)    # a dry run leaves nothing staged
        except H.ExporterError as e:
            print(f"mail restore: {e}", file=sys.stderr)
            bad += 1
    return 1 if bad else 0


def main(argv: list) -> int:
    def arg(name):
        return argv[argv.index(name) + 1] if name in argv and len(argv) > argv.index(name) + 1 else ""
    if not argv or argv[0] != "restore" or not arg("--base-url") or not arg("--token-file"):
        print("usage: mail.py restore --base-url URL --token-file FILE   (run by eri-export.py restore)", file=sys.stderr)
        return 2
    mod, apply = H.hook_env()
    try:
        base, hdr = _auth({"base_url": arg("--base-url"), "token_file": arg("--token-file")})
    except H.ExporterError as e:
        print(f"mail restore: {e}", file=sys.stderr)
        return 2
    return restore(mod, apply, base, hdr)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
