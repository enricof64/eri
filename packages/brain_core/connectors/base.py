# SPDX-License-Identifier: MPL-2.0
"""Base class and data types every connector is built on.

A connector is one external service the Second Brain can read from. Everything
about it lives in a single file: the declarative metadata that drives the
settings UI and the validation, plus the three functions that make it run.

    list()   what exists at the source, cheaply, as references
    fetch()  the actual content of one reference
    owner()  which user a reference belongs to

The split matters. `list()` returns a `DocRef` carrying a *version* (an ETag, a
modification date, a hash of the summary) so the pipeline can decide to skip a
document without ever downloading it — that is the difference between a 3-minute
and a 40-minute cycle. `fetch()` is therefore called only for what actually
changed, and it is the only step allowed to be expensive.

The pipeline around those three functions (incremental window, staleness
detection, markdown mirror, RAG queueing, deletion of what disappeared) is
written once and lives outside the connector. Nothing here talks to the database
or to the services: this is a library, importable from a test with no network.

Two scopes, and the distinction is the whole design:

  per_user  Each person holds their own account on that service (Monica,
            Dawarich, Immich…). Credentials live in one row per user, and the
            owner of an imported document is simply the user whose credentials
            fetched it.

  shared    One server instance holds everybody's material and documents are
            attributed by a routing rule — Nextcloud folder, Paperless tag,
            AFFiNE workspace, SiYuan notebook. One credential set for the whole
            deployment, so only an administrator may touch it.

Field types: text · url · secret · int · bool. `secret` is never returned in
clear by the API: reads are masked, and writes go through PATCH so an unchanged
field can be omitted rather than round-tripping the mask back into the database.
"""

from dataclasses import dataclass, field as _dc_field
from typing import Any

SCOPE_PER_USER = "per_user"
SCOPE_SHARED = "shared"

# Field types allowed in a descriptor. `validate()` in the registry knows only
# these: adding one means teaching it there, in one place only.
FIELD_TYPES = ("text", "url", "secret", "int", "bool")


def field(key: str, label: str, type_: str = "text", **kw) -> dict:
    """Field descriptor. `help` shows under the input; `placeholder` inside it.

    Deliberately returns a plain dict and not a dataclass: this structure is
    serialised to the dashboard as JSON exactly as it is, and it must stay
    byte-compatible with the historical catalog.
    """
    return {"key": key, "label": label, "type": type_,
            "required": kw.get("required", False),
            "secret": type_ == "secret",
            "default": kw.get("default", ""),
            "placeholder": kw.get("placeholder", ""),
            "help": kw.get("help", "")}


@dataclass
class Connection:
    """One configured account for one connector.

    `owner` is who configured it and who owns the documents it brings in by
    default. `shared_with` lists other users who may read those documents: a
    family Nextcloud or a shared Monica is configured once and then shared,
    instead of forcing everybody to paste the same password. It is part of the
    contract from day one because retrofitting sharing later would mean
    rewriting every ownership decision in the pipeline.

    `config` holds the validated field values (secrets in clear — this object
    never leaves the server; the API hands out `mask()`ed copies).
    """
    service: str
    owner: str
    config: dict = _dc_field(default_factory=dict)
    shared_with: list = _dc_field(default_factory=list)
    enabled: bool = True

    @property
    def readers(self) -> list:
        """Every user allowed to see what this connection imports, owner first."""
        seen, out = set(), []
        for user in [self.owner, *self.shared_with]:
            user = (user or "").strip().lower()
            if user and user not in seen:
                seen.add(user)
                out.append(user)
        return out

    def get(self, key: str, default: Any = "") -> Any:
        return self.config.get(key, default)

    def int_(self, key: str, default: int) -> int:
        """Config value as int, falling back on anything unparseable."""
        try:
            return int(str(self.config.get(key, "")).strip() or default)
        except (TypeError, ValueError):
            return default


@dataclass
class DocRef:
    """A pointer to one item at the source, cheap to obtain.

    `ref_id` must be stable across cycles — it becomes the RAG `doc_id`, so a
    changing id means duplicates instead of updates. `version` is whatever the
    source offers to detect a change without downloading (ETag, mtime, hash);
    when the source offers nothing, leave it empty and let `fetch()` hash the
    content instead.
    """
    ref_id: str
    title: str = ""
    version: str = ""
    owner_hint: str = ""
    source_date: str = ""
    url: str = ""
    extra: dict = _dc_field(default_factory=dict)


@dataclass
class Document:
    """The content of one `DocRef`, ready to be indexed.

    `text` empty means 'nothing worth indexing here' and is a legitimate result
    (an empty note, an image with no readable text): the pipeline records the
    version as handled so the same file is not downloaded again next cycle.
    """
    ref_id: str
    title: str
    text: str
    file_type: str = "text"
    content_hash: str = ""
    source_date: str = ""
    metadata: dict = _dc_field(default_factory=dict)


class Connector:
    """One external service. Subclass, fill the metadata, implement three methods.

    Metadata are class attributes rather than an `__init__` so that the registry
    can read them without instantiating anything, and so a connector file stays
    readable as a declaration.
    """

    # ── identity and presentation ──────────────────────────────────────────
    key: str = ""                    # catalog key, stable: it is stored in the database
    label: str = ""
    icon: str = ""
    category: str = ""
    summary: str = ""
    docs: str = ""                   # URL of the service's documentation
    unlocks: str = ""                # one line, English: what linking it enables in ERI
    scope: str = SCOPE_PER_USER
    # Discovery (install/discover.py, design §19.1): the image names (last path part, no tag) that mean this service and the
    # port it listens on inside its container. NOT serialised in the catalog: only the helper reads them.
    images: tuple = ()
    default_port: int = 0

    # ── configuration ──────────────────────────────────────────────────────
    fields: list = []                # [field(...), ...]
    env: dict = {}                   # field → historical environment variable
    routing: dict = {}               # attribution rule (shared scope only)
    consumers: list = []             # services that read this connector
    provided_by: str = ""            # service whose env to use as a fallback (primary)
    reuses: str = ""                 # key of another connector whose credentials are reused

    # ── several accounts per person (e.g. several mailboxes) ───────────────
    # `multi`: each person can connect N instances of the same connector,
    # each with an id of their choosing (`personale`, `lavoro`). The registry
    # stores them as `<key>:<id>` rows of brain_user_services; the routes
    # `/v1/users/<u>/services/<key>/instances/<id>` manage them, while the
    # historical one-row routes remain for single-instance connectors.
    # `exclusive`: boolean fields that may be true in at most ONE instance
    # (e.g. `default`, the default sender): saving one as true turns the others off.
    multi: bool = False
    max_instances: int = 10
    exclusive: tuple = ()

    # Name under which the ingest records the source: normally the key, but
    # `caldav` writes `calendar` and `wealthfolio` writes `wealth`.
    source: str = ""

    # The connector can test its own credentials (`probe`): the UI shows the
    # "Test" button. Only True is serialised, for historical parity.
    testable: bool = False

    # ── ingest and ask hooks (declarative, NOT part of the catalog) ────────
    # `ingest_sources`: the sources this connector brings into the nightly ingest cycle, as
    # `(source_id, "package.module:function", order)`. The function is an `async def f()` with no
    # arguments (it reads its own configuration). `order` fixes the position in the cycle (built-in
    # sources use 10..140, an add-on that leaves the default runs after them and before `digest`).
    # `source_id` is the name recorded in `ingest_source_status`: never change one.
    ingest_sources: tuple = ()
    # `ask_layer`: name of the `/v1/ask` layer this connector can feed ("" = none), with the words
    # that make a query worth asking it, per language. `ask_terms` opens the layer, and
    # `ask_detail_terms` asks for its fine-grained rows (e.g. individual transactions).
    ask_layer: str = ""
    ask_terms: dict = {}
    ask_detail_terms: dict = {}

    # Position in the catalog. Used only by the UI; whoever adds a connector can
    # ignore it and it ends up at the bottom, in alphabetical order.
    order: int = 1000

    # ── derived metadata ───────────────────────────────────────────────────
    @classmethod
    def source_name(cls) -> str:
        return cls.source or cls.key

    @classmethod
    def vocabulary(cls, detail: bool = False) -> frozenset:
        """Every trigger word of the ask layer, across all the languages declared."""
        table = cls.ask_detail_terms if detail else cls.ask_terms
        return frozenset(w for words in table.values() for w in words)

    @classmethod
    def is_shared(cls) -> bool:
        return cls.scope == SCOPE_SHARED

    @classmethod
    def meta(cls) -> dict:
        """Catalog entry, in the exact shape the dashboard and the API expect.

        Optional keys are omitted when unset rather than emitted empty: a
        `"docs": ""` would make the UI render a dead link, and it would break
        equality with the historical catalog.
        """
        out = {"label": cls.label, "icon": cls.icon, "category": cls.category,
               "scope": cls.scope, "summary": cls.summary,
               "fields": [dict(f) for f in cls.fields],
               "env": dict(cls.env), "consumers": list(cls.consumers)}
        if cls.multi:
            out["multi"] = True
            out["max_instances"] = int(cls.max_instances)
            if cls.exclusive:
                out["exclusive"] = list(cls.exclusive)
        if cls.docs:
            out["docs"] = cls.docs
        if cls.unlocks:
            out["unlocks"] = cls.unlocks
        if cls.source:
            out["source"] = cls.source
        if cls.routing:
            out["routing"] = dict(cls.routing)
        if cls.testable:
            out["testable"] = True
        if cls.provided_by:
            out["provided_by"] = cls.provided_by
        if cls.reuses:
            out["reuses"] = cls.reuses
        return out

    # ── connection test ("Test" button in the connected forms) ────────────
    def probe(self, cfg: dict):
        """The ONE cheap request that proves `cfg` works, or None (no test).

        Return `{"method", "url", "headers"?, "params"?, "json"?}`. Pure: it
        builds the request, eri-brain-api sends it (`POST /v1/users/<u>/services/
        <key>/test`) and reports only success and the HTTP status, never the
        body. Override in credential connectors; `cfg` holds secrets in clear.
        """
        return None

    def probe_ok(self, status: int, body) -> bool:
        """Did the probe succeed? `body` is the decoded JSON or the text."""
        return 200 <= status < 300

    def probe_summary(self, status: int, body):
        """OPTIONAL: what the probe response says about the account, as a single
        non-negative integer: `{"count": N}` (how many documents, items...), or
        None. Closed on purpose: it feeds the outcome a model reads («412
        documents found»), so it can never carry text from the remote server."""
        return None

    # ── effective configuration and verification (optional) ────────────────
    def resolve(self, cfg: dict) -> dict:
        """The configuration a CONSUMER needs, derived from what the person
        typed (e.g. provider presets: an address @gmail.com implies Gmail's
        IMAP/SMTP hosts). Applied by eri-brain-api's internal connections route,
        never shown in the UI. Default: unchanged."""
        return dict(cfg or {})

    def problems(self, cfg: dict) -> list:
        """Connector-specific validation beyond field types (allowed ports,
        enumerations). Human-readable problems; empty = acceptable."""
        return []

    async def check(self, cfg: dict):
        """Protocol-native connection test for services that do not speak HTTP
        (IMAP/SMTP...). Return `{"ok": bool, "reason": str, ...}` with NO
        server text and NO secret in it, or None when there is no test.
        `cfg` is the resolved configuration, secrets in clear."""
        return None

    # ── execution interface ────────────────────────────────────────────────
    async def list(self, conn: Connection) -> list:
        """Enumerate what exists at the source, as cheaply as the API allows.

        Return `list[DocRef]`. Prefer one paginated call over one call per item,
        and always fill `version` when the source exposes one.
        """
        raise NotImplementedError

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        """Download and normalise one reference into a `Document`."""
        raise NotImplementedError

    def owner(self, conn: Connection, ref: DocRef) -> str:
        """Which user this reference belongs to.

        The default is right for every per-user connector: whoever owns the
        credentials owns the document. Shared connectors override it to apply
        their routing rule (folder, tag, workspace, notebook).
        """
        return ref.owner_hint or conn.owner
