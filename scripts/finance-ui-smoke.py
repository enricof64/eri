#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Headless-browser smoke test of the new Finance page (finance.html), on the demo fixtures only.

Invented data: the page serves `js/finance/demo.js` when it is opened on localhost with `?finance-demo=1`, so no
server, no account and no real number is involved. The dashboard directory is served by a tiny static server inside
the run; nothing leaves the container.

    docker run --rm --network none \
      -v "$PWD/eri-brain-dashboard:/dash:ro" -v "$PWD/scripts:/s:ro" -v /path/out:/out \
      [-v /path/axe.min.js:/axe.min.js:ro] \
      --entrypoint python3 ghcr.io/enricof64/eri/browser-agent:<tag> /s/finance-ui-smoke.py --out /out

Checks, per route x viewport x theme: the page becomes ready with no console error and no failed request; no
horizontal page scroll; the hide-amounts switch leaves no currency amount in the text of the page; and, when
/axe.min.js is mounted, no serious or critical accessibility violation (axe-core is NOT vendored in the repo:
it is MPL-2.0 test tooling that the operator mounts). Screenshots are written to --out.
Exit code 1 on any failed check.
"""
import argparse
import functools
import http.server
import json
import os
import re
import sys
import threading

from playwright.sync_api import sync_playwright

ROUTES = ['overview', 'accounts', 'accounts/c1', 'accounts/i1', 'holdings', 'holdings/ETFG', 'flows', 'goals', 'analysis', 'legacy']
VIEWPORTS = {'web': (1440, 900), 'phone': (390, 844)}
MONEY = re.compile(r'(?:€\s?\d|\d[\d.,   ]*\s?€)')


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.split('?')[0] == '/config.js':
            self.send_response(200)
            self.send_header('Content-Type', 'text/javascript')
            self.end_headers()
            return
        super().do_GET()


def serve(root):
    handler = functools.partial(Quiet, directory=root)
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--dash', default='/dash')
    ap.add_argument('--out', default='/out')
    ap.add_argument('--axe', default='/axe.min.js')
    ap.add_argument('--routes', default=','.join(ROUTES))
    ap.add_argument('--lang', default='en')
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    srv = serve(args.dash)
    base = f'http://127.0.0.1:{srv.server_address[1]}/finance.html?finance-demo=1'
    axe_src = open(args.axe, encoding='utf8').read() if os.path.exists(args.axe) else None
    failures, report = [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=['--no-sandbox'])
        for vname, (w, h) in VIEWPORTS.items():
            for theme in ('dark', 'light'):
                ctx = browser.new_context(viewport={'width': w, 'height': h}, locale=args.lang, color_scheme=theme, reduced_motion='reduce')
                ctx.add_init_script(f"try{{localStorage.setItem('sb-theme','{theme}');localStorage.setItem('sb-lang','{args.lang}')}}catch(e){{}}")
                for route in args.routes.split(','):
                    tag = f"{vname}-{theme}-{route.replace('/', '_')}"
                    page = ctx.new_page()
                    errs = []
                    page.on('console', lambda m, errs=errs: errs.append(m.text) if m.type == 'error' else None)
                    page.on('pageerror', lambda e, errs=errs: errs.append(str(e)))
                    page.on('requestfailed', lambda r, errs=errs: errs.append('request failed: ' + r.url))
                    page.goto(base + '#/' + route)
                    try:
                        page.wait_for_selector('html[data-fa-ready="1"]', timeout=15000)
                        page.wait_for_timeout(400)
                    except Exception as e:  # noqa: BLE001
                        failures.append(f'{tag}: not ready ({e})')
                    ov = page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth')
                    if ov > 1:
                        failures.append(f'{tag}: horizontal overflow {ov}px')
                    if errs:
                        failures.append(f'{tag}: console/network errors {errs[:3]}')
                    if axe_src:
                        page.add_script_tag(content=axe_src)
                        res = page.evaluate("axe.run(document, {runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}})")
                        bad = [v for v in res['violations'] if v['impact'] in ('serious', 'critical')]
                        for v in bad:
                            failures.append(f"{tag}: axe {v['id']} ({v['impact']}) on {len(v['nodes'])} node(s): {v['nodes'][0]['target']}")
                        report.append({'page': tag, 'axe_violations': [(v['id'], v['impact'], len(v['nodes'])) for v in res['violations']]})
                    if theme == 'dark' or vname == 'phone':
                        page.screenshot(path=f'{args.out}/{tag}.png', full_page=True)
                    # hide amounts: no currency amount may stay in the text of the page
                    if route in ('overview', 'accounts', 'accounts/c1', 'accounts/i1', 'holdings', 'holdings/ETFG') and theme == 'dark' and vname == 'web':
                        page.click('[data-act="hide"]')
                        page.wait_for_timeout(200)
                        text = page.inner_text('#fa-main') + ' ' + ' '.join(page.eval_on_selector_all('#fa-main [aria-label], #fa-main [title]', 'els => els.flatMap(e => [e.getAttribute("aria-label")||"", e.getAttribute("title")||""])'))
                        html = page.inner_html('#fa-main')
                        if MONEY.search(text) or re.search(r'<text[^>]*>[^<]*€', html):
                            failures.append(f'{tag}: an amount is still in the DOM text while hidden: {MONEY.search(text).group(0) if MONEY.search(text) else "svg"}')
                        page.screenshot(path=f'{args.out}/{tag}-hidden.png', full_page=True)
                        page.click('[data-act="hide"]')
                    page.close()
                ctx.close()
        # keyboard: the hide toggle keeps focus after it repaints the toolbar, and a stray letter never reveals or hides anything
        page = browser.new_context(viewport={'width': 1440, 'height': 900}, locale=args.lang).new_page()
        page.goto(base + '#/overview')
        page.wait_for_selector('html[data-fa-ready="1"]')
        page.focus('[data-act="hide"]')
        page.keyboard.press('Enter')
        if page.evaluate('document.activeElement && document.activeElement.dataset.act') != 'hide':
            failures.append('toolbar: the hide toggle lost keyboard focus after repainting')
        if page.get_attribute('[data-act="hide"]', 'aria-pressed') != 'true':
            failures.append('toolbar: Enter on the hide toggle did not hide amounts')
        page.focus('body')
        page.keyboard.press('h')
        if page.get_attribute('[data-act="hide"]', 'aria-pressed') != 'true':
            failures.append('shortcuts: a stray "h" changed the hide-amounts state')
        # keyboard: Ctrl+K opens the palette, typing filters, Enter navigates, Escape closes
        ctx = browser.new_context(viewport={'width': 1440, 'height': 900}, locale=args.lang)
        page = ctx.new_page()
        page.goto(base + '#/overview')
        page.wait_for_selector('html[data-fa-ready="1"]')
        page.keyboard.press('Control+k')
        page.wait_for_selector('#fa-pal:not([hidden])')
        page.keyboard.type('class')
        page.keyboard.press('Enter')
        page.wait_for_timeout(500)
        if not page.url.endswith('#/legacy'):
            failures.append(f'palette: Enter did not go to the classic views ({page.url})')
        page.screenshot(path=f'{args.out}/web-palette-after.png')
        page.goto(base + '#/overview')
        page.wait_for_selector('html[data-fa-ready="1"]')
        page.keyboard.press('Control+k')
        page.screenshot(path=f'{args.out}/web-palette-open.png')
        page.keyboard.press('Escape')
        if page.is_visible('#fa-pal'):
            failures.append('palette: Escape did not close it')
        browser.close()
    json.dump({'failures': failures, 'axe': report}, open(f'{args.out}/smoke-report.json', 'w'), indent=1)
    print('\n'.join(failures) or 'smoke: all checks passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
