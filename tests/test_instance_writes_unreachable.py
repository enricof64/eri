# SPDX-License-Identifier: MPL-2.0
"""The instance settings (SPEC 0841) are written by ONE route, `PATCH /v1/admin/instance`, for an administrator.

Nothing the model can call reaches it: not a built-in tool, not the Settings chat, not an MCP server, not a tool
server. This is a static guarantee over the sources plus a behavioural one over the routes, so a new tool that
"just saves a setting for the user" fails here, not in review.
"""
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))

ASSIST = ROOT / "brain-assist" / "assist"
#: what the model (or a client acting for it) can reach
MODEL_REACHABLE = [ASSIST / "tools", ASSIST / "mcp_client", ASSIST / "setup_host.py",
                   ROOT / "eri-brain-mcp", ROOT / "eri-coding-mcp", ROOT / "eri-mcp",
                   *sorted((ROOT / "integrations").glob("*/server"))]
WRITE_STRINGS = ("/v1/admin/instance", "/v1/internal/instance", "instance_pins", "/v1/admin/mail/host-accounts")
#: attributes of the assistant's instance module that write or report to eri-brain-api
WRITE_ATTRS = {"seed", "report_pins", "start", "stop", "refresh", "_apply", "_loop", "reset"}


def _py(paths):
    for p in paths:
        if p.is_file():
            yield p
        elif p.is_dir():
            yield from (f for f in p.rglob("*.py") if "tests" not in f.parts and "node_modules" not in f.parts)


def test_nothing_model_reachable_names_a_settings_write_route():
    seen = 0
    for f in _py(MODEL_REACHABLE):
        seen += 1
        src = f.read_text(encoding="utf-8")
        for s in WRITE_STRINGS:
            assert s not in src, f"{f.relative_to(ROOT)} mentions {s}"
        assert not re.search(r"brain_settings[^\n]*['\"]instance", src), f"{f.relative_to(ROOT)} touches the instance row"
    assert seen > 20            # the walk really found the tool files


def test_model_reachable_code_can_only_read_through_the_instance_shim():
    """`assist.instance` may be imported by a tool to READ a value (`getenv`); the functions that write or report to
    eri-brain-api are never called from there."""
    for f in _py(MODEL_REACHABLE):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        names = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and any(a.name == "instance" for a in n.names):
                names |= {a.asname or a.name for a in n.names if a.name == "instance"}
            if isinstance(n, ast.Import):
                names |= {(a.asname or a.name).split(".")[0] for a in n.names if a.name.endswith("instance")}
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in names:
                assert n.attr not in WRITE_ATTRS, f"{f.relative_to(ROOT)} calls instance.{n.attr}"


def test_the_assistant_never_issues_a_write_to_an_admin_route():
    pat = re.compile(r"_req\(\s*[\"'](POST|PUT|PATCH|DELETE)[\"']\s*,[^)]*?/v1/admin/", re.S)
    for f in _py([ASSIST]):
        src = f.read_text(encoding="utf-8")
        assert not pat.search(src), f"{f.relative_to(ROOT)} writes to /v1/admin/"


def test_only_the_instance_module_talks_to_the_instance_routes():
    for f in _py([ASSIST]):
        if f.name == "instance.py" and f.parent == ASSIST:
            continue
        src = f.read_text(encoding="utf-8")
        for s in ("/v1/admin/instance", "/v1/internal/instance"):
            assert s not in src, f"{f.relative_to(ROOT)} mentions {s}"


def test_the_browser_allowlist_lists_no_internal_path():
    conf = (ROOT / "eri-brain-dashboard" / "nginx.conf").read_text(encoding="utf-8")
    assert "location /api/v1/internal/ { return 404; }" in conf


def test_the_settings_chat_has_no_tool_that_saves_a_setting():
    src = (ASSIST / "setup_host.py").read_text(encoding="utf-8")
    for bad in ("PATCH", "instance_settings", "/v1/admin/", "brain._req("):
        assert bad not in src, f"setup_host.py contains {bad}"


def test_the_spec_has_no_secret_names_and_guarded_fields_are_not_seeded():
    from brain_core import instance as spec
    guarded = {f.key: f for f in spec.FIELDS if f.guard}
    assert {"mail_autoreply_mode", "mail_intake_mode", "memory_end_mode", "checkins_mode", "system_jobs_mode",
            "mail_assistant_accounts"} <= set(guarded)
    env = {n: "live" for f in guarded.values() for n in f.env}
    assert not set(spec.seed_values(env)) & set(guarded)
