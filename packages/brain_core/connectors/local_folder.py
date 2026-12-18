# SPDX-License-Identifier: MPL-2.0
"""Local folder — a plain directory of notes and documents, no service needed.

An Obsidian vault, a Logseq graph, a NAS share, a folder of Markdown, text and
PDF files: the operator mounts it read-only into the ingest container and a
person points ERI at a sub-folder of it. Nothing else runs; there is no account,
no token and no network.

What the person types is a path RELATIVE to one operator-declared root
(`ERI_LOCAL_FOLDERS_ROOT`, default `/data/folders`). That is the whole security
model: the connector can only ever look below that root, and the root only
contains what the operator chose to mount.

    list()   walks the folder, one DocRef per supported file (version = mtime+size)
    fetch()  Markdown/text → cleaned text; PDF/DOCX → a marker, the ingest extracts
    owner()  the person who configured the connection (default)

Binary formats are NOT parsed here. The PDF text layer, the OCR fallback and DOCX
already live in `eri-brain-ingest` (the same path Nextcloud files take); a library
cannot import them, so `fetch()` hands back `needs_extraction` and the ingest
source reads the bytes through `read_bytes()` and runs its own extractors.
"""

import fnmatch
import hashlib
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field

_PREFIX = "local_folder:"

DEFAULT_ROOT = "/data/folders"

TEXT_EXTS = (".md", ".markdown", ".txt", ".org", ".rst")
PDF_EXTS = (".pdf",)
DOCX_EXTS = (".docx",)

# Folders that are never indexed, anywhere in the tree. Names starting with a
# dot (.obsidian, .git, .trash, .stfolder…) are excluded separately, by rule;
# the ones listed here have no dot: dependencies, NAS recycle bins (Synology
# `#recycle` and `@eaDir`, Windows `$RECYCLE.BIN`) and Logseq's backups, which
# would duplicate every page in an old version.
IGNORED_DIRS = {"node_modules", "__pycache__", "venv", "#recycle", "@eadir",
                "$recycle.bin", "system volume information", "bak"}

# File names that look like secrets, NEVER indexed. List copied from
# `brain-assist/assist/project_local.py` (SECRET_FILES/SECRET_DIRS), because a
# library cannot import a service (CONTRIBUTING); plus `*password*` and
# `*passwd*`, which in a notes folder are the typical name of a password file.
# If one of the two lists changes, update the other.
SECRET_FILES = (".env", ".env.*", "*.env", "*.pem", "*.key", "id_*", "*.keystore", "*.jks",
                "*.p12", "*.pfx", "credentials*", "*.kdbx", ".netrc", ".pgpass", ".npmrc",
                ".pypirc", "*.tfstate", "*.tfstate.*", "*secret*.json", "*.ppk",
                "service-account*.json", "*token*.txt", ".htpasswd",
                "*password*", "*passwd*")
SECRET_DIRS = {"secrets", ".secrets", ".ssh", ".gnupg", ".aws", ".docker", ".kube"}
IGNORED_DIRS = IGNORED_DIRS | SECRET_DIRS


def _secret_name(name: str) -> bool:
    low = name.lower()
    return any(fnmatch.fnmatchcase(low, pat) for pat in SECRET_FILES)


# `.nobrain` is the same convention as notes and Nextcloud (tag `nobrain`):
# a file with this name in a folder excludes the WHOLE subtree.
MARKER = ".nobrain"

# Safety caps (file size and file count): a cap that *silently truncates* the
# listing would make whatever lies beyond look deleted, and the ingest cycle
# would remove it from the index. That is why exceeding the file count is an
# ERROR (cycle skipped), not a truncation.
DEFAULT_MAX_MB = 25
HARD_MAX_MB = 200
DEFAULT_MAX_FILES = 20000
HARD_MAX_FILES = 200000

_TRUE = {"1", "true", "si", "sì", "yes", "on"}


class LocalFolderError(ValueError):
    """The configured folder is not usable. The message is safe to log (no secrets)."""


def _flag(conn: Connection, key: str, default: bool) -> bool:
    raw = str(conn.get(key, "")).strip().lower()
    return default if raw == "" else raw in _TRUE


def folders_root() -> Path:
    """The operator's root. Read at call time so a test can repoint it."""
    return Path(os.environ.get("ERI_LOCAL_FOLDERS_ROOT") or DEFAULT_ROOT)


def _allowed_users() -> set:
    """Who may use the connector. Empty here means everyone (the library default);
    the compose file defaults the variable to the primary user, and `*` opts in
    everyone explicitly."""
    raw = os.environ.get("ERI_LOCAL_FOLDERS_USERS", "")
    users = {u.strip().lower() for u in raw.split(",") if u.strip()}
    return set() if "*" in users else users


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def resolve_folder(conn: Connection) -> tuple:
    """(real_root, real_folder) for a connection, or raise LocalFolderError.

    The typed path is relative to the root. An absolute path is tolerated only if,
    after resolving it, it lies under the root; `..`, NUL bytes and symlinks that
    leave the root are refused. Both ends go through `realpath` BEFORE the
    comparison: comparing the typed string is the classic bypass.
    """
    allowed = _allowed_users()
    if allowed and (conn.owner or "").strip().lower() not in allowed:
        raise LocalFolderError("this person is not allowed to index server folders "
                               "(ERI_LOCAL_FOLDERS_USERS)")
    root = folders_root()
    if not root.is_dir():
        raise LocalFolderError("no folder is mounted: set ERI_FOLDERS_DIR and restart")
    real_root = os.path.realpath(root)
    typed = str(conn.get("path", "")).strip().replace("\\", "/")
    if not typed:
        raise LocalFolderError("the folder path is empty")
    if "\x00" in typed:
        raise LocalFolderError("invalid folder path")
    if any(part == ".." for part in typed.split("/")):
        raise LocalFolderError("the folder path must not contain '..'")
    candidate = typed if os.path.isabs(typed) else os.path.join(real_root, typed)
    real_folder = os.path.realpath(candidate)
    if not _inside(real_folder, real_root):
        raise LocalFolderError("the folder is outside the mounted root")
    if not os.path.isdir(real_folder):
        raise LocalFolderError("the folder does not exist under the mounted root")
    return real_root, real_folder


def _kind(name: str, conn: Connection) -> str:
    low = name.lower()
    if low.endswith(TEXT_EXTS):
        return "text"
    if low.endswith(PDF_EXTS) and _flag(conn, "pdf", True):
        return "pdf"
    if low.endswith(DOCX_EXTS) and _flag(conn, "docx", True):
        return "docx"
    return ""


def _extra_ignored(conn: Connection) -> set:
    return {p.strip().lower() for p in str(conn.get("ignore", "")).split(",") if p.strip()}


def _max_bytes(conn: Connection) -> int:
    mb = min(max(conn.int_("max_mb", DEFAULT_MAX_MB), 1), HARD_MAX_MB)
    return mb * 1024 * 1024


def walk(conn: Connection) -> list:
    """Blocking walk → [(relpath_to_root, size, mtime_ns, kind)]. Sorted, deterministic.

    Never follows a directory symlink (no loops, no escape). A file symlink is kept
    only if its target is still under the root. Hidden entries, ignored folders and
    any folder holding a `.nobrain` marker are pruned before descending.
    """
    real_root, real_folder = resolve_folder(conn)
    ignored = IGNORED_DIRS | _extra_ignored(conn)
    cap_bytes = _max_bytes(conn)
    cap_files = min(max(conn.int_("max_files", DEFAULT_MAX_FILES), 1), HARD_MAX_FILES)
    out: list = []
    stack = [real_folder]
    while stack:
        here = stack.pop()
        try:
            entries = sorted(os.scandir(here), key=lambda e: e.name)
        except OSError:
            continue
        if any(e.name == MARKER for e in entries):
            continue
        for e in entries:
            name = e.name
            if name.startswith(".") or name.startswith("~$") or name.lower() in ignored:
                continue
            if _secret_name(name):
                continue
            try:
                if e.is_symlink():
                    target = os.path.realpath(e.path)
                    if not _inside(target, real_root) or not os.path.isfile(target):
                        continue          # escapes the root, or a directory link
                    st = os.stat(target)
                elif e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                    continue
                elif e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                else:
                    continue
            except OSError:
                continue
            kind = _kind(name, conn)
            if not kind or st.st_size > cap_bytes:
                continue
            out.append((os.path.relpath(e.path, real_root).replace(os.sep, "/"),
                        st.st_size, st.st_mtime_ns, kind))
            if len(out) > cap_files:
                raise LocalFolderError(
                    f"more than {cap_files} files: narrow the folder or raise "
                    "'Maximum files' (the cycle is skipped so nothing is deleted)")
    out.sort()
    return out


# ── Markdown: frontmatter, wikilinks, tags ────────────────────────────────

_FRONT = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z)", re.S)
_FENCE = re.compile(r"(^|\n)(```|~~~).*?(\n(?:```|~~~)[ \t]*(?=\n|\Z)|\Z)", re.S)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_WIKI_EMBED = re.compile(r"!\[\[([^\]\n]+)\]\]")
_WIKI = re.compile(r"\[\[([^\]\n]+)\]\]")
_COMMENT = re.compile(r"%%.*?%%", re.S)
# #tag as Obsidian reads it: not inside a word or a URL, and with at least one
# letter (so `#1` and `#123` do not become tags). The leading `#` of a
# Markdown heading is followed by a space and does not match.
_TAG = re.compile(r"(?<![\w/#&\[(])#([^\W\d][\w/-]*|\d+[\w/-]*[^\W\d][\w/-]*)")
_LOGSEQ_PROP = re.compile(r"^[ \t]*([A-Za-z][\w-]*)::[ \t]*(.*)$", re.M)
_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def _split_list(value: str) -> list:
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return [p.strip().strip("'\"") for p in value.split(",") if p.strip().strip("'\"")]


def parse_frontmatter(text: str) -> tuple:
    """(properties, body). A small reader for the YAML subset notes really use.

    Scalars, `[a, b]` and block lists (`- a`). Not a YAML parser on purpose: PyYAML
    is not a dependency of this folder, and an unreadable block must never stop a
    note from being indexed, so anything it cannot read is simply left out.
    """
    m = _FRONT.match(text)
    if not m:
        return {}, text
    props: dict = {}
    key = None
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = re.match(r"^\s+-\s+(.*)$", line) or re.match(r"^-\s+(.*)$", line)
        if item and key:
            props.setdefault(key, [])
            if isinstance(props[key], list):
                props[key].append(item.group(1).strip().strip("'\""))
            continue
        kv = re.match(r"^([A-Za-z_][\w -]*):[ \t]*(.*)$", line)
        if not kv:
            continue
        key = kv.group(1).strip().lower().replace(" ", "_")
        val = kv.group(2).strip()
        if val == "":
            props[key] = []
        elif val.startswith("["):
            props[key] = _split_list(val)
        else:
            props[key] = val.strip("'\"")
    return props, text[m.end():]


def _as_list(value) -> list:
    if isinstance(value, list):
        return [str(v).strip().lstrip("#") for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        parts = _split_list(value) if ("," in value or "[" in value) else value.split()
        return [v.lstrip("#") for v in parts if v.lstrip("#")]
    return []


def _mask_code(text: str) -> str:
    """Blank out code (same length) so `#include` and `[[x]]` in code are not read as tags or links."""
    text = _FENCE.sub(lambda m: m.group(1) + " " * (len(m.group(0)) - len(m.group(1))), text)
    return _INLINE_CODE.sub(lambda m: " " * len(m.group(0)), text)


def _outside_code(text: str, fn) -> str:
    """Apply `fn` to the parts of `text` that are not code (fenced or inline)."""
    spans = sorted((m.start(), m.end()) for rx in (_FENCE, _INLINE_CODE) for m in rx.finditer(text))
    out, pos = [], 0
    for start, end in spans:
        if start < pos:
            continue
        out.append(fn(text[pos:start]))
        out.append(text[start:end])
        pos = end
    out.append(fn(text[pos:]))
    return "".join(out)


def _wikilink_text(inner: str) -> tuple:
    """`Page#Heading|alias` → (readable text, target page)."""
    target, _, alias = inner.partition("|")
    page = target.split("#", 1)[0].split("^", 1)[0].strip()
    shown = alias.strip() or target.replace("#", " > ").replace("^", " ").strip()
    return shown, page


def clean_markdown(text: str) -> dict:
    """Frontmatter + body → {title, text, tags, links, props, excluded}. Pure.

    Wikilinks keep their words (`[[Page|alias]]` → alias) and their targets go to
    `links`; embeds (`![[file]]`) are dropped because they are pictures or whole
    other notes, `%%comments%%` are removed. Tags come from the frontmatter
    (`tags`/`tag`), Logseq `tags::` properties and inline `#tags`.
    """
    text = text.replace("\r\n", "\n")
    props, body = parse_frontmatter(text)
    body = _COMMENT.sub("", body)
    masked = _mask_code(body)
    tags = _as_list(props.get("tags") or props.get("tag"))
    for m in _LOGSEQ_PROP.finditer(masked):
        if m.group(1).lower() in ("tags", "tag"):
            tags += [t.strip().strip("[]#") for t in re.split(r"[,\s]+", m.group(2)) if t.strip("[]# ")]
    tags += [m.group(1) for m in _TAG.finditer(masked)]
    seen, uniq = set(), []
    for t in tags:
        t = t.strip().lstrip("#")
        if t and t.lower() not in seen:
            seen.add(t.lower())
            uniq.append(t)
    links: list = []

    def _sub(m):
        shown, page = _wikilink_text(m.group(1))
        if page and page not in links:
            links.append(page)
        return shown

    body = _outside_code(body, lambda t: _WIKI.sub(_sub, _WIKI_EMBED.sub("", t)))
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    title = str(props.get("title") or "").strip()
    if not title:
        h1 = re.search(r"^#[ \t]+(.+?)[ \t]*#*[ \t]*$", body, re.M)
        title = h1.group(1).strip() if h1 else ""
    excluded = (str(props.get("nobrain", "")).strip().lower() in _TRUE
                or any(t.lower() == "nobrain" for t in uniq))
    return {"title": title, "text": body, "tags": uniq, "links": links,
            "props": props, "excluded": excluded}


def _iso_day_from_mtime(mtime_ns: int) -> str:
    return datetime.fromtimestamp(mtime_ns / 1e9, tz=timezone.utc).strftime("%Y-%m-%d")


class LocalFolder(Connector):
    key = "local_folder"
    label = "Folder of notes"
    icon = "📁"
    category = "note"
    scope = SCOPE_PER_USER
    docs = ("https://github.com/enricof64/eri/blob/main/docs/install/quickstart.md"
            "#index-a-folder-of-notes-obsidian-logseq-nas")
    summary = ("A folder on the server — an Obsidian vault, a Logseq graph, a NAS share, "
               "Markdown, text and PDF files — read-only, with no other service.")
    unlocks = "The notes and documents in a folder of yours, in search and in chat."
    order = 155

    fields = [
        field("path", "Folder", "text", required=True, placeholder="my-vault",
              help="Path inside the folder the administrator mounted for ERI "
                   "(ERI_FOLDERS_DIR), e.g. «my-vault» or «nas/documents». "
                   "«.» is the whole mounted folder."),
        field("pdf", "Include PDF files", "bool", default="true",
              help="Uses the text layer, and OCR for scans when an OCR service is configured."),
        field("docx", "Include Word (.docx) files", "bool", default="true"),
        field("ignore", "More folders to skip", "text", placeholder="Templates, Archive",
              help="Optional, comma-separated folder names. Always skipped: names starting "
                   "with «.» (.obsidian, .git, .trash), node_modules, NAS recycle bins, and "
                   "any folder that contains an empty file called .nobrain."),
        field("max_mb", "Largest file (MB)", "int", default=str(DEFAULT_MAX_MB),
              help="Bigger files are skipped."),
        field("max_files", "Maximum files", "int", default=str(DEFAULT_MAX_FILES),
              help="If the folder holds more, the pass stops with an error instead of "
                   "indexing part of it."),
    ]

    # New, with no historical variables for the fields: the root belongs to the
    # operator (ERI_LOCAL_FOLDERS_ROOT), not to the person.
    env = {}
    consumers = ["eri-brain-ingest"]
    ingest_sources = (
        ("local_folder", "ingest_core.sources.local_folder:ingest_local_folder", 130),
    )

    def problems(self, cfg: dict) -> list:
        """Reject what can never work or never be safe, as the person types it."""
        typed = str((cfg or {}).get("path", "")).strip().replace("\\", "/")
        out = []
        if "\x00" in typed:
            out.append("The folder path contains an invalid character.")
        if any(part == ".." for part in typed.split("/")):
            out.append("The folder path must not contain «..».")
        return out

    async def list(self, conn: Connection) -> list:
        """Every supported file below the folder, one DocRef each.

        The walk is blocking disk I/O, so it runs in a thread. `version` is
        `mtime_ns-size`: a changed file is noticed without reading it.
        """
        import asyncio

        found = await asyncio.to_thread(walk, conn)
        refs = []
        for rel, size, mtime_ns, kind in found:
            refs.append(DocRef(
                ref_id=f"{_PREFIX}{rel}",
                title=Path(rel).stem,
                version=f"{mtime_ns}-{size}",
                source_date=_iso_day_from_mtime(mtime_ns),
                extra={"rel": rel, "kind": kind, "size": size},
            ))
        return refs

    def read_bytes(self, conn: Connection, ref: DocRef) -> bytes:
        """The bytes of one file, re-validated against the root. Read-only.

        The path is rebuilt from the ref and checked again: `list()` ran earlier
        and the tree can change (or be swapped for a symlink) in between.
        """
        real_root, _folder = resolve_folder(conn)
        rel = ref.ref_id.removeprefix(_PREFIX)
        real = os.path.realpath(os.path.join(real_root, rel))
        if not _inside(real, real_root) or not os.path.isfile(real):
            raise LocalFolderError("file is outside the folder or no longer exists")
        cap = _max_bytes(conn)
        with open(real, "rb") as f:
            data = f.read(cap + 1)
        if len(data) > cap:
            raise LocalFolderError("file is larger than the size cap")
        return data

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        """Markdown/text → cleaned text. PDF and DOCX → a marker for the ingest.

        `excluded` in the metadata means the note opts out (`nobrain` in its
        frontmatter or as a tag): the ingest then removes it from the index.
        """
        import asyncio

        rel = ref.ref_id.removeprefix(_PREFIX)
        kind = ref.extra.get("kind") or ("pdf" if rel.lower().endswith(".pdf") else "text")
        if kind in ("pdf", "docx"):
            return Document(ref_id=ref.ref_id, title=ref.title, text="", file_type=kind,
                            source_date=ref.source_date,
                            metadata={"needs_extraction": True, "path": rel})
        data = await asyncio.to_thread(self.read_bytes, conn, ref)
        raw = data.decode("utf-8", errors="replace")
        if rel.lower().endswith((".md", ".markdown")):
            note = clean_markdown(raw)
        else:
            note = {"title": "", "text": raw.replace("\r\n", "\n").strip(), "tags": [],
                    "links": [], "props": {}, "excluded": False}
        title = note["title"] or ref.title
        lines = [note["text"]]
        if note["tags"]:
            lines.append("Tags: " + ", ".join(note["tags"]))
        text = "\n\n".join(x for x in lines if x).strip()
        if text and title not in text.split("\n", 1)[0]:
            text = f"{title}\n\n{text}"
        date = _DATE.match(str(note["props"].get("date") or note["props"].get("created") or ""))
        return Document(
            ref_id=ref.ref_id, title=title, text="" if note["excluded"] else text,
            file_type="text" if kind == "text" else kind,
            source_date=date.group(1) if date else ref.source_date,
            content_hash=hashlib.md5(text.encode()).hexdigest(),
            metadata={"path": rel, "tags": note["tags"], "links": note["links"][:50],
                      "excluded": note["excluded"]},
        )
