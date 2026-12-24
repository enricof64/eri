# SPDX-License-Identifier: MPL-2.0
"""Brain / memories exporter for scripts/eri-export.py (kind `python`): the data export of eri-brain-api
(`GET /v1/admin/export/{user|space}/{id}`, the administrator's own audited route; `eri-brain-api/brain_api/export.py`) unpacked
into plain files: `memories.jsonl`, `journal.jsonl`, `sessions.jsonl`, `graph.jsonl`, `documents.jsonl`, `notes.jsonl`,
`sms.jsonl`, `insights.jsonl`..., `profile.json`, `settings.json`, `assist.json`.

    "brain-alice": {"kind": "python", "path": "/opt/eri-export/brain.py",
        "options": {"base_url": "http://eri-brain-api:8000", "token_file": "/etc/eri-export/brain-admin.token",
                    "kind": "user", "id": "alice"}}

`token_file` holds an administrator bearer token (mode 0600, never printed). The route is audited on the server
(`export.admin`: layer names and counts, never content). One module entry per person or per workspace scope (`"kind": "space"`).
Do not put the generic `scope` key on this module: the export of a person also holds the person's own agents (`agent-<person>`),
so the exporter checks every row against the `scopes` list of the archive's own manifest instead (a row of any other owner fails).

Checks before anything is kept: the archive's own `MANIFEST.json` must list NO failed layer (`errors`; set `allow_gaps: true` only
when a known service is down and an incomplete copy is better than none); each `.jsonl` must hold exactly the number of rows the
manifest says; file names are plain names (no folders, no `..`); the unpacked size is capped. The archive's `MANIFEST.json` and
`README.txt` are kept as `source-manifest.json` and `source-README.txt`. Embeddings and secrets are not in the export (the route
withholds them). There is no restore hook: no importer for this format has been tried, so the module reports "readable, not
re-importable" and says so honestly.
"""
from __future__ import annotations

import io
import json
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _exporthelp as H  # noqa: E402

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")
MAX_UNPACKED = 8 * 1024 * 1024 * 1024
RENAMED = {"MANIFEST.json": "source-manifest.json", "README.txt": "source-README.txt"}


OWNER_KEYS = ("user_id", "owner", "owner_scope", "owner_id")


def check_owners(path: str, scopes: set) -> None:
    """Every row's ownership field must be one of the scopes the archive was built for. The export of a person includes the
    person's own agents (`agent-<person>`), so the allowed set is the archive's own `scopes`, not one name."""
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if isinstance(row, dict):
                for k in OWNER_KEYS:
                    v = row.get(k)
                    if isinstance(v, str) and v and v.lower() not in scopes:
                        raise H.fail("SCOPING: a row belongs to a scope outside the export's own")


def export(out: str, options: dict) -> dict:
    kind, ident = options.get("kind", "user"), str(options.get("id") or "")
    if kind not in ("user", "space") or not ID.match(ident):
        raise H.fail("options 'kind' (user|space) and 'id' are needed")
    base = H.check_url(options.get("base_url", ""), bool(options.get("allow_insecure_http")))
    hdr = {"Authorization": "Bearer " + H.read_secret_file(options.get("token_file", ""), "token file")}
    tmp = os.path.join(out, ".download.zip")
    try:
        H.download(f"{base}/v1/admin/export/{kind}/{ident}", hdr, tmp, int(options.get("timeout", 3600)))
        try:
            z = zipfile.ZipFile(tmp)
        except zipfile.BadZipFile:
            raise H.fail("the answer is not a zip") from None
        with z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            if sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise H.fail("the archive is larger than the limit")
            if any(not NAME.match(i.filename) for i in infos):
                raise H.fail("the archive holds a name that is not a plain file name")
            if "MANIFEST.json" not in {i.filename for i in infos}:
                raise H.fail("the archive has no MANIFEST.json")
            man = json.loads(z.read("MANIFEST.json"))
            if man.get("errors") and not options.get("allow_gaps"):
                raise H.fail("the server could not read " + str(len(man["errors"])) + " layer(s): the export would be incomplete")
            scopes = {str(x).lower() for x in (man.get("scopes") or [])}
            if not scopes:
                raise H.fail("the archive's manifest names no scopes")
            written = 0
            for i in infos:
                dst = os.path.join(out, RENAMED.get(i.filename, i.filename))
                with z.open(i) as src, open(dst, "xb") as g:
                    for block in iter(lambda: src.read(1 << 20), b""):
                        g.write(block)
                os.chmod(dst, 0o600)
            declared = 0
            for name, n in (man.get("files") or {}).items():
                if name.endswith(".jsonl"):
                    declared += int(n)
                    p = os.path.join(out, name)
                    got = sum(1 for ln in open(p, "rb") if ln.strip()) if os.path.isfile(p) else -1
                    if got != int(n):
                        raise H.fail("a layer file holds a different number of rows than the archive's manifest")
                    check_owners(p, scopes)
                    written += got
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return {"records": declared, "version": "1"}
