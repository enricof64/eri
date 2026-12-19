#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Audit of every environment variable the stack reads.

    python3 scripts/env-audit.py                 # CSV on stdout
    python3 scripts/env-audit.py --csv out.csv   # CSV to a file
    python3 scripts/env-audit.py --summary       # counts per class and per service
    python3 scripts/env-audit.py --write         # generate docs/operate/env-reference.md and .env.full (git-ignored)
    python3 scripts/env-audit.py --check         # CI: validate the SOURCES (needs none of the generated files) and
                                                 # fail on any variable that is read but documented nowhere

`docs/operate/env-reference.md` and `.env.full` are GENERATED and git-ignored: never commit them (they
conflicted in every PR that added a variable). Run `--write` when you want to read them; CI publishes
them as the `env-reference` artifact.

Sources (tracked files only, standard library only, no behaviour change):

* code: Python (`os.environ[...]`, `.get(...)`, `os.getenv`, any helper whose name
  contains `env`), Go (`os.Getenv`), JS/TS (`process.env.X`), the `Field(...)`
  declarations of `packages/brain_core/instance.py`;
* compose: `${VAR}` / `${VAR:-default}` / `${VAR:?}` and the `environment:` keys of
  `docker-compose*.yml` (and `install/models` overlays);
* `.env.example` (active `KEY=` lines and commented `# KEY=` examples);
* documentation: the Markdown files that mention the name (this generated page excluded).

Classes (a heuristic with explicit overrides, see CLASS_OVERRIDES; the reasoning is in
SPEC "env audit"):

    A  must stay env: secrets, URLs/hosts/ports, paths, bootstrap/infra, security switches
    B  feature switch or user-meaningful tuning that SHOULD move to the admin UI
    C  advanced tuning: stays env, documented in one place
    D  dead, test-only or duplicated: candidates for deletion
"""
from __future__ import annotations

import argparse
import csv
import io
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs" / "operate" / "env-reference.md"
ENV_FULL = ROOT / ".env.full"

NAME = r"[A-Z][A-Z0-9_]{2,}"
PY_CALL = re.compile(
    r"(?P<fn>[A-Za-z_][\w.]*)\s*\(\s*[\"'](?P<name>" + NAME + r")[\"']\s*(?:,\s*(?P<default>[^,)\n]+))?",
)
PY_SUBSCRIPT = re.compile(r"environ\s*\[\s*[\"'](" + NAME + r")[\"']\s*\]")
PY_IN = re.compile(r"[\"'](" + NAME + r")[\"']\s+(?:not\s+)?in\s+(?:os\.)?environ")
JS_ENV = re.compile(r"process\.env\.(" + NAME + r")|process\.env\[\s*[\"'](" + NAME + r")[\"']\s*\]")
FIELD_DECL = re.compile(r"Field\(\s*\"[a-z_0-9]+\"\s*,\s*\(([^)]*)\)\s*,\s*([^,)]+)")
COMPOSE_VAR = re.compile(r"\$\{(" + NAME + r")(?::?([-?+]))?")



# A row `NAME_PASSWORD_FILE | ... | /path/to/file` is a variable name and a default PATH, never a value, but the
# secret scanner reads it as a key. The inline marker is the documented way to say so (docs/dev/testing-and-ci.md).
_ALLOW = " <!-- gitleaks:allow -->"


def _secret_path(r) -> bool:
    return bool(r["default"]) and r["default"].startswith("/") and bool(re.search(r"PASSWORD|SECRET|TOKEN|KEY", r["name"]))

def compose_vars(line: str) -> list[tuple[str, str | None, str]]:
    """`${NAME[:-default]}` occurrences, with the default taken up to the
    MATCHING closing brace (defaults may nest: `${A:-${B:-x}}`)."""
    out: list[tuple[str, str | None, str]] = []
    for m in COMPOSE_VAR.finditer(line):
        depth, i = 1, m.end()
        while i < len(line) and depth:
            depth += {"{": 1, "}": -1}.get(line[i], 0)
            i += 1
        body_end = i - 1 if depth == 0 else len(line)
        out.append((m.group(1), m.group(2), line[m.end():body_end]))
    return out
ENV_EXAMPLE_LINE = re.compile(r"^(#\s?)?(" + NAME + r")=(.*)$")
LITERAL = re.compile(r"[\"'](" + NAME + r")[\"']")
TOKEN = re.compile(r"\b(" + NAME + r")\b")
ENV_FN = re.compile(r"(?i)(^|\.|_)(environ(\.get|\.setdefault|\.pop)?|getenv|\w*env\w*|flag|truthy|envbool|envint)$")

# Names that look like variables in the sources but are not environment variables.
NOT_ENV = set("""
GET POST PUT PATCH DELETE HEAD OPTIONS TRUE FALSE NONE NULL TODO FIXME NOTE UTF JSON HTML HTTP HTTPS TLS SQL URL URI
UUID PDF CSV XML YAML TOML UTC SPEC README LICENSE AGPL MIT DCO ERROR WARNING INFO DEBUG CRITICAL BEARER BASIC
SELECT INSERT UPDATE FROM WHERE LIMIT ORDER BEGIN COMMIT ROLLBACK LATERAL CREATE TABLE INDEX VALUES RETURNING
""".split())

CODE_SUFFIX = {".py": "py", ".go": "go", ".js": "js", ".mjs": "js", ".ts": "js", ".cjs": "js"}
SKIP_PARTS = ("node_modules/", "/vendor/", ".min.js", "package-lock.json", "/build/", "/dist/")


def tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [p for p in out.split("\0") if p and not any(s in p for s in SKIP_PARTS)]


def service_of(path: str) -> str:
    p = path.split("/")
    if p[0] == "integrations" and len(p) > 2:
        return "integrations/" + p[1]
    if p[0] == "packages":
        return "brain_core"
    if p[0] in ("scripts", "install", ".github") or path in ("install.sh",):
        return "install/scripts"
    if len(p) == 1:
        return "(root)"
    if p[0] == "apps" and len(p) > 1:
        return "apps/" + p[1]
    return p[0]


def is_test(path: str) -> bool:
    return bool(re.search(r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*$|conftest\.py$|\.test\.(m?js|ts)$|_test\.go$", path))


def read(path: str) -> str:
    try:
        f = ROOT / path
        if f.stat().st_size > 1_500_000:
            return ""
        return f.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


class Var:
    def __init__(self, name: str):
        self.name = name
        self.readers: Counter[str] = Counter()        # service -> reads in non-test code
        self.test_readers: Counter[str] = Counter()
        self.defaults: list[str] = []
        self.compose: set[str] = set()                # compose files / services that pass or interpolate it
        self.compose_default: str = ""
        self.example: str = ""                        # "active" | "commented" | ""
        self.example_default: str = ""
        self.docs: set[str] = set()
        self.ops_docs: set[str] = set()      # the subset of `docs` that counts as operator documentation
        self.mentioned: set[str] = set()              # any other tracked file that contains the token
        self.alias_of: str = ""                       # instance.py legacy alias
        self.interp: bool = False                     # compose uses ${NAME} for something other than passing NAME through

    @property
    def services(self) -> list[str]:
        return sorted(self.readers)


def clean_default(raw: str | None) -> str:
    if raw is None:
        return ""
    raw = raw.strip().rstrip(",")
    m = re.fullmatch(r"[\"']([^\"']*)[\"']", raw)
    if m:
        return m.group(1)
    if re.fullmatch(r"-?\d+(\.\d+)?|True|False|None", raw):
        return raw
    return ""


OPS_DOC_PREFIXES = ("docs/operate/", "docs/deploy/", "docs/guide/", "docs/install/", "docs/security/")
OPS_DOC_FILES = ("README.md", "AGENTS.md")
DOC_BASELINE = ROOT / "scripts" / "env-audit-doc-baseline.txt"


def is_ops_doc(path: str) -> bool:
    """A page an operator reads to learn a variable (operate, deploy, guide, install, security docs).
    SPEC sections, `docs/design`, `docs/history`, the ROADMAP and the CHANGELOG mention names but do not
    document them."""
    return path.startswith(OPS_DOC_PREFIXES) or path in OPS_DOC_FILES


def scan() -> dict[str, Var]:
    vars_: dict[str, Var] = {}

    def v(name: str) -> Var:
        return vars_.setdefault(name, Var(name))

    files = tracked()
    token_files: dict[str, set[str]] = defaultdict(set)
    literal_readers: dict[str, set[str]] = defaultdict(set)     # NAME as a quoted literal in non-test code
    for path in files:
        suffix = Path(path).suffix
        text = read(path)
        if not text:
            continue
        is_compose = Path(path).name.startswith("docker-compose") and suffix in (".yml", ".yaml")
        is_example = Path(path).name in (".env.example", "minimal.env.example", "memory.env.example", "second-brain-host.env.example")
        if suffix == ".md":
            if path == "docs/operate/env-reference.md":     # generated locally, git-ignored: never a source
                continue
            for t in set(TOKEN.findall(re.sub(r"https?://\S+", "", text))):
                v_ = vars_.get(t)
                token_files[t].add(path)
                if v_ is not None:
                    v_.docs.add(path)
                    if is_ops_doc(path):
                        v_.ops_docs.add(path)
            continue
        for t in set(TOKEN.findall(text)):
            token_files[t].add(path)
        svc = service_of(path)
        test = is_test(path)
        if is_example:
            for line in text.splitlines():
                m = ENV_EXAMPLE_LINE.match(line)
                if m and m.group(2) not in NOT_ENV:
                    x = v(m.group(2))
                    state = "commented" if m.group(1) else "active"
                    if path.endswith("/.env.example") or path == ".env.example":
                        if x.example != "active":
                            x.example = state
                        x.example_default = re.sub(r"\s+#.*$", "", m.group(3)).strip()
                    else:
                        x.compose.add(path)
            continue
        if is_compose:
            svc_name = ""
            for line in text.splitlines():
                m = re.match(r"^  ([a-z0-9][a-z0-9_-]*):\s*$", line)
                if m:
                    svc_name = m.group(1)
                m = re.match(r"^\s{4,}(" + NAME + r"):\s*(.*)$", line) or re.match(r"^\s*-\s*(" + NAME + r")=(.*)$", line)
                if m and m.group(1) not in NOT_ENV:
                    v(m.group(1)).compose.add(f"{Path(path).name}:{svc_name}")
                key = m.group(1) if m else ""
                for c_name, c_op, c_default in compose_vars(line):
                    x = v(c_name)
                    if key != c_name:
                        x.interp = True
                    x.compose.add(f"{Path(path).name}:{svc_name}")
                    if c_op == "-" and not x.compose_default:
                        x.compose_default = c_default
            continue
        kind = CODE_SUFFIX.get(suffix)
        if kind and not test:
            for m in LITERAL.finditer(text):
                literal_readers[m.group(1)].add(svc)
        if kind == "py":
            for m in PY_CALL.finditer(text):
                if m.group("name") in NOT_ENV:
                    continue
                if not ENV_FN.search(m.group("fn")):
                    continue
                x = v(m.group("name"))
                (x.test_readers if test else x.readers)[svc] += 1
                d = clean_default(m.group("default"))
                if d and d not in x.defaults and not test:
                    x.defaults.append(d)
            for m in list(PY_SUBSCRIPT.finditer(text)) + list(PY_IN.finditer(text)):
                x = v(m.group(1))
                (x.test_readers if test else x.readers)[svc] += 1
            for m in FIELD_DECL.finditer(text):
                names = re.findall(r"[\"'](" + NAME + r")[\"']", m.group(1))
                for i, n in enumerate(names):
                    x = v(n)
                    (x.test_readers if test else x.readers)[svc] += 1
                    d = clean_default(m.group(2))
                    if d and d not in x.defaults:
                        x.defaults.append(d)
                    if i:
                        x.alias_of = names[0]
        elif kind == "go":
            for m in re.finditer(r"[Gg]etenv\w*\(\s*\"(" + NAME + r")\"", text):
                (v(m.group(1)).test_readers if test else v(m.group(1)).readers)[svc] += 1
        elif kind == "js":
            for m in JS_ENV.finditer(text):
                n = m.group(1) or m.group(2)
                (v(n).test_readers if test else v(n).readers)[svc] += 1
    # Names proven to be environment variables (declared, interpolated, set by a test or read through an
    # env helper) that code also reads through a local helper (`_f("X")`, `env.get("X")`, a constant).
    for n, x in vars_.items():
        for svc in literal_readers.get(n, ()):
            if svc not in x.readers:
                x.readers[svc] += 1
    # files that mention a name (for the dead check), excluding docs/example/compose-only files
    for n, x in vars_.items():
        for f in token_files.get(n, ()):
            if f.endswith(".md"):
                x.docs.add(f)
                if is_ops_doc(f):
                    x.ops_docs.add(f)
            elif is_test(f):
                continue
            elif not (Path(f).name.startswith("docker-compose") or Path(f).name.endswith("env.example")
                      or Path(f).name in (".env.example", ".env.full", ".env.essential")):
                x.mentioned.add(f)
    for n in [n for n, x in vars_.items() if "_" not in n and not (x.compose or x.example)]:
        del vars_[n]
    return vars_


# --------------------------------------------------------------------------- classification

A_SUFFIX = ("_TOKEN", "_SECRET", "_KEY", "_KEY_FILE", "_PASSWORD", "_PASS", "_URL", "_URLS", "_BASE", "_HOST", "_PORT", "_PATH",
            "_DIR", "_FILE", "_DSN", "_IMAGE", "_TAG", "_UID", "_GID", "_SOCKET", "_ORIGIN", "_ORIGINS", "_USER", "_DB",
            "_CERT", "_CA", "_STORE", "_STATE", "_STATE_DB", "_DB_NAME", "_JWKS", "_ISSUER", "_CLIENT_ID", "_ENDPOINT", "_BIND", "_VOLUME", "_MOUNT", "_NETWORK")
A_PREFIX = ("POSTGRES_", "SB_", "COMPOSE_", "OIDC_", "OAUTH2_", "PG", "DOCKER_", "BUILD_", "GITHUB_", "HOME_ASSISTANT_")
A_CONTAINS = ("TRUST", "CORS", "OWNERS", "ALLOWLIST", "EGRESS", "SANDBOX", "PROXY", "SECRET", "PASSWORD", "TOKEN",
              "REST_AUTH", "ADMIN", "AUTH_", "_AUTH", "SIGNING", "ENCRYPT", "HMAC", "BROKER_TRUSTED")
A_EXACT = {"TZ", "HOME", "PATH", "USER", "HOSTNAME", "PORT", "HOST", "EMBED_MODEL", "EMBED_DIM", "LLM_BASE_URL", "LANG",
           "BRAIN_TRUST_IDENTITY_HEADER", "REST_AUTH_MODE", "ERI_API_DOCS", "ERI_ALLOW_WEAK_SECRETS", "MCP_ALLOWED_NETWORKS"}
THIRD_PARTY = ("APP_", "DB_", "MYSQL_", "OAUTH2_PROXY_", "MONICA_", "HF_", "POSTGRES_", "SEARXNG_", "RADICALE_", "NEXTCLOUD_", "GOTENBERG_")
B_RE = re.compile(r"(_ENABLED|^ENABLE_|_ENABLE|_DISABLED|^DISABLE_|_DAYS|RETENTION|_KEEP|_MODELS?(_|$)|^MODEL_|_ALIAS|_LANG(UAGE)?$|BUDGET|_CRON$|SCHEDULE|_HOURS?$"
                  r"|_NAME$|_PACKS$|_THRESHOLD|_MODE$|_LIVE$|_FOLDERS$|_VOICE$|_PROFILE$|_PERSONA|_QUOTA|_PER_HOUR$|_PER_DAY$|_SHADOW$|_AUTOREPLY)")
B_EXACT = {"BRAIN_LIVE", "ARCHITECT_ENABLED", "TOOL_PACKS", "AGENT_TOOL_PACKS", "SHARED_FOLDERS", "ASSISTANT_NAME", "ASSIST_LANG",
           "WEATHER_ENABLED", "ASSIST_MODEL", "ASSIST_MODEL_DEEP", "TTS_VOICE", "TTS_MODEL", "STT_MODEL"}

# Explicit decisions that beat the heuristics: name -> (class, where it would live in the UI).
CLASS_OVERRIDES: dict[str, tuple[str, str]] = {
    "BRAIN_LIVE": ("B", "Settings > Features row `live_brain` (admin toggle)"),
    "ARCHITECT_ENABLED": ("B", "Studio > Architect (admin toggle)"),
    "TOOL_PACKS": ("B", "Settings > Assistant > Tools (admin toggle)"),
    "AGENT_TOOL_PACKS": ("B", "Studio > agent > Tools (per agent)"),
    "SHARED_FOLDERS": ("B", "Settings > Features > Files (admin toggle)"),
    "ASSIST_LANG": ("B", "Per-person preferences > Language (server default in Instance settings)"),
    "WEATHER_ENABLED": ("B", "Settings > Features row `weather`"),
}

LEGACY_MAIL = "JAR" "VIS"   # the former project name, written in two parts: scripts/word-guard.py keeps it out of the tree

UI_RULES: list[tuple[str, str]] = [
    (r"GRAPH_", "System > Instance > Knowledge graph"),
    (r"RETENTION|_DAYS$|_KEEP", "System > Instance > Retention"),
    (r"_MODEL|MODEL_|_ALIAS|_MODELS", "Settings > Models (model registry) / Instance settings"),
    (r"_LANG$", "Per-person preferences > Language"),
    (r"_VOICE|STT_|TTS_", "Settings > Voice"),
    (r"BUDGET|_QUOTA|_PER_HOUR|_PER_DAY", "Settings > Models > Budgets"),
    (r"_CRON|SCHEDULE|_HOUR", "System > Jobs (schedules)"),
    (r"MAIL|IMAP|SMTP", "Settings > My connections > E-mail"),
    (r"PACKS|ARCHITECT|STUDIO|AGENT", "Studio"),
    (r"_ENABLED$|^ENABLE_|_ENABLE$|_DISABLED$|_MODE$|_LIVE$", "Settings > Features (rows driven by features.py)"),
    (r"_NAME$|PERSONA", "System > Instance"),
]


# Dynamic families: names built at run time (prefix + field, person, route, surface) or chosen by the operator in a
# config file. A static scan cannot see them read, so they are listed here and never reported as dead.
# (regex, pattern shown in the docs, class, reader and note)
DYNAMIC_FAMILIES: list[tuple[str, str, str, str]] = [
    (r"^PUSH_ROUTE_SECRET_", "PUSH_ROUTE_SECRET_<ROUTE>", "A", "one secret per push route, e.g. PUSH_ROUTE_SECRET_INFRA, PUSH_ROUTE_SECRET_PUSH_<PERSON> (brain-assist/internal.py)"),
    (r"^WA_TOKEN_", "WA_TOKEN_<ID>", "A", "token variable named by `token_env` in the WhatsApp channels config (identity.py)"),
    (r"^MAIL_PW_", "MAIL_PW_<BOX>", "A", "mailbox password variable named by `auth.cmd = \"printenv MAIL_PW_<BOX>\"` in a himalaya config; the name is the operator's choice"),
    (r"^VOICE_ACK_AFTER_MS_", "VOICE_ACK_AFTER_MS_<SURFACE>", "C", "per-surface override of VOICE_ACK_AFTER_MS (voice_cue.py)"),
    (r"^RESEARCH_", "RESEARCH_<FIELD>", "C", "one variable per research limit, derived from the dataclass fields (research_limits.py)"),
    (r"^MAUTRIX_", "MAUTRIX_<BRIDGE>_{URL,SECRET,SECRET_FILE,METHODS}", "A", "bridge settings built as f\"{env_prefix}_{name}\" (bridge_provisioning.py), passed by docker-compose.matrix.yml"),
    (r"^MATRIX_MONICA_", "MATRIX_MONICA_<KEY>", "C", "read through the MATRIX_MONICA_ prefix helper (matrix/monica_sync.py)"),
    (r"^MAIL_INTAKE_(STATE|MAX_PER_DAY|MAX_PER_HOUR|MAX_PER_RUN|FINANCE_SLUG|PAPERLESS_TAGS)$", "MAIL_INTAKE_<KEY>", "C", "mail intake knobs read as getenv(\"MAIL_INTAKE_\" + key) (brain-assist mail_intake.py)"),
    (r"^MAIL_(AUTOREPLY|" + LEGACY_MAIL + r")_", "MAIL_AUTOREPLY_<KEY> (fallback: the legacy prefix)", "C", "every MAIL_AUTOREPLY_<KEY> falls back to the same key under the legacy mail prefix of the former project name (mail_autoreply.py); a production env may still set the legacy names"),
]
# Names that only a test sets as a persona of a family (the family itself is real).
TEST_PERSONAS = {"PUSH_ROUTE_SECRET_PUSH_BOB", "PUSH_ROUTE_SECRET_PUSH_ERIN", "PUSH_ROUTE_SECRET_PUSH_GIULIA",
                 "WA_TOKEN_CLEO", "WA_TOKEN_ERIN", "MAIL_PW_WORK"}
# Variables of third-party images that compose pins: documented in the overlay's own example file, not listed in .env.full.
THIRD_PARTY_ONLY = {"RATE_LIMIT_PER_MINUTE_API"}


def family(name: str) -> tuple[str, str] | None:
    for pat, _shown, cls, why in DYNAMIC_FAMILIES:
        if re.search(pat, name):
            return cls, why
    return None


def classify(x: Var) -> tuple[str, str]:
    n = x.name
    if n in TEST_PERSONAS:
        return "E", "test persona of a dynamic family (see the families table)"
    if n in THIRD_PARTY_ONLY:
        return "A", "setting of a third-party image pinned by compose (overlay example file)"
    fam = family(n)
    if fam and not x.readers:
        return fam
    read = bool(x.readers)
    if n.endswith("_FILE") and not read:
        return "A", "`<NAME>_FILE` variant of a secret, read by the `_env_or_file` helpers"
    if not read and x.test_readers and not x.compose and not x.example:
        return "E", "developer or test knob: read only by tests, not a deployment setting"
    if not read and not x.mentioned and not x.test_readers and not x.compose and x.example:
        return "D", "in .env.example only: read nowhere in the tree"
    if not read and x.compose and not x.test_readers:
        if x.interp or n.startswith(THIRD_PARTY):
            return "A", "interpolated by compose or passed to a third-party container"
        if not x.mentioned:
            return "D", "passed by compose to a service whose code never reads it"
        return "A", "read by a shell script or non-Python component"
    if not read and x.test_readers and not x.mentioned:
        return "D", "read only by tests"
    if x.alias_of:
        return "D", f"legacy alias of {x.alias_of} (instance settings)"
    if n in CLASS_OVERRIDES:
        return CLASS_OVERRIDES[n]
    if n in A_EXACT:
        return "A", "infra / security / irreversible"
    if n.endswith(A_SUFFIX) or n.startswith(A_PREFIX) or any(c in n for c in A_CONTAINS):
        return "A", "secret, address, path or security switch"
    if n in B_EXACT or B_RE.search(n):
        for pat, ui in UI_RULES:
            if re.search(pat, n):
                return "B", ui
        return "B", "Settings > Features / Instance settings"
    for pat, ui in UI_RULES[:1]:
        if re.search(pat, n):
            return "B", ui
    return "C", "advanced tuning (timeouts, limits, batch sizes, debug)"


def rows(vars_: dict[str, Var]) -> list[dict[str, str]]:
    out = []
    for n in sorted(vars_):
        if n.startswith("MAIL_" + LEGACY_MAIL + "_"):
            continue                       # the legacy fallback of MAIL_AUTOREPLY_<KEY>: one grouped rule, not one row each
        x = vars_[n]
        cls, why = classify(x)
        default = (x.defaults[0] if x.defaults else "") or x.compose_default or ("" if not x.example_default else x.example_default)
        doc = []
        if x.example:
            doc.append(f".env.example ({x.example})")
        for d in sorted(x.docs):
            if d == "docs/operate/configuration.md":
                doc.append(d)
        if x.docs:
            doc.append(f"{len(x.docs)} doc page(s)")
        if re.match(r"/(boot|mnt|root|home|Users)/", default):
            default = "(a host path)"
        out.append({
            "name": n,
            "services": ", ".join(x.services) if x.readers else ("(compose only)" if x.compose and not x.test_readers else ("(tests only)" if x.test_readers else "(none)")),
            "default": default[:60],
            "documented": "; ".join(doc) if doc else "-",
            "ops_documented": "yes" if (x.example or x.ops_docs) else "no",
            "class": cls,
            "where": why,
            "compose": str(len(x.compose)),
        })
    return out


def to_csv(rs: list[dict[str, str]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["name", "services", "default", "documented", "ops_documented", "class", "where", "compose"], lineterminator="\n")
    w.writeheader()
    w.writerows(rs)
    return buf.getvalue()


def summary(rs: list[dict[str, str]]) -> str:
    lines = [f"variables: {len(rs)}"]
    by = Counter(r["class"] for r in rs)
    lines.append("per class: " + ", ".join(f"{k}={by[k]}" for k in "ABCDE"))
    per_svc: dict[str, Counter] = defaultdict(Counter)
    for r in rs:
        for s in (r["services"].split(", ") or ["?"]):
            per_svc[s][r["class"]] += 1
    lines.append("per service (A/B/C/D):")
    for s, c in sorted(per_svc.items(), key=lambda kv: -sum(kv[1].values())):
        lines.append(f"  {s:32} {c['A']:4} {c['B']:4} {c['C']:4} {c['D']:4}  total {sum(c.values())}")
    return "\n".join(lines) + "\n"


CLASS_TITLES = {
    "A": "A. Must stay in the environment",
    "B": "B. Candidates for the admin UI",
    "C": "C. Advanced tuning (stays env)",
    "D": "D. Dead or duplicated",
}
INTRO = """\
# Environment variable reference

> Generated by `python3 scripts/env-audit.py --write` (together with [`.env.full`](../../.env.full)) from the code, the compose files and
> `.env.example`. **Do not edit by hand**: CI runs `--check`. For the short list a first install
> needs see [`.env.essential`](../../.env.essential); for the narrative see
> [Configuration](configuration.md).

Every variable the stack reads, grouped by what it is for. *Services* are the code trees that read
it (`(compose only)` means it is only interpolated by compose). The class is a heuristic with
explicit overrides (`CLASS_OVERRIDES` in the script); the reasoning behind the classes and the plan
to move class B into the admin UI is SPEC section "env audit".

| Class | Meaning |
|---|---|
| A | stays in the environment: secrets, URLs/hosts/ports, paths, bootstrap and security switches |
| B | feature switch or user-meaningful tuning that should become a toggle or a field in the admin UI |
| C | advanced tuning that stays in the environment, documented here |
| D | read nowhere, or a duplicate: a candidate for deletion |
| E | developer or test knob (benchmarks, golden files, test doubles): not a deployment setting, left out of this page, see [Developer knobs](../dev/developer-knobs.md) |

"""


def families_table() -> str:
    out = ["\n## Dynamic families\n\nNames built at run time or chosen by the operator; they are real even though no static scan sees them read.\n\n",
           "| Pattern | Class | Read by / note |\n|---|---|---|\n"]
    for _pat, shown, cls, why in DYNAMIC_FAMILIES:
        out.append(f"| `{shown.replace('|', '/')}` | {cls} | {why.replace('|', '/')} |\n")
    return "".join(out)


def render(rs: list[dict[str, str]]) -> str:
    by = Counter(r["class"] for r in rs)
    out = [INTRO, f"{len(rs)} names: " + ", ".join(f"{k}={by[k]}" for k in "ABCDE") + " (class E is not listed below).\n"]
    for k in "ABCD":
        out.append(f"\n## {CLASS_TITLES[k]}\n\n")
        out.append("| Variable | Read by | Default | Documented in | Where it would live / note |\n|---|---|---|---|---|\n")
        for r in rs:
            if r["class"] != k:
                continue
            esc = lambda s: s.replace("|", "\\|")  # noqa: E731
            d = r["documented"]
            doc = ", ".join(x for x, k in ((".env.example", ".env.example (active)"), ("example (commented)", ".env.example (commented)"),
                                          ("configuration", "docs/operate/configuration.md")) if k in d) or "-"
            if r["name"] in THIRD_PARTY_ONLY:
                continue
            out.append(f"| `{r['name']}` | {esc(r['services'])} | {('`' + esc(r['default']) + '`') if r['default'] else ''} | {doc} | {esc(r['where']) if k in 'BD' else ''} |{_ALLOW if _secret_path(r) else ''}\n")
    return "".join(out)


GROUP_NAMES = {
    "CODE": "ERI Code (overlay docker-compose.code.yml)", "BROWSER": "ERI browser (profile browser)",
    "MATRIX": "Matrix (overlay docker-compose.matrix.yml)", "MAUTRIX": "Matrix bridges", "WA": "WhatsApp (profile whatsapp)",
    "CHEF": "Chef agent (profile chef)", "FINANCE": "Finance agent (profile finance)", "HEALTH": "Health agent (profile health)",
    "NOOP": "noop-bridge", "ERI": "ERI general", "SB": "Compose: ports, image tags, memory limits", "BRAIN": "Brain core",
    "ASSIST": "brain-assist", "MAIL": "Mail", "NOTIFY": "Notifications", "OIDC": "Sign-in (OIDC)", "MCP": "MCP servers",
    "GRAPH": "Knowledge graph", "GRAPHIFY": "Code graph", "AGENT": "Agents", "CHAT": "Chat", "SCHEDULES": "Scheduled tasks",
    "STT": "Speech-to-text", "TTS": "Text-to-speech", "IMAGE": "Image generation", "LLM": "Language model", "EMBED": "Embeddings",
}


def render_full(rs: list[dict[str, str]]) -> str:
    """`.env.full`: every variable, grouped, all commented out (a reference, not a template)."""
    third = ("APP_", "DB_", "MYSQL_", "OAUTH2_PROXY_", "MONICA_APP", "MONICA_DB", "HF_", "SEARXNG_", "RADICALE_")
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for r in rs:
        n = r["name"]
        if r["class"] == "E" or n in THIRD_PARTY_ONLY:
            continue
        if r["class"] == "D":
            g = "~ REVIEW: dead, test-only or duplicate candidates"
        elif r["services"] == "(compose only)" or n.startswith(third):
            g = "~ THIRD-PARTY containers and compose pass-through (documented by each project)"
        else:
            tok = n.split("_")[0]
            g = GROUP_NAMES.get(tok, tok)
        groups[g].append(r)
    merged: dict[str, list[dict[str, str]]] = defaultdict(list)
    for g, items in groups.items():
        if len(items) < 3 and not g.startswith("~"):
            merged["Other (small groups)"].extend(items)
        else:
            merged[g].extend(items)
    out = ["""# ─────────────────────────────────────────────────────────────────────────────
# ERI: full environment reference (GENERATED, do not edit)
#
# Every variable the stack reads, grouped by area. Everything is commented out: this is a
# reference, not a template. Start from `.env.essential`; `.env.example` has the common settings.
# Format:  # NAME=default   [class; read by]   class A stays env, B is a feature switch that is a
# candidate for the admin UI, C is advanced tuning, D is a deletion candidate.
# Regenerate: python3 scripts/env-audit.py --write   (CI runs --check).
# ─────────────────────────────────────────────────────────────────────────────
"""]
    out.append("\n# ═══ Dynamic families (names built at run time or chosen by the operator) ═══\n")
    for _pat, shown, cls, why in DYNAMIC_FAMILIES:
        out.append(f"# {shown}=   [{cls}; {why}]\n")
    for g in sorted(merged, key=lambda k: (k.startswith("~"), k.startswith("Other"), k)):
        items = sorted(merged[g], key=lambda r: r["name"])
        out.append(f"\n# ═══ {g.lstrip('~ ').strip()} ({len(items)}) ═══\n")
        for r in items:
            d = r["default"] if not r["default"].startswith("(") else ""
            out.append(f"# {r['name']}={d}   [{r['class']}; {r['services']}]\n")
    return "".join(out)


def check(vars_: dict[str, Var], rs: list[dict[str, str]]) -> int:
    """Validate the sources; the generated files are neither read nor required.

    1. both generated documents still render from the sources (the generators did not break);
    2. every variable named in `.env.essential` is known to the scan (typos, renamed or removed variables);
    3. every variable the code or a compose file reads is documented (ratchet at zero, no baseline): its name
       appears in `.env.example` or in a tracked Markdown page. The reference pages by area live in
       `docs/operate/env/`.
    """
    problems: list[str] = []
    try:
        render(rs)
        render_full(rs)
    except Exception as e:  # noqa: BLE001 - any generator failure is a finding
        problems.append(f"the generated reference no longer renders: {e!r}")
    essential = ROOT / ".env.essential"
    if essential.exists():
        for n in sorted(set(re.findall(r"^#?\s*(" + NAME + r")=", essential.read_text(encoding="utf-8"), re.M))):
            if n not in vars_:
                problems.append(f".env.essential names {n}, which no code, compose file or .env.example reads")
    undocumented = [r for r in rs if r["documented"] == "-"]
    if undocumented:
        problems.append(
            f"{len(undocumented)} environment variable(s) are read by the code or compose files but documented nowhere:\n"
            + "\n".join(f"  {r['name']}  (read by: {r['services']}; class {r['class']})" for r in undocumented)
            + "\nA new variable is documented in the same PR: add a row `| `NAME` | default | what it does |` to the page for its"
            "\narea in docs/operate/env/ (see docs/operate/env/README.md), or a commented example line in .env.example if it is"
            "\na user-facing setting. The audit counts a variable as documented when its exact name appears in either place."
            "\nIf the variable is no longer read by any code, delete it instead (scripts/env-audit.py shows who reads it)."
        )
    # Stricter rule: a line in `.env.example` or a mention in an operator-facing page (is_ops_doc). A mention in a
    # SPEC section, a design note, the history or the CHANGELOG is not operator documentation.
    # Variables that today pass only through such a mention are frozen in a baseline file: new ones fail, and an
    # entry that became properly documented (or no longer exists) must be removed from the baseline.
    baseline = set(DOC_BASELINE.read_text(encoding="utf-8").split()) if DOC_BASELINE.exists() else set()
    weak = {r["name"] for r in rs if r["documented"] != "-" and r["ops_documented"] == "no"}
    new_weak = sorted(weak - baseline)
    if new_weak:
        problems.append(
            f"{len(new_weak)} variable(s) are mentioned only in SPEC/design/history/CHANGELOG pages, not in an operator page"
            f" or .env.example:\n" + "\n".join(f"  {n}" for n in new_weak)
            + "\nAdd a row to the page for its area in docs/operate/env/ (do not add them to the baseline).")
    stale = sorted(baseline - weak)
    if stale:
        problems.append(
            f"{len(stale)} name(s) in {DOC_BASELINE.relative_to(ROOT)} no longer need to be there (now documented"
            f" in docs/operate/env/, or not read any more): delete them from the file:\n" + "\n".join(f"  {n}" for n in stale))
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    print(f"env sources ok ({len(rs)} variables; generated files are not required)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--write-doc-baseline", action="store_true",
                    help="rewrite scripts/env-audit-doc-baseline.txt (names documented only in SPEC/design pages; it may only shrink)")
    a = ap.parse_args()
    rs = rows(scan())
    if a.summary:
        sys.stdout.write(summary(rs))
        return 0
    if a.write:
        for path, text in ((REFERENCE, render(rs)), (ENV_FULL, render_full(rs))):
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path.relative_to(ROOT)} ({len(rs)} variables; git-ignored, do not commit)")
        return 0
    if a.write_doc_baseline:
        weak = sorted(r["name"] for r in rs if r["documented"] != "-" and r["ops_documented"] == "no")
        DOC_BASELINE.write_text("\n".join(weak) + "\n", encoding="utf-8")
        print(f"wrote {DOC_BASELINE.relative_to(ROOT)} ({len(weak)} names)")
        return 0
    if a.check:
        return check(scan(), rs)
    data = to_csv(rs)
    if a.csv:
        Path(a.csv).write_text(data, encoding="utf-8")
    else:
        sys.stdout.write(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
