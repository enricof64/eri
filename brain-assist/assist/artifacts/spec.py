# SPDX-License-Identifier: AGPL-3.0-only
"""Artifact types, limits and validation (pure: no I/O, no FastAPI).

Validation happens when the model calls the tool, so a malformed chart spec
or a non-SVG "svg" goes back to the model as an error it can fix in the same
turn, instead of reaching the user as a blank panel.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

TYPES = ("html", "svg", "mermaid", "markdown", "code", "chart")
# A mail shown to the PERSON by `mail_show`: an html artifact whose text the model must never read back
# (an outside sender wrote it). The marker is the first bytes of the page; every path that could hand an
# artifact's content to the model (read, update, replay, listings) checks it.
MAIL_VIEW_MARK = '<meta name="eri-mail-view" content="1">'
MAIL_VIEW_TITLE = "Mail: "


def is_mail_view(content: Any) -> bool:
    return MAIL_VIEW_MARK in str(content or "")[:400]
# SPEC §81: BINARY artifacts, made by a server tool (`convert_file`) from real
# bytes, never written by the model: the version stores the bytes, and its
# `content` is a short text summary for the model and the code view.
# SPEC §435: docx/xlsx/pptx are made by `create_office_file` (built server-side).
FILE_TYPES = ("pdf", "docx", "xlsx", "pptx")
# Issue #354: an OpenUI card made by `mostra_ui` (content: JSON {openui, testo}),
# validated there; never a type of the `artifact` tool (its enum is unchanged).
UI_TYPES = ("ui",)
# SPEC §102: a route/isochrone map made by `percorso`/`isocrona` (content: JSON,
# see render.py); never a type of the `artifact` tool (its enum is unchanged).
MAP_TYPES = ("map",)
ALL_TYPES = TYPES + FILE_TYPES + UI_TYPES + MAP_TYPES
CHART_KINDS = ("line", "bar", "area", "pie", "scatter")

# File extension for downloads; `code` uses its language.
EXT = {"html": "html", "svg": "svg", "mermaid": "mmd", "markdown": "md", "chart": "json",
       "pdf": "pdf", "docx": "docx", "xlsx": "xlsx", "pptx": "pptx", "ui": "json",
       "map": "json"}
MIME = {"html": "text/html", "svg": "image/svg+xml", "mermaid": "text/plain",
        "markdown": "text/markdown", "code": "text/plain", "chart": "application/json",
        "pdf": "application/pdf", "ui": "application/json", "map": "application/json",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}


def is_binary(type_: str) -> bool:
    return type_ in FILE_TYPES
CODE_EXT = {
    "python": "py", "py": "py", "javascript": "js", "js": "js", "typescript": "ts", "ts": "ts",
    "kotlin": "kt", "java": "java", "go": "go", "rust": "rs", "c": "c", "cpp": "cpp",
    "c++": "cpp", "csharp": "cs", "cs": "cs", "ruby": "rb", "php": "php", "swift": "swift",
    "bash": "sh", "sh": "sh", "shell": "sh", "zsh": "sh", "sql": "sql", "json": "json",
    "yaml": "yaml", "yml": "yaml", "toml": "toml", "xml": "xml", "html": "html", "css": "css",
    "scss": "scss", "dockerfile": "Dockerfile", "makefile": "Makefile", "lua": "lua",
    "r": "r", "dart": "dart", "scala": "scala", "haskell": "hs", "ini": "ini", "csv": "csv",
    "text": "txt", "plaintext": "txt", "markdown": "md", "nginx": "conf", "vue": "vue",
    "jsx": "jsx", "tsx": "tsx", "powershell": "ps1", "perl": "pl", "elixir": "ex",
}
LANG_RE = re.compile(r"^[a-z0-9+#._-]{1,24}$")


class ArtifactInvalid(ValueError):
    """A message for the MODEL (it can fix the call)."""


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def limits() -> Dict[str, int]:
    return {"max_bytes": _int_env("ARTIFACT_MAX_BYTES", 300_000),
            # SPEC §81: a binary artifact (a converted PDF)
            "max_file_bytes": _int_env("ARTIFACT_MAX_FILE_BYTES", 20 * 1024 * 1024),
            "max_versions": _int_env("ARTIFACT_MAX_VERSIONS", 30),
            "max_per_conversation": _int_env("ARTIFACT_MAX_PER_CONVERSATION", 50),
            "title_chars": 120}


def version_per_turn() -> bool:
    """SPEC §116: further updates in the turn that made the latest version
    amend it instead of adding one (`ARTIFACT_VERSION_PER_TURN`, default on)."""
    return os.getenv("ARTIFACT_VERSION_PER_TURN", "1").strip().lower() not in (
        "0", "false", "no", "off")


def clean_title(raw: Any) -> str:
    t = re.sub(r"\s+", " ", str(raw or "")).strip()
    return t[:limits()["title_chars"]]


def clean_language(raw: Any) -> Optional[str]:
    lang = str(raw or "").strip().lower()
    return lang if lang and LANG_RE.match(lang) else None


def normalise_type(raw: Any) -> str:
    t = str(raw or "").strip().lower()
    aliases = {"md": "markdown", "document": "markdown", "diagram": "mermaid", "image": "svg",
               "graph": "chart", "page": "html", "web": "html"}
    t = aliases.get(t, t)
    if t not in TYPES:
        raise ArtifactInvalid(f"unknown type '{raw}': use one of {', '.join(TYPES)}")
    return t


def _strip_fence(content: str) -> str:
    """Models sometimes wrap the content in a ``` fence: unwrap it."""
    s = content.strip()
    m = re.match(r"^```[\w+#.-]*[ \t]*\n(.*)\n```$", s, re.S)
    return m.group(1) if m else content


def validate(type_: str, content: Any, language: Optional[str] = None) -> str:
    """Returns the (possibly normalised) content or raises ArtifactInvalid."""
    if not isinstance(content, str):
        if type_ == "chart" and isinstance(content, (dict, list)):
            content = json.dumps(content, ensure_ascii=False)
        else:
            raise ArtifactInvalid("content must be a string")
    if type_ != "code":
        content = _strip_fence(content)
    if not content.strip():
        raise ArtifactInvalid("content is empty")
    lim = limits()["max_bytes"]
    if len(content.encode()) > lim:
        raise ArtifactInvalid(f"content too large ({len(content.encode())} bytes, limit {lim}): "
                              "make it shorter")
    if type_ == "svg":
        _check_svg(content)
    elif type_ == "chart":
        content = json.dumps(check_chart(content), ensure_ascii=False, indent=1)
    elif type_ == "html" and "<" not in content:
        raise ArtifactInvalid("html content has no markup")
    return content


def _check_svg(content: str) -> None:
    s = content.lstrip()
    if s.startswith("<?xml"):
        s = s[s.find("?>") + 2:].lstrip()
    # No DTDs: entity expansion is the classic XML bomb, and an SVG never needs one.
    if re.search(r"<!DOCTYPE|<!ENTITY", content, re.I):
        raise ArtifactInvalid("svg must not contain a DOCTYPE or entities")
    if not re.match(r"<svg[\s>]", s, re.I):
        raise ArtifactInvalid("svg content must start with an <svg> element")
    if "</svg>" not in content.lower():
        raise ArtifactInvalid("svg content is incomplete (no closing </svg>)")


def _num(v: Any) -> Optional[float]:
    if v is None:
        return None
    if isinstance(v, bool):
        raise ArtifactInvalid("chart values must be numbers")
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "."))
    except ValueError:
        raise ArtifactInvalid(f"chart value '{v}' is not a number")


def check_chart(raw: str) -> Dict[str, Any]:
    """Minimal chart spec (rendered client-side by assist/artifacts/static/chart.js):

    {"kind": "line|bar|area|pie|scatter", "title"?, "x_label"?, "y_label"?, "unit"?,
     "labels": [...], "series": [{"name", "values": [...]}]}
    scatter: values are [x, y] pairs and `labels` is optional.
    """
    try:
        spec = json.loads(raw)
    except ValueError as e:
        raise ArtifactInvalid(f"chart content is not valid JSON ({e.msg} at {e.pos})")
    if not isinstance(spec, dict):
        raise ArtifactInvalid("chart content must be a JSON object")
    kind = str(spec.get("kind") or spec.get("type") or "line").strip().lower()
    if kind not in CHART_KINDS:
        raise ArtifactInvalid(f"chart kind must be one of {', '.join(CHART_KINDS)}")
    series = spec.get("series")
    if isinstance(series, dict):
        series = [series]
    if not isinstance(series, list) or not series:
        raise ArtifactInvalid('chart needs "series": [{"name": ..., "values": [...]}]')
    if len(series) > 12:
        raise ArtifactInvalid("chart has too many series (max 12)")
    labels = spec.get("labels")
    if labels is not None and not isinstance(labels, list):
        raise ArtifactInvalid('"labels" must be a list')
    labels = [str(x)[:40] for x in (labels or [])][:500]
    out_series: List[Dict[str, Any]] = []
    for i, s in enumerate(series):
        if not isinstance(s, dict):
            raise ArtifactInvalid("each series must be an object with name and values")
        vals = s.get("values", s.get("data"))
        if not isinstance(vals, list) or not vals:
            raise ArtifactInvalid(f"series {i + 1} has no values")
        if len(vals) > 2000:
            raise ArtifactInvalid("too many points (max 2000 per series)")
        if kind == "scatter":
            pts: List[Tuple[Optional[float], Optional[float]]] = []
            for p in vals:
                if not isinstance(p, (list, tuple)) or len(p) != 2:
                    raise ArtifactInvalid("scatter values must be [x, y] pairs")
                pts.append((_num(p[0]), _num(p[1])))
            clean: List[Any] = [list(p) for p in pts]
        else:
            clean = [_num(v) for v in vals]
            if labels and len(clean) != len(labels):
                raise ArtifactInvalid(f"series {i + 1} has {len(clean)} values but there are "
                                      f"{len(labels)} labels")
        item = {"name": str(s.get("name") or f"Series {i + 1}")[:60], "values": clean}
        color = str(s.get("color") or "")
        if re.match(r"^#[0-9a-fA-F]{6}$", color):
            item["color"] = color
        out_series.append(item)
    if kind not in ("scatter",) and not labels:
        labels = [str(i + 1) for i in range(len(out_series[0]["values"]))]
    if kind == "pie" and len(out_series) > 1:
        raise ArtifactInvalid("a pie chart has exactly one series")
    out: Dict[str, Any] = {"kind": kind, "labels": labels, "series": out_series}
    for k in ("title", "x_label", "y_label", "unit"):
        if spec.get(k):
            out[k] = str(spec[k])[:120]
    if spec.get("stacked") and kind in ("bar", "area"):
        out["stacked"] = True
    return out


def filename(title: str, type_: str, language: Optional[str] = None) -> str:
    base = re.sub(r"[^\w.-]+", "-", title.strip().lower(), flags=re.U).strip("-.")[:60] or "artifact"
    if type_ == "code":
        ext = CODE_EXT.get(language or "", "txt")
        if ext in ("Dockerfile", "Makefile"):
            return ext
    else:
        ext = EXT[type_]
    return f"{base}.{ext}"
