# SPDX-License-Identifier: MPL-2.0
"""ERI Mail, «mail from a file»: the file mailbox kind and the import jobs that fill it (docs/dev/eri-mail-import.md).

Two things live here, both small:

* **File mailboxes.** An archive imported from a file is a mailbox of its own (`source="file"`, id `file-<hex>`): read only, no
  provider behind it (`NullBackend` answers every provider question with «nothing»), no sync, no send, no write. The registry is
  one JSON file in the person's own store directory, so another person never sees it and a person's erasure takes it along.
* **Import jobs.** A job is an upload (chunked, resumable by offset), then a dry run (counts only), then, on the person's explicit
  confirmation, the import itself. State is a small `meta.json` next to the staged file; the work runs in one background thread per
  person. A restart leaves a job `interrupted`: running it again is safe because the library is idempotent.

Privacy: the staged file is plaintext mail, so it sits under the store directory in an opaque per-person folder (mode 0700), carries
no name (only a type-derived extension), is deleted when the import is done, and is swept after `MAIL_IMPORT_TTL_H`. A report, an
error, a log line and a response hold numbers and stable codes: no subject, address, label name, file name or path.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from .. import instance as _inst
from . import backend as B
from . import crypto, import_file as I, store as S
from .. import himalaya

log = logging.getLogger("brain-assist.mailclient.filemail")

PREFIX = "file-"
CHUNK_BYTES = 8 * 1024 * 1024
#: what a person may upload, by type: `.pst` is named so that it gets its own, helpful, refusal
ALLOWED = {"mbox": "mbox", "mbx": "mbox", "zip": "zip", "eml": "eml"}
PST = ("pst", "ost")
_UID = re.compile(r"^u[0-9a-f]{16}$")
_LIVE_PHASES = ("planning", "running")
PLAN_TTL_S = 3600
_LIVE: Dict[Tuple[str, str], threading.Event] = {}
_THREADS: Dict[Tuple[str, str], threading.Thread] = {}
_LOCK = threading.RLock()


class ImportErr(Exception):
    """A refusal with a stable code and an HTTP status; the text never holds a name, a path or mail content."""

    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status, self.code, self.extra = status, code, extra


def enabled() -> bool:
    return (_inst.getenv("MAIL_IMPORT_ENABLED") or "").strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(os.getenv(name) or default)))
    except ValueError:
        return default


def max_bytes() -> int:
    return _env_int("MAIL_IMPORT_MAX_GB", 30, 1, 2000) * 1024 ** 3


def ttl_s() -> float:
    return _env_int("MAIL_IMPORT_TTL_H", 48, 1, 24 * 30) * 3600.0


def max_jobs() -> int:
    return _env_int("MAIL_IMPORT_MAX_JOBS", 2, 1, 8)


def limits() -> Dict[str, Any]:
    return {"max_bytes": max_bytes(), "chunk_bytes": CHUNK_BYTES, "types": sorted(set(ALLOWED.values())), "ttl_h": int(ttl_s() // 3600),
            "pst": "unsupported"}


# ── where things live ───────────────────────────────────────────────────────

def person_dir(person: str) -> str:
    base = S.check_dir()
    return os.path.join(base, crypto.opaque_name(crypto.store_salt(base), "person", person))


def _root(person: str) -> str:
    d = os.path.join(person_dir(person), "import")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def _atomic(path: str, text: str) -> None:
    tmp = f"{path}.{os.getpid()}.{secrets.token_hex(3)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# ── the file mailboxes of a person ──────────────────────────────────────────

def _registry_path(person: str) -> str:
    return os.path.join(person_dir(person), "file-mailboxes.json")


def _clean_label(v: str) -> str:
    return re.sub(r"[\x00-\x1f<>]", "", (v or "")).strip()[:60]


def list_boxes(person: str) -> List[Dict[str, Any]]:
    """The person's file mailboxes (`[]` when the store is not set up: nothing to show, nothing to fail)."""
    try:
        with open(_registry_path(person), encoding="utf-8") as fh:
            rows = json.load(fh).get("boxes") or []
    except (OSError, ValueError, crypto.StoreUnavailable):
        return []
    return [r for r in rows if isinstance(r, dict) and re.match(r"^file-[0-9a-f]{10}$", str(r.get("id") or ""))]


def _write_boxes(person: str, rows: List[Dict[str, Any]]) -> None:
    _atomic(_registry_path(person), json.dumps({"boxes": rows}, separators=(",", ":")))


def add_box(person: str, label: str) -> Dict[str, Any]:
    with _LOCK:
        rows = list_boxes(person)
        entry = {"id": PREFIX + secrets.token_hex(5), "label": _clean_label(label) or "Archive", "created": int(time.time())}
        _write_boxes(person, rows + [entry])
    return entry


def forget_box(person: str, box_id: str) -> None:
    with _LOCK:
        _write_boxes(person, [r for r in list_boxes(person) if r["id"] != box_id])


def account_of(person: str, entry: Dict[str, Any]) -> himalaya.Account:
    return himalaya.Account(name=str(entry["id"]), email="", default=False, source="file", label=str(entry.get("label") or "Archive"), owner=person)


class NullBackend:
    """The backend of a file mailbox: there is no provider, so every question about one is answered with nothing. Messages are read from
    the store's own sealed copy (`full` mode); a message imported without its raw bytes says `mail.archive_only`."""
    kind = "file"
    caps: frozenset = frozenset()

    async def folders(self) -> List[B.Folder]:
        return [B.Folder("import", "Archive", role="inbox")]

    async def list(self, scope: Any, cursor: Optional[str], limit: int) -> B.Page:
        return B.Page([])

    async def thread(self, thread_id: str) -> List[B.Envelope]:
        raise B.MailError("mail.archive_only", "this archive keeps no copy of the message text")

    async def message(self, mid: str, *, fetch: str = "text") -> Any:
        raise B.MailError("mail.archive_only", "this archive keeps no copy of the message text")

    async def raw(self, mid: str) -> bytes:
        raise B.MailError("mail.archive_only", "this archive keeps no copy of the message text")

    async def attachment(self, mid: str, att_id: str) -> AsyncIterator[bytes]:
        raise B.MailError("mail.archive_only", "this archive keeps no copy of the message text")
        yield b""  # pragma: no cover - makes this an async generator

    async def search(self, q: Any, cursor: Optional[str], limit: int) -> B.Page:
        return B.Page([])

    async def changes(self, since: Optional[str]) -> B.Changes:
        return B.Changes(cursor="file")

    async def estimate(self) -> B.Estimate:
        return B.Estimate()


NULL = NullBackend()


def mark_ready(st: S.MailStore, complete: bool = False) -> None:
    """A file mailbox is «synced» from its first message on: reads come from the store, nothing asks a provider (and `status_of` never
    calls it stale). `complete` (the whole file was read) is what tells search its coverage of this archive is complete."""
    now = str(int(time.time()))
    st.set_state(cursor="file", state="idle", last_sync=now, last_ok=now)
    if complete:
        st.set_state(archive_done="1")


# ── an upload and its job: `meta.json` next to the staged file ───────────────

def _dir(person: str, uid: str) -> str:
    if not _UID.match(uid or ""):
        raise ImportErr(404, "import.not_found", "no such import")
    return os.path.join(_root(person), uid)


def _meta_path(person: str, uid: str) -> str:
    return os.path.join(_dir(person, uid), "meta.json")


def _data_path(person: str, uid: str, ext: str) -> str:
    return os.path.join(_dir(person, uid), f"data.{ext}")


def _read(person: str, uid: str) -> Dict[str, Any]:
    try:
        with open(_meta_path(person, uid), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        raise ImportErr(404, "import.not_found", "no such import") from None


def _save(person: str, uid: str, m: Dict[str, Any]) -> None:
    m["updated"] = int(time.time())
    _atomic(_meta_path(person, uid), json.dumps(m, separators=(",", ":")))


def _live(person: str, uid: str) -> bool:
    t = _THREADS.get((person, uid))
    return t is not None and t.is_alive()


def public(person: str, m: Dict[str, Any]) -> Dict[str, Any]:
    """What the client sees of a job: numbers, state and codes (never the token, never a path)."""
    return {"id": m["id"], "type": m["ext"], "size": m["size"], "received": m["received"], "phase": m["phase"],
            "created": m["created"], "updated": m["updated"], "report": m.get("report"), "progress": m.get("progress"),
            "mailbox": m.get("mailbox") or None, "error": m.get("error") or None, "options": m.get("options"),
            "confirm_token": (m.get("token") or None) if m["phase"] in ("planned", "stopped") else None,
            "resumable": (m["phase"] == "uploading" and m["received"] < m["size"]) or m["phase"] in ("interrupted", "stopped", "canceled", "plan_failed", "failed")}


def get(person: str, uid: str) -> Dict[str, Any]:
    with _LOCK:
        m = _read(person, uid)
        if m["phase"] in _LIVE_PHASES and not _live(person, uid):
            m["phase"] = "interrupted"              # the process died with the job in hand: running it again is safe
            m["error"] = m.get("error") or "import.interrupted"
            _save(person, uid, m)
        return m


def list_jobs(person: str) -> List[Dict[str, Any]]:
    out = []
    try:
        names = sorted(os.listdir(_root(person)))
    except (OSError, crypto.StoreUnavailable):
        return []
    for n in names:
        if _UID.match(n):
            try:
                out.append(get(person, n))
            except ImportErr:
                pass
    return sorted(out, key=lambda m: -m["created"])


def _ext_of(filename: str) -> str:
    ext = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    if ext in PST:
        raise ImportErr(415, "import.pst_unsupported", "Outlook .pst files are not supported: export to mbox first")
    if ext not in ALLOWED:
        raise ImportErr(415, "import.bad_type", "give an mbox file, a Google Takeout zip or a single .eml")
    return ALLOWED[ext]


def create_upload(person: str, filename: str, size: int) -> Dict[str, Any]:
    ext = _ext_of(filename)
    if size <= 0:
        raise ImportErr(422, "import.empty", "the file is empty")
    if size > max_bytes():
        raise ImportErr(413, "import.too_big", "this file is over the size limit of this server")
    err = None
    try:
        S.check_dir()
        crypto.load_master()
    except crypto.StoreUnavailable as e:
        err = e
    if err is not None:
        raise ImportErr(503, "mail.store_unavailable", "the mail store is not available")
    sweep(person)
    held = sum(m["size"] for m in list_jobs(person) if m["phase"] not in ("done",))
    free = shutil.disk_usage(S.store_dir()).free
    # the file, plus the same again for what the import stores from it (sealed copies), plus the store's own reserve
    if size * 2 + held + S._min_free_gb() * 1024 ** 3 > free:
        raise ImportErr(507, "import.no_space", "there is not enough free space on the server for this file")
    if len([1 for m in list_jobs(person) if m["phase"] != "done"]) >= 3:
        raise ImportErr(409, "import.too_many", "finish or discard one of your pending imports first")
    uid = "u" + secrets.token_hex(8)
    os.makedirs(_dir(person, uid), mode=0o700)
    now = int(time.time())
    m = {"id": uid, "ext": ext, "size": int(size), "received": 0, "phase": "uploading", "created": now, "updated": now}
    _save(person, uid, m)
    return m


def _have(person: str, uid: str, m: Dict[str, Any]) -> int:
    try:
        return os.path.getsize(_data_path(person, uid, m["ext"]))
    except OSError:
        return 0


def append_chunk(person: str, uid: str, offset: int, data: bytes) -> Dict[str, Any]:
    with _LOCK:
        m = get(person, uid)
        if m["phase"] != "uploading":
            raise ImportErr(409, "import.not_uploading", "this upload is already complete")
        have = _have(person, uid, m)
        if data and shutil.disk_usage(S.store_dir()).free - len(data) < S._min_free_gb() * 1024 ** 3:
            raise ImportErr(507, "import.no_space", "there is not enough free space on the server for this file")
        if offset != have:
            raise ImportErr(409, "import.bad_offset", "the server has a different number of bytes: continue from there", offset=have)
        if have + len(data) > m["size"]:
            raise ImportErr(413, "import.too_big", "more bytes than the declared size")
        if not data:
            return m
        fd = os.open(_data_path(person, uid, m["ext"]), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "ab") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        m["received"] = have + len(data)
        if m["received"] == m["size"]:
            m["phase"] = "uploaded"
        _save(person, uid, m)
        return m


def discard(person: str, uid: str) -> None:
    with _LOCK:
        m = get(person, uid)
        if _live(person, uid):
            raise ImportErr(409, "import.busy", "stop the import first")
        shutil.rmtree(_dir(person, uid), ignore_errors=True)


def _drop_data(person: str, uid: str, m: Dict[str, Any]) -> None:
    try:
        os.remove(_data_path(person, uid, m["ext"]))
    except OSError:
        pass


def sweep(person: str) -> int:
    """Remove abandoned uploads (nothing happened for `MAIL_IMPORT_TTL_H`) and the staged files of finished ones."""
    n = 0
    try:
        names = os.listdir(_root(person))
    except (OSError, crypto.StoreUnavailable):
        return 0
    for name in names:
        if not _UID.match(name) or _live(person, name):
            continue
        try:
            m = _read(person, name)
        except ImportErr:
            shutil.rmtree(os.path.join(_root(person), name), ignore_errors=True)
            continue
        if time.time() - float(m.get("updated") or 0) > ttl_s():
            shutil.rmtree(os.path.join(_root(person), name), ignore_errors=True)
            n += 1
    return n


# ── plan (dry run) and start ─────────────────────────────────────────────────

def _options(raw: Dict[str, Any]) -> Dict[str, Any]:
    mm = raw.get("max_message_mb")
    return {"include_junk": bool(raw.get("include_junk")), "keep_raw": raw.get("keep_raw") is not False,
            "max_message_mb": max(1, min(100, int(mm))) if isinstance(mm, int) and not isinstance(mm, bool) else I.MAX_MESSAGE_MB}


def _sign(payload: Dict[str, Any]) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")
    key = crypto.load_master().wrap_key
    return raw + "." + hmac.new(key, b"import-plan|" + raw.encode(), hashlib.sha256).hexdigest()[:32]


def _open(token: str) -> Optional[Dict[str, Any]]:
    try:
        raw, sig = (token or "").rsplit(".", 1)
        want = hmac.new(crypto.load_master().wrap_key, b"import-plan|" + raw.encode(), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig.encode(), want.encode()):
            return None
        d = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
        return d if isinstance(d, dict) and float(d.get("exp", 0)) > time.time() else None
    except (ValueError, TypeError, crypto.StoreUnavailable):
        return None


def _digest(report: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:16]


def _claim(person: str, uid: str) -> threading.Event:
    with _LOCK:
        if any(p == person for p, _ in _LIVE):
            other = next(u for p, u in _LIVE if p == person)
            raise ImportErr(409, "import.busy", "an import of yours is already running", job_id=other)
        if len(_LIVE) >= max_jobs():
            raise ImportErr(429, "import.server_busy", "the server is busy importing: try again in a few minutes")
        ev = _LIVE[(person, uid)] = threading.Event()
        return ev


def _spawn(person: str, uid: str, target: Any) -> None:
    t = threading.Thread(target=target, name=f"mail-import-{uid[-4:]}", daemon=True)
    _THREADS[(person, uid)] = t
    t.start()


def wait_idle(timeout: float = 30.0) -> None:
    """For tests: wait for every job thread."""
    for t in list(_THREADS.values()):
        t.join(timeout)


def _target_box(person: str, mailbox: Optional[str]) -> Optional[Dict[str, Any]]:
    if not mailbox:
        return None
    entry = next((r for r in list_boxes(person) if r["id"] == mailbox), None)
    if entry is None:
        raise ImportErr(404, "mail.mailbox", "that mailbox is not yours")
    return entry


def _progress_cb(person: str, uid: str):
    last = [0.0]

    def cb(rep: I.Report) -> None:
        if time.monotonic() - last[0] < 1.0:
            return
        last[0] = time.monotonic()
        with _LOCK:
            try:
                m = _read(person, uid)
            except ImportErr:
                return
            m["progress"] = {k: rep.as_dict()[k] for k in ("messages", "new", "duplicate_in_store", "duplicate_in_file", "skipped_junk", "too_large", "unreadable")}
            _save(person, uid, m)
    return cb


def _fail(person: str, uid: str, code: str) -> None:
    with _LOCK:
        try:
            m = _read(person, uid)
        except ImportErr:
            return
        m["phase"] = "plan_failed" if m["phase"] == "planning" else "failed"
        m["error"] = code
        _save(person, uid, m)


def plan(person: str, uid: str, mailbox: Optional[str], raw_options: Dict[str, Any]) -> Dict[str, Any]:
    """Start the dry run: nothing is stored, the report is counts only. Needs the whole file."""
    with _LOCK:
        m = get(person, uid)
        if m["phase"] not in ("uploaded", "planned", "plan_failed", "interrupted", "stopped", "canceled", "failed") or _have(person, uid, m) != m["size"]:
            raise ImportErr(409, "import.not_uploaded", "the upload is not complete yet")
        _target_box(person, mailbox or m.get("mailbox") or None)           # a job that already has an archive goes on into it, not into a second one
        ev = _claim(person, uid)
        m.update(phase="planning", options=_options(raw_options), mailbox=mailbox or m.get("mailbox") or "", report=None, progress=None, error="", token="")
        _save(person, uid, m)

    def work() -> None:
        scratch = None
        try:
            entry = _target_box(person, m["mailbox"])
            if entry is not None:
                from . import service as V
                st = V.store_for(V.Box(person, account_of(person, entry), {"kind": "personal"}))
            else:
                scratch = st = S.MailStore(person, "dry-" + uid)           # a throwaway store: a new archive has nothing to compare with
            o = m["options"]
            rep = I.run_import(st, _data_path(person, uid, m["ext"]), dry_run=True, include_junk=o["include_junk"],
                               max_message_mb=o["max_message_mb"], should_stop=ev.is_set, on_progress=_progress_cb(person, uid))
            with _LOCK:
                cur = _read(person, uid)
                if rep.stopped == "canceled":
                    cur.update(phase="uploaded", error="")
                else:
                    report = rep.as_dict()
                    cur.update(phase="planned", report=report, progress=None, error="",
                               token=_sign({"u": person, "id": uid, "mb": cur["mailbox"], "o": cur["options"], "sz": cur["size"],
                                            "d": _digest(report), "exp": time.time() + PLAN_TTL_S, "n": secrets.token_hex(4)}))
                _save(person, uid, cur)
        except I.ImportError_ as e:
            _fail(person, uid, e.code)
        except crypto.StoreUnavailable:
            _fail(person, uid, "mail.store_unavailable")
        except Exception as e:  # noqa: BLE001 - one job never takes the process down
            log.warning("mail import plan failed (%s)", type(e).__name__)
            _fail(person, uid, "import.failed")
        finally:
            if scratch is not None:
                try:
                    scratch.delete_all()
                except Exception:  # noqa: BLE001
                    pass
            with _LOCK:
                _LIVE.pop((person, uid), None)

    _spawn(person, uid, work)
    return m


def token_of(person: str, uid: str) -> Optional[str]:
    return _read(person, uid).get("token") or None


def start(person: str, uid: str, token: str, label: str = "") -> Dict[str, Any]:
    """Run the import the person confirmed: the token must be the one the dry run issued, for this file and these options."""
    with _LOCK:
        m = get(person, uid)
        d = _open(token)
        if m["phase"] not in ("planned", "stopped") or _have(person, uid, m) != m["size"]:
            raise ImportErr(409, "import.not_planned", "run the check first")
        if d is None or d.get("u") != person or d.get("id") != uid or d.get("mb") != m.get("mailbox") or d.get("o") != m.get("options") \
                or d.get("sz") != m["size"] or (m.get("report") and d.get("d") != _digest(m["report"])):
            raise ImportErr(409, "import.confirm_required", "the check is out of date: run it again and confirm")
        ev = _claim(person, uid)
        m.update(phase="running", error="", label=_clean_label(label), progress=None)
        _save(person, uid, m)

    def work() -> None:
        try:
            from . import service as V
            o = m["options"]
            entry = _target_box(person, m["mailbox"])
            new_box = entry is None
            if entry is None:
                entry = add_box(person, m.get("label") or "Archive")
                with _LOCK:
                    cur = _read(person, uid)
                    cur["mailbox"] = entry["id"]
                    _save(person, uid, cur)
            box = V.Box(person, account_of(person, entry), {"kind": "personal"})
            st = V.store_for(box)
            rep = I.run_import(st, _data_path(person, uid, m["ext"]), dry_run=False, keep_raw=o["keep_raw"], include_junk=o["include_junk"],
                               max_message_mb=o["max_message_mb"], verdict=lambda e: V.verdict_of(e, box), should_stop=ev.is_set,
                               on_progress=_progress_cb(person, uid))
            mark_ready(st, complete=not rep.stopped)
            with _LOCK:
                cur = _read(person, uid)
                cur["report"] = rep.as_dict()
                cur["progress"] = None
                cur["token"] = ""
                if rep.stopped == "canceled":
                    cur["phase"] = "canceled"
                elif rep.stopped:
                    cur.update(phase="stopped", error="import." + rep.stopped)
                    cur["token"] = _sign({"u": person, "id": uid, "mb": cur["mailbox"], "o": cur["options"], "sz": cur["size"],
                                          "d": _digest(cur["report"]), "exp": time.time() + PLAN_TTL_S, "n": secrets.token_hex(4)})
                else:
                    cur["phase"] = "done"
                    _drop_data(person, uid, cur)
                _save(person, uid, cur)
            if new_box and rep.stopped and not st.all_ids():            # a new archive that got nothing is not left behind as an empty mailbox
                forget_box(person, entry["id"])
                V._STORES.pop((person, entry["id"]), None)
                st.delete_all()
        except I.ImportError_ as e:
            _fail(person, uid, e.code)
        except crypto.StoreUnavailable:
            _fail(person, uid, "mail.store_unavailable")
        except Exception as e:  # noqa: BLE001
            log.warning("mail import failed (%s)", type(e).__name__)
            _fail(person, uid, "import.failed")
        finally:
            with _LOCK:
                _LIVE.pop((person, uid), None)

    _spawn(person, uid, work)
    return m


def cancel(person: str, uid: str) -> Dict[str, Any]:
    with _LOCK:
        m = get(person, uid)
        ev = _LIVE.get((person, uid))
        if ev is None or m["phase"] not in _LIVE_PHASES:
            raise ImportErr(409, "import.not_running", "nothing is running for this import")
        ev.set()
        return m


def busy_on(person: str, box_id: str) -> bool:
    """Is a check or an import of this person writing to this archive right now?"""
    with _LOCK:
        for p, u in list(_LIVE):
            if p == person:
                try:
                    if _read(person, u).get("mailbox") == box_id:
                        return True
                except ImportErr:
                    pass
    return False


def reset() -> None:
    """For tests."""
    for ev in list(_LIVE.values()):
        ev.set()
    wait_idle(5)
    _LIVE.clear()
    _THREADS.clear()
