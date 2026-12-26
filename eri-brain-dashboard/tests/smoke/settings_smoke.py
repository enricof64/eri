#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Settings smoke test (CI job `settings-smoke`, post-deploy live mode): opens EVERY Settings section, EVERY deep link and the chat page
in headless Chromium and fails on console errors, uncaught exceptions, a visible .settings-err box or the
texts «Errore nel caricamento» / «is not defined».

Why a rewrite of the prototype: `/?settings=<id>` only honours 6 ids (settings-link.js LINK_SECTIONS), so the
prototype «opened» chat, proattivo, gestisci... on whatever section was stored and printed OK. This version
drives the page for real: it seeds `sb-tab=sistema` + `sb-set-section=<id>`, waits for the spinner to go away
and asserts that the ACTIVE nav button is the one asked for.

Modes
  --mode fixture   (CI, hermetic)  serves the dashboard folder itself and answers /api/** from small fixtures.
                                   Two personas (--persona admin|member). No server, no credentials.
  --mode live      (post-deploy)   talks to a real install (--base) through its authenticated edge (--header for the
                                   identity: without a verified identity chat/proattivo/telefono report «no verified identity»). Read-only. `gestisci` and `utenti` are
                                   SKIPPED unless --allow-audit-reads: for an admin they read ANOTHER person's
                                   services and the server records every such read in that person's audit log.

Deep links: when js/settings-routes.json exists (settings redirect table) every old id is opened as
`/?settings=<id>` and the active section must be the one the table says (admin) or an existing one (member).

Run (needs Playwright; CI installs it from .github/requirements-smoke.lock, the browser-agent image has it too):
  python3 eri-brain-dashboard/tests/smoke/settings_smoke.py --mode fixture --dashboard eri-brain-dashboard --persona admin
"""
import argparse, functools, http.server, json, re, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright

BAD_TEXT = ("Errore nel caricamento", "Error loading", "is not defined", "Cannot read prop", "undefined is not", "[object Object]")
IGNORED_CONSOLE = ("favicon", "Failed to load resource", "ERR_BLOCKED", "manifest")
AUDIT_READS = {"gestisci", "utenti"}
FLAG_GATED = {"spazi"}  # SECTIONS entries with `spaces: true`: shown only when GET /v1/spaces says `enabled`
WORK_SPACE = "ws_" + "0" * 26  # a well-formed work space id (js/space-state.js WORK_ID)


def section_ids(dashboard: Path):
    """Single source of truth: the SECTIONS array of sistema.js (a new section is tested automatically)."""
    src = (dashboard / "js/tabs/sistema.js").read_text()
    block = src[src.index("const SECTIONS = ["):]
    block = block[: block.index("];")]
    return [(m.group(1), m.group(2) == "true") for m in re.finditer(r"\{\s*id:\s*'(\w+)',\s*admin:\s*(true|false)", block)]


def fixtures(persona):
    admin = persona == "admin"
    me = {"user_id": "owner" if admin else "member", "display_name": "Owner" if admin else "Member", "is_admin": admin}
    other = {"user_id": "member", "display_name": "Member", "kind": "human", "is_admin": False}
    return {
        "/v1/me": me,
        # spaces switched on, one personal and one work space the person owns: the flag-gated «spazi» section draws
        "/v1/spaces": {"enabled": True, "default_space": "personal:" + me["user_id"], "spaces": [
            {"id": "personal:" + me["user_id"], "kind": "personal", "name": "Personal"},
            {"id": WORK_SPACE, "kind": "work", "name": "Team", "role": "owner" if admin else "member"}]},
        f"/v1/spaces/{WORK_SPACE}/members": {"members": [{"user_id": me["user_id"], "role": "owner" if admin else "member"}]},
        f"/v1/spaces/{WORK_SPACE}/projects": {"projects": []},
        f"/v1/spaces/{WORK_SPACE}/candidates": {"people": []},
        "/v1/admin/settings/spaces": {"admin_read_all": False},
        "/v1/connectors": {"connectors": {}, "actor": me},
        "/v1/users/": {"results": [me, other]},
        "/v1/integrations": {"items": [], "web_base": ""},
        # an install that has every module (SPEC §950): the settings pages and the shell must be what they were without the route
        "/v1/capabilities": {"version": 1, "modules": {k: True for k in ("assist", "finance", "health", "crm", "map", "news", "wiki", "mail", "crews", "work", "tasks", "needs_you")},
                             "sources": {}, "addons": [], "assist": {"reachable": True}, "categories": ["personal", "work"], "categories_configured": False},
        # instance settings (SPEC 0841): the new metadata, so the Modules / Automations / Retention / Mail blocks draw
        "/v1/admin/instance": {"fields": {
            "assistant_name": {"kind": "str", "value": "ERI", "stored": None, "source": "default", "default": "ERI", "apply": "live", "page": "", "group": "", "guard": "", "pinned_by": {}, "locked": False},
            "mail_autoreply_mode": {"kind": "choice", "choices": ["off", "dry_run", "live"], "value": "dry_run", "stored": None, "source": "default", "default": "dry_run", "apply": "live", "page": "automations", "group": "modes", "guard": "up", "pinned_by": {}, "locked": False},
            "mail_assistant_accounts": {"kind": "names", "value": "", "stored": None, "source": "default", "default": "", "apply": "live", "page": "mail", "group": "assistant", "guard": "any", "pinned_by": {}, "locked": False},
            "trash_retention_days": {"kind": "int", "lo": 1, "hi": 3650, "value": 30, "stored": None, "source": "default", "default": 30, "apply": "live", "page": "retention", "group": "windows", "guard": "shorten", "pinned_by": {}, "locked": False},
            "modules": {"kind": "toggles", "value": {}, "stored": None, "source": "default", "default": {}, "apply": "live", "page": "modules", "group": "modules", "guard": "", "pinned_by": {}, "locked": False}},
            "module_pins": {}, "toggleable_modules": ["health", "crm", "map", "news", "wiki", "mail", "crews", "work", "tasks", "needs_you", "tarot", "ops"],
            "readonly": {"ERI_MODULES": "", "SPACES_ENABLED": ""}, "registry": {"owner": "owner", "admins": ["owner"], "household": ["Owner"]}, "stt_prompt_preview": ""},
        "/v1/admin/mail/host-accounts": {"accounts": ["assistant-box", "other-box"]},
        "/v1/health/services": {"services": [{"name": "eri-brain-api", "ok": True}]},
        "/v1/ingest/overview": {"sources": [], "totals": {}, "distill_totals": {}, "recent_failures": [], "memories_by_user": {}},
    }


def serve(dashboard: Path):
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args, **kwargs):
            pass
    handler = functools.partial(Quiet, directory=str(dashboard))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def install_routes(ctx, persona):
    fx = fixtures(persona)

    def handler(route):
        path = re.sub(r"^https?://[^/]+/api", "", route.request.url).split("?")[0]
        body = fx.get(path)
        if body is None:
            body = {}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    ctx.route("**/api/**", handler)
    ctx.route("**/assist/**", lambda r: r.fulfill(status=200, content_type="application/json", body="{}"))
    ctx.route("**/rag/**", lambda r: r.fulfill(status=200, content_type="application/json", body="{}"))


HEADERS = {}  # live mode: identity headers of the edge (e.g. a service token); set from --header


def check_page(browser, base, label, init, wait_sel, persona, mode, expect_active=None, url_suffix=""):
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, extra_http_headers=HEADERS or None)
    if mode == "fixture":
        install_routes(ctx, persona)
    ctx.add_init_script("try{localStorage.setItem('sb-set-v2','0')}catch(e){}" + init)  # the classic layout is opt-in now
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)[:160]))
    page.on("console", lambda m: errors.append("console: " + m.text[:160])
            if m.type == "error" and not any(s in m.text for s in IGNORED_CONSOLE) else None)
    problems = []
    try:
        page.goto(base + ("/chat.html" if label == "chat-page" else "/" + url_suffix), wait_until="domcontentloaded", timeout=45000)
        # selectors, not page.wait_for_function(): the real nginx CSP forbids string eval
        if wait_sel:
            page.wait_for_selector(wait_sel, timeout=20000)
        else:
            page.wait_for_load_state("load", timeout=20000)
        page.wait_for_timeout(400)
        body = page.inner_text("body")
        problems += [f"text «{t}»" for t in BAD_TEXT if t in body]
        n = page.locator(".empty.settings-err").count()
        if n:
            problems.append(f"{n} load-error box(es): " + page.locator(".empty.settings-err").first.inner_text()[:100])
        if expect_active:
            active = page.locator("#set-nav button.active").first.get_attribute("data-section") if page.locator("#set-nav button.active").count() else None
            if active != expect_active:
                problems.append(f"active section is {active!r}, expected {expect_active!r}")
    except Exception as e:  # noqa: BLE001
        problems.append("navigation: " + str(e)[:140])
    problems += errors[:3]
    ctx.close()
    return problems


def deep_link_cases(dashboard: Path):
    """[(old id, section the current strip must show for an administrator)] from the redirect table, if present."""
    f = dashboard / "js/settings-routes.json"
    if not f.exists():
        return []
    routes = json.loads(f.read_text()).get("routes", {})
    return sorted((k, v["legacy"]) for k, v in routes.items())


def v2_cases(dashboard: Path, persona: str):
    """[(old id, expected page, expected card or None)] for the new layout (settings-shell.js), from the redirect table."""
    f = dashboard / "js/settings-routes.json"
    if not f.exists():
        return []
    out = []
    for k, v in sorted(json.loads(f.read_text()).get("routes", {}).items()):
        tgt = v["admin" if persona == "admin" else "member"]
        out.append((k, tgt["page"], None if tgt.get("notice") else tgt.get("card")))
    return out


def check_v2(browser, base, old, page_id, card, persona, mode):
    """One deep link in the new layout: the page is open, the card expanded, nothing broken."""
    init = "try{localStorage.setItem('sb-tab','sistema');localStorage.setItem('sb-set-v2','1');localStorage.removeItem('sb-set-page')}catch(e){}"
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, extra_http_headers=HEADERS or None)
    if mode == "fixture":
        install_routes(ctx, persona)
    ctx.add_init_script(init)
    page = ctx.new_page()
    errors, problems = [], []
    page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)[:160]))
    page.on("console", lambda m: errors.append("console: " + m.text[:160])
            if m.type == "error" and not any(s in m.text for s in IGNORED_CONSOLE) else None)
    try:
        page.goto(base + "/?settings=" + old, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_selector("#s2-page .s2-card", timeout=20000)
        page.wait_for_selector("#s2-page .s2-body:not([hidden]):not(:has(.spinner))" if card else "#s2-page .s2-head", timeout=20000)
        page.wait_for_timeout(300)
        got = page.locator("#s2-nav .s2-item.on").first.get_attribute("data-page") if page.locator("#s2-nav .s2-item.on").count() else None
        if got != page_id:
            problems.append(f"page is {got!r}, expected {page_id!r}")
        if card and page.locator(f'.s2-card[data-card="{card}"] .s2-card-h[aria-expanded="true"]').count() != 1:
            problems.append(f"card {card!r} not expanded")
        body = page.inner_text("body")
        problems += [f"text «{t}»" for t in BAD_TEXT if t in body]
        n = page.locator(".empty.settings-err").count()
        if n:
            problems.append(f"{n} load-error box(es)")
    except Exception as e:  # noqa: BLE001
        problems.append("navigation: " + str(e)[:140])
    problems += errors[:3]
    ctx.close()
    return problems


def gated(sid, mode):
    """Skip a flag-gated section only in live mode: the fixture serves `enabled: true`, a real install may not."""
    return sid in FLAG_GATED and mode == "live"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["fixture", "live"], default="fixture")
    ap.add_argument("--dashboard", default="eri-brain-dashboard", help="path of the dashboard folder (section ids; static root in fixture mode)")
    ap.add_argument("--base", default="http://127.0.0.1:8769", help="live mode only")
    ap.add_argument("--persona", choices=["admin", "member"], default="admin")
    ap.add_argument("--header", action="append", default=[], help="live mode: 'Name: value' sent with every request (the edge identity)")
    ap.add_argument("--allow-audit-reads", action="store_true")
    ap.add_argument("--v2", action="store_true", help="also open every deep link in the new layout (default layout; sb-set-v2=1 is set explicitly)")
    a = ap.parse_args()
    HEADERS.update(dict(h.split(": ", 1) for h in a.header))
    dash = Path(a.dashboard)
    srv = None
    base = a.base
    if a.mode == "fixture":
        srv, base = serve(dash)
    sections = section_ids(dash)
    failed = 0
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-sandbox"])
        for sid, admin_only in sections:
            if a.mode == "live" and sid in AUDIT_READS and not a.allow_audit_reads:
                print(f"SKIP {sid:14} (reads another person's data; audit-logged)"); continue
            if admin_only and a.persona == "member":
                continue  # covered by the nav assertion below
            if gated(sid, a.mode):
                print(f"SKIP {sid:14} (only shown with spaces enabled on that install)"); continue
            init = f"try{{localStorage.setItem('sb-tab','sistema');localStorage.setItem('sb-set-section','{sid}')}}catch(e){{}}"
            wait = "#set-body:not(:has(.spinner))"
            probs = check_page(b, base, sid, init, wait, a.persona, a.mode, expect_active=sid)
            failed += bool(probs)
            print(("FAIL " if probs else "OK   ") + f"{sid:14} {probs if probs else ''}")
        for old, legacy in deep_link_cases(dash):
            if a.mode == "live" and legacy in AUDIT_READS and not a.allow_audit_reads:
                continue
            if gated(legacy, a.mode):
                continue
            admin_only = dict(sections).get(legacy, False)
            if a.persona == "member" and admin_only:
                continue  # the member falls back inside the page; covered by the strip assertion below
            probs = check_page(b, base, "link:" + old, "try{localStorage.setItem('sb-tab','sistema');localStorage.removeItem('sb-set-section')}catch(e){}",
                               "#set-body:not(:has(.spinner))", a.persona, a.mode, expect_active=legacy,
                               url_suffix=f"?settings={old}")
            failed += bool(probs)
            print(("FAIL " if probs else "OK   ") + f"link {old:14} {probs if probs else ''}")
        if a.v2:
            for old, page_id, card in v2_cases(dash, a.persona):
                if a.mode == "live" and old in AUDIT_READS and not a.allow_audit_reads:
                    continue
                if gated(old, a.mode):
                    continue
                probs = check_v2(b, base, old, page_id, card, a.persona, a.mode)
                failed += bool(probs)
                print(("FAIL " if probs else "OK   ") + f"v2 {old:14} -> {page_id}/{card or '-'} {probs if probs else ''}")
        if a.persona == "member":  # the member must never see an admin section in the strip
            ctx = b.new_context(); install_routes(ctx, "member") if a.mode == "fixture" else None
            ctx.add_init_script("try{localStorage.setItem('sb-tab','sistema');localStorage.setItem('sb-set-v2','0')}catch(e){}")
            pg = ctx.new_page(); pg.goto(base + "/"); pg.wait_for_selector("#set-nav button", timeout=20000)
            shown = set(pg.eval_on_selector_all("#set-nav button", "e=>e.map(x=>x.dataset.section)"))
            leaked = shown & {s for s, adm in sections if adm}
            print(("FAIL " if leaked else "OK   ") + f"member sees no admin section {sorted(leaked) or ''}")
            failed += bool(leaked); ctx.close()
        probs = check_page(b, base, "chat-page", "", None, a.persona, a.mode)
        failed += bool(probs)
        print(("FAIL " if probs else "OK   ") + f"{'chat.html':14} {probs if probs else ''}")
        b.close()
    if srv:
        srv.shutdown()
    print("TOTAL FAIL:", failed)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
