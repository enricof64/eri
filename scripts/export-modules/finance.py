# SPDX-License-Identifier: MPL-2.0
"""ERI Finance exporter for scripts/eri-export.py (kind `python`): a read-only dump of ONE person's native portfolio through
the finance service's export route (`docs/operate/finance-portfolio.md`, "Export (no lock-in)"; format
`eri.finance.portfolio.export/v1`).

    "finance-alice": {"kind": "python", "path": "/opt/eri-export/finance.py", "scope": {"owner": "alice"},
        "options": {"url": "http://finance.internal.test:8000/app/view/v1/native/portfolio/export",
                    "person": "alice", "headers_file": "/etc/eri-export/finance-headers.json",
                    "age_recipients_file": "/etc/eri-export/recipients.txt"},
        "restore": ["python3", "-I", "/opt/eri-export/finance.py", "restore", "--importer", "/opt/import-portfolio.sh"]}

Per-person scoping: the request is made AS that person (header `X-Brain-User`), so the service answers with that person's
portfolio only, and the package carries no person id; one module entry per person. `headers_file` is a JSON object of the
service credential headers, mode 0600, never printed.

What is checked before anything is kept: the format, that every file of the package matches the package's own manifest (sha256
and row count), and that the answer holds nothing outside the documented file names. The files are written as the service
named them (`manifest.json`, `settings.json`, `instruments.ndjson`, `splits.ndjson`, `activities.ndjson`, `prices.csv`).
`age_recipients_file` (public recipients only) encrypts each file at rest as `<name>.age`, straight from memory into age: no
plain copy is ever written; the server then cannot read its own export, which is the point: keep the private key elsewhere. A route that is absent (HTTP 404/501) is a clear module error.

Restore hook (`finance.py restore [--importer CMD] [--identity KEYFILE]`): dry run validates the package and prints counts. With
ERI_EXPORT_APPLY=1 it runs the operator's importer (an executable that reads the folder in ERI_EXPORT_MODULE_DIR, normally a
wrapper around `finance_agent.native.portfolio.export.import_package`). Without `--importer` it refuses to apply: no importer
has been tried, so none is assumed. Encrypted files need `--identity` and are decrypted into a private temporary folder.
"""
from __future__ import annotations

import base64
import binascii
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _exporthelp as H  # noqa: E402

FORMAT = "eri.finance.portfolio.export/v1"
ALLOWED = {"manifest.json", "settings.json", "instruments.ndjson", "splits.ndjson", "activities.ndjson", "prices.csv"}
MAX_UNPACKED = 2 * 1024 * 1024 * 1024


def rows_of(name: str, data: bytes) -> int:
    lines = [ln for ln in data.decode("utf-8").splitlines() if ln.strip()]
    if name.endswith(".ndjson"):
        for ln in lines:
            json.loads(ln)
        return len(lines)
    if name.endswith(".csv"):
        return max(len(lines) - 1, 0)
    return 0


def validate(files: dict) -> dict:
    """Check the package against its own manifest. Returns {name: rows}. Raises ExporterError."""
    if "manifest.json" not in files:
        raise H.fail("the package has no manifest.json")
    try:
        man = json.loads(files["manifest.json"])
    except ValueError:
        raise H.fail("the package manifest is not JSON") from None
    if not isinstance(man, dict) or man.get("format") != FORMAT:
        raise H.fail(f"the package format is not {FORMAT}")
    listed = man.get("files")
    if not isinstance(listed, dict):
        raise H.fail("the package manifest lists no files")
    extra = set(files) - set(listed) - {"manifest.json"}
    if extra:
        raise H.fail("the package holds a file its manifest does not list")
    out = {}
    for name, meta in sorted(listed.items()):
        if name not in ALLOWED or name == "manifest.json":
            raise H.fail("the package names a file outside the documented set")
        if name not in files or not isinstance(meta, dict) or H.sha256_bytes(files[name]) != meta.get("sha256"):
            raise H.fail("a package file does not match its manifest (sha256)")
        try:
            n = rows_of(name, files[name])
        except (ValueError, UnicodeDecodeError):
            raise H.fail("a package file is malformed") from None
        if name.endswith((".ndjson", ".csv")) and n != meta.get("rows"):
            raise H.fail("a package file has a different row count than its manifest")
        out[name] = n
    return out


def unpack(zbytes: bytes) -> dict:
    files, total = {}, 0
    try:
        with zipfile.ZipFile(io.BytesIO(zbytes)) as z:
            for zi in z.infolist():
                if zi.is_dir():
                    continue
                if zi.filename not in ALLOWED:
                    raise H.fail("the package holds a file outside the documented set")
                total += zi.file_size
                if total > MAX_UNPACKED:
                    raise H.fail("the package is larger than the limit")
                files[zi.filename] = z.read(zi)
    except zipfile.BadZipFile:
        raise H.fail("the package is not a zip") from None
    return files


def export(out: str, options: dict) -> dict:
    person = str(options.get("person") or "")
    if not person:
        raise H.fail("option 'person' is needed")
    url = H.check_url(options.get("url", ""), bool(options.get("allow_insecure_http")))
    headers = H.read_headers_file(options.get("headers_file", ""))
    headers = {**headers, "X-Brain-User": person}
    if options.get("include_provider_prices"):
        url += "?provider_prices=true"
    if options.get("age_recipients_file"):
        H.check_recipients(options["age_recipients_file"])      # fail before asking for the data
    ans = H.http_json("POST", url, headers, {}, timeout=int(options.get("timeout", 120)))
    if not isinstance(ans, dict) or ans.get("format") != FORMAT:
        raise H.fail(f"the answer is not {FORMAT}")
    try:
        zbytes = base64.b64decode(ans.get("zip_base64", ""), validate=True)
    except (binascii.Error, ValueError):
        raise H.fail("the answer's zip_base64 is not base64") from None
    files = unpack(zbytes)
    counts = validate(files)
    rec = options.get("age_recipients_file")
    for name, data in sorted(files.items()):
        if rec:
            H.write_encrypted(os.path.join(out, name + ".age"), data, rec, options.get("age", ""))
        else:
            H.write_private(os.path.join(out, name), data)
    info = {"version": "1", "rows": sum(counts.values())}
    if rec:
        info["encrypted"] = True
    return info


# ------------------------------------------------------------------ restore hook
def _decrypt_to(src: str, identity: str, age: str) -> str:
    age = age or shutil.which("age") or ""
    if not age:
        raise H.fail("age binary not found")
    tmp = tempfile.mkdtemp(prefix="eri-finance-restore-")
    os.chmod(tmp, 0o700)
    try:
        for name in sorted(os.listdir(src)):
            if not name.endswith(".age"):
                continue
            r = subprocess.run([age, "-d", "-i", identity, "-o", os.path.join(tmp, name[:-4]), os.path.join(src, name)],
                               stdin=subprocess.DEVNULL, capture_output=True)
            if r.returncode != 0:
                raise H.fail("could not decrypt a file with this identity")
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return tmp


def restore(module_dir: str, apply: bool, importer: str = "", identity: str = "", age: str = "") -> int:
    tmp = ""
    try:
        work = module_dir
        names = os.listdir(module_dir)
        if any(n.endswith(".age") for n in names):
            if not identity:
                print("finance restore: the files are encrypted: pass --identity KEYFILE (kept off the server)", file=sys.stderr)
                return 2
            tmp = work = _decrypt_to(module_dir, identity, age)
        files = {n: open(os.path.join(work, n), "rb").read() for n in os.listdir(work) if os.path.isfile(os.path.join(work, n))}
        counts = validate(files)
        print(f"finance restore ({'APPLY' if apply else 'dry run'}): package valid, {len(counts)} files, "
              f"{sum(counts.values())} rows")
        if not apply:
            print("dry run: nothing imported")
            return 0
        if not importer:
            print("finance restore: no --importer configured: refusing to apply (no importer is assumed)", file=sys.stderr)
            return 2
        env = dict(os.environ, ERI_EXPORT_MODULE_DIR=work, ERI_EXPORT_APPLY="1")
        return subprocess.run([importer], env=env, stdin=subprocess.DEVNULL).returncode
    except H.ExporterError as e:
        print(f"finance restore: {e}", file=sys.stderr)
        return 1
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list) -> int:
    if not argv or argv[0] != "restore":
        print("usage: finance.py restore [--importer CMD] [--identity KEYFILE] [--age BIN]", file=sys.stderr)
        return 2
    opt = {}
    for flag in ("--importer", "--identity", "--age"):
        if flag in argv and len(argv) > argv.index(flag) + 1:
            opt[flag[2:]] = argv[argv.index(flag) + 1]
    mod, apply = H.hook_env()
    return restore(mod, apply, opt.get("importer", ""), opt.get("identity", ""), opt.get("age", ""))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
