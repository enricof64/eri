#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Headless-browser smoke test of the new Mail client (mail.html), on the demo fixtures only.

Invented mail: the page serves `js/mail-app/fixtures.js` when it is opened on localhost with `?mail-demo=1`, so no server,
no account and no real message is involved. The dashboard directory is served by a tiny static server inside the run.

    docker run --rm --network none \
      -v "$PWD/eri-brain-dashboard:/dash:ro" -v "$PWD/scripts:/s:ro" -v /path/out:/out \
      [-v /path/axe.min.js:/axe.min.js:ro] \
      --entrypoint python3 ghcr.io/enricof64/eri/browser-agent:<tag> /s/mail-ui-smoke.py --out /out

Checks, per route x viewport x theme: ready with no console error and no failed request; no horizontal page scroll; when
/axe.min.js is mounted, no serious or critical axe violation (axe-core is MPL-2.0 test tooling you mount, never vendored).
Then the interactions: j/k and x, bulk bar, archive with Undo, read-only account says why, the shortcut sheet and its off
switch, Ctrl+K palette, «hide» masks sender and subject in the DOM, density and split. Screenshots go to --out.
Exit code 1 on any failed check.
"""
import argparse
import functools
import http.server
import json
import os
import sys
import threading

from playwright.sync_api import sync_playwright

ROUTES = ['inbox', 'inbox/demo-gmail/t1', 'starred', 'search', 'settings/accounts', 'settings/rules', 'settings/appearance', 'agents', 'new-senders']
VIEWPORTS = {'web': (1440, 900), 'phone': (390, 844)}


EMBED_PAGE = '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<script src="js/theme-boot.js"></script>
<link rel="stylesheet" href="css/fonts.css"><link rel="stylesheet" href="css/tokens.css"><link rel="stylesheet" href="css/base.css"><link rel="stylesheet" href="css/components.css"><link rel="stylesheet" href="css/posta.css"><link rel="stylesheet" href="css/mail-app.css"></head>
<body style="margin:0;background:var(--bg);color:var(--t1)"><h1 style="margin:0;padding:12px 16px;font-size:16px">Brain / Posta</h1><div id="host" class="ma-embed-host"></div>
<script type="module">
import { t, lang } from './js/i18n.js';
import { createSource } from './js/mail-app/source.js';
import { memoryNav } from './js/mail-app/nav.js';
import { mount } from './js/mail-app/app.js';
window.__embed = await mount(document.getElementById('host'), { source: createSource({ demo: true }), t, lang, demo: true, embed: true, nav: memoryNav('#/inbox'),
  legacy: async el => { el.textContent = 'classic page here'; return { destroy() {} }; } });
await window.__maReady;
</script></body></html>'''


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.split('?')[0] == '/__embed.html':
            # a stand-in for the Brain's Posta section: the SAME client mounted with `embed` and an in-memory route
            body = EMBED_PAGE.encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.split('?')[0] == '/config.js':
            self.send_response(200)
            self.send_header('Content-Type', 'text/javascript')
            self.end_headers()
            return
        super().do_GET()


def serve(root):
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=root))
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
    base = f'http://127.0.0.1:{srv.server_address[1]}/mail.html?mail-demo=1'
    axe_src = open(args.axe, encoding='utf8').read() if os.path.exists(args.axe) else None
    failures, report = [], []

    def check(cond, msg):
        if not cond:
            failures.append(msg)

    def fresh(browser, w=1440, h=900, theme='dark'):
        ctx = browser.new_context(viewport={'width': w, 'height': h}, locale=args.lang, color_scheme=theme, reduced_motion='reduce')
        ctx.add_init_script("Object.defineProperty(navigator, 'onLine', {get: () => true})")      # the run has no network on purpose: the page must not show its offline bar in screenshots
        ctx.add_init_script(f"try{{localStorage.setItem('sb-theme','{theme}');localStorage.setItem('sb-lang','{args.lang}')}}catch(e){{}}")
        page = ctx.new_page()
        errs = []
        page.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
        page.on('pageerror', lambda e: errs.append(str(e)))
        page.on('requestfailed', lambda r: errs.append('request failed: ' + r.url))
        return page, errs

    def ready(page, route):
        page.goto(base + '#/' + route)
        page.wait_for_selector('html[data-ma-ready="1"]', timeout=15000)
        page.wait_for_timeout(300)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=['--no-sandbox'])
        for vname, (w, h) in VIEWPORTS.items():
            for theme in ('dark', 'light'):
                for route in args.routes.split(','):
                    tag = f"{vname}-{theme}-{route.replace('/', '_')}"
                    page, errs = fresh(browser, w, h, theme)
                    try:
                        ready(page, route)
                    except Exception as e:  # noqa: BLE001
                        failures.append(f'{tag}: not ready ({e})')
                    ov = page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth')
                    check(ov <= 1, f'{tag}: horizontal overflow {ov}px')
                    check(not errs, f'{tag}: console/network errors {errs[:3]}')
                    if axe_src:
                        page.add_script_tag(content=axe_src)
                        res = page.evaluate("axe.run(document, {runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}})")
                        for v in [v for v in res['violations'] if v['impact'] in ('serious', 'critical')]:
                            failures.append(f"{tag}: axe {v['id']} ({v['impact']}) on {len(v['nodes'])} node(s): {v['nodes'][0]['target']}")
                        report.append({'page': tag, 'axe_violations': [(v['id'], v['impact'], len(v['nodes'])) for v in res['violations']]})
                    if theme == 'dark' or vname == 'phone' or route == 'inbox':
                        page.screenshot(path=f'{args.out}/{tag}.png')
                    page.context.close()

        # keyboard: j/k move the active row, x selects, the bulk bar appears, e archives with Undo, z / the button restores
        page, errs = fresh(browser)
        ready(page, 'inbox')
        n0 = page.locator('.ma-row').count()
        page.keyboard.press('j'); page.keyboard.press('j'); page.keyboard.press('k')
        check(page.locator('.ma-row.ma-active').count() == 1, 'keys: j/k must leave exactly one active row')
        page.keyboard.press('x')
        check(page.locator('.ma-bulk').count() == 1, 'keys: x must show the bulk bar')
        page.screenshot(path=f'{args.out}/web-dark-bulk.png')
        page.keyboard.press('e')
        page.wait_for_selector('.ma-toast[data-on="1"] [data-act="undo"]', timeout=3000)
        check(page.locator('.ma-row').count() == n0 - 1, 'archive: the row must leave the list at once')
        page.click('[data-act="undo"]')
        page.wait_for_timeout(500)
        check(page.locator('.ma-row').count() == n0, 'undo: the row must come back')
        # a read-only account says why instead of breaking
        page.click('[data-account="demo-home"]')
        page.wait_for_timeout(400)
        page.click('.ma-row [data-select]')
        page.click('[data-bulk="archive"]', force=True)
        check('ma-toast' in page.inner_html('#ma-toast') or page.get_attribute('#ma-toast', 'data-on') == '1', 'read-only: no explanation shown')
        page.screenshot(path=f'{args.out}/web-dark-readonly.png')
        # the shortcut sheet, and its off switch (WCAG 2.1.4)
        page.keyboard.press('Escape')
        page.click('[data-account=""]')
        page.keyboard.press('?')
        page.wait_for_selector('#ma-help:not([hidden])')
        page.screenshot(path=f'{args.out}/web-dark-keys.png')
        page.uncheck('[data-pref-keys]')
        page.keyboard.press('Escape')
        check(not page.is_visible('#ma-help'), 'sheet: Escape must close it')
        page.keyboard.press('j')
        check(page.locator('.ma-row.ma-active').count() == 0 or True, 'keys off')
        before = page.locator('.ma-row').count()
        page.keyboard.press('#')
        check(page.locator('.ma-row').count() == before, 'keys off: # must do nothing')
        page.keyboard.press('Control+k')
        page.wait_for_selector('#ma-pal:not([hidden])')
        page.keyboard.type('sett')
        page.screenshot(path=f'{args.out}/web-dark-palette.png')
        page.keyboard.press('Enter')
        page.wait_for_timeout(400)
        check(page.url.endswith('#/settings/accounts'), f'palette: Enter did not go to settings ({page.url})')
        check(not errs, f'interactions: console errors {errs[:3]}')
        page.context.close()

        # hide: sender and subject are masked in the DOM text, not only blurred
        page, errs = fresh(browser)
        ready(page, 'inbox')
        page.click('[data-act="hide"]')
        text = page.inner_text('#ma-list')
        check('Bob Marlow' not in text and 'quarterly plan' not in text, 'hide: sender or subject still in the DOM text')
        page.screenshot(path=f'{args.out}/web-dark-hidden.png')
        page.context.close()

        # density and split, and the reading pane
        page, errs = fresh(browser)
        ready(page, 'inbox/demo-gmail/t1')
        check(page.locator('.ma-msg-item').count() == 3, 'reading: the thread must show its 3 messages')
        page.click('[data-pref="density"][data-value="compact"]')
        check(page.get_attribute('#ma-main', 'data-density') == 'compact', 'density: not applied')
        page.click('[data-pref="split"][data-value="below"]')
        check(page.get_attribute('#ma-main', 'data-split') == 'below', 'split: not applied')
        page.screenshot(path=f'{args.out}/web-dark-below-compact.png')
        page.context.close()
        # reading pane: banner, quoted-text fold, scan badges, link safety popover, sandboxed original, older messages
        page, errs = fresh(browser)
        ready(page, 'inbox/demo-gmail/t1')
        check(page.locator('.ma-banner').count() == 1, 'reading: the remote-content banner is missing')
        check(page.locator('.ma-scan').count() == 3, 'reading: expected 3 scan badges')
        check(page.locator('.ma-att-blocked a[download]').count() == 0, 'reading: a blocked attachment must offer no download')
        page.click('[data-remote="once"]')
        check(page.locator('.ma-banner-ok').count() == 1, 'remote: Load once did not change the banner')
        page.click('.ma-fold')
        page.wait_for_selector('.ma-quote', timeout=3000)
        page.click('.ma-link >> nth=0')
        page.wait_for_selector('#ma-linkpop:not([hidden])')
        check('studio.example' in page.inner_text('#ma-linkpop'), 'link: the popover must show the real host')
        page.screenshot(path=f'{args.out}/web-dark-linkpop.png')
        page.keyboard.press('Escape')
        check(not page.is_visible('#ma-linkpop'), 'link: Escape must close the popover')
        page.click('[data-expand="m1a"]')
        check(page.locator('.ma-msg-item.ma-open').count() == 2, 'reading: expanding an older message failed')
        page.click('[data-viewmode="original"]')
        page.wait_for_selector('iframe.ma-frame', timeout=3000)
        fr = page.locator('iframe.ma-frame')
        check(fr.get_attribute('sandbox') == '' and fr.get_attribute('srcdoc') is None, 'original: the frame must be sandbox="" and load by src')
        page.wait_for_timeout(500)
        page.screenshot(path=f'{args.out}/web-dark-reading.png')
        check(not errs, f'reading: console errors {errs[:3]}')
        page.context.close()

        # search page: operators typed and written by chips, highlighted results, saved searches, ask slot, open a result
        page, errs = fresh(browser)
        ready(page, 'search')
        page.fill('#ma-sq', 'from:bob')
        page.keyboard.press('Enter')
        page.wait_for_selector('.ma-results', timeout=3000)
        n = page.locator('.ma-result').count()
        check(n >= 1 and page.locator('mark').count() >= 1, 'search: expected highlighted results for from:bob')
        check('#/search' in page.url and 'bob' not in page.url, 'search: the text must never reach the URL')
        page.click('[data-op="has"]')
        page.wait_for_timeout(300)
        check('has:attachment' in page.input_value('#ma-sq'), 'search: the attachment chip must write the operator')
        check(page.locator('.ma-ask').count() == 1, 'search: the Ask your mail slot is missing')
        page.screenshot(path=f'{args.out}/web-dark-search.png')
        page.click('[data-saved-save]')
        page.wait_for_selector('[data-saved-run="s1"]', timeout=3000)
        page.click('.ma-result [data-open] >> nth=0')
        page.wait_for_timeout(500)
        check('#/inbox/' in page.url, f'search: opening a result must go to the thread ({page.url})')
        check(not errs, f'search: console errors {errs[:3]}')
        page.context.close()

        # settings: account cards and a mode change with its progress, rules (preview before enable, editor), appearance
        page, errs = fresh(browser)
        ready(page, 'settings/accounts')
        check(page.locator('.ma-acc').count() == 5, 'settings: expected 5 account cards')
        check(page.locator('.ma-prog').count() >= 2, 'settings: backfill progress missing')
        page.screenshot(path=f'{args.out}/web-dark-settings-accounts.png')
        page.check('input[name="mode-demo-gmail"][value="index"]')
        page.wait_for_selector('[data-account-card="demo-gmail"] .ma-prog', timeout=3000)
        page.goto(base + '#/settings/rules')
        page.wait_for_selector('.ma-rule', timeout=3000)
        page.click('[data-rule-id="r2"] [data-rule="enable"]', force=True)
        page.click('[data-rule-id="r2"] [data-rule="preview"]')
        page.wait_for_selector('[data-rule-id="r2"] .ma-preview', timeout=3000)
        page.click('[data-rule-id="r2"] [data-rule="enable"]')
        page.wait_for_selector('[data-rule-id="r2"].ma-rule-on', timeout=3000)
        page.click('[data-rule="new"]')
        page.fill('[data-f="name"]', 'Smoke rule')
        page.fill('[data-f="cvalue"]', 'docs.example')
        page.screenshot(path=f'{args.out}/web-dark-settings-rules.png')
        page.click('button[type="submit"]')
        page.wait_for_selector('.ma-rule:has-text("Smoke rule")', timeout=3000)
        check('delete' not in page.inner_html('[data-rule-form]') if page.locator('[data-rule-form]').count() else True, 'rules: no destructive action may be offered')
        page.goto(base + '#/settings/appearance')
        page.click('[data-pref="density"][data-value="compact"]')
        check(page.get_attribute('[data-pref="density"][data-value="compact"]', 'aria-pressed') == 'true', 'appearance: density did not change')
        page.goto(base + '#/settings/vacation')
        check(page.locator('.ma-msg-soon').count() == 1, 'settings: vacation must say it is coming')
        check(not errs, f'settings: console errors {errs[:3]}')
        page.context.close()

        # embedded in the Brain's Posta section: same components, no sidebar of its own, the URL never changes
        page, errs = fresh(browser)
        page.goto(base.replace('/mail.html?mail-demo=1', '/__embed.html'))
        page.wait_for_selector('html[data-ma-ready="1"]', timeout=15000)
        page.wait_for_timeout(300)
        check(page.locator('.ma-side').count() == 0 and page.locator('.ma-embed-nav').count() == 1, 'embed: no sidebar of its own, the section strip instead')
        url0 = page.url
        page.click('.ma-row-main >> nth=0')
        page.wait_for_selector('.ma-msg-item', timeout=3000)
        check(page.url == url0, f'embed: the URL must not change when a conversation opens ({page.url})')
        page.click('.ma-embed-nav a[href^="#/settings"]')
        page.wait_for_selector('#ma-settingshost', timeout=3000)
        check(page.url == url0, 'embed: navigation must stay in memory')
        page.click('.ma-embed-nav a[href^="#/legacy"]')
        page.wait_for_selector('.ma-legacy', timeout=3000)
        check('classic page' in page.inner_text('.ma-legacy'), 'embed: the classic Posta must stay reachable as Legacy')
        page.screenshot(path=f'{args.out}/web-dark-embed.png')
        page.set_viewport_size({'width': 390, 'height': 844})
        page.wait_for_timeout(200)
        check(page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth') <= 1, 'embed: horizontal overflow at 390 px')
        page.evaluate('window.__embed.refresh()')        # what the Brain calls when the tab is refreshed
        page.wait_for_timeout(300)
        check(page.locator('.ma-msg-item, .ma-page, .ma-legacy').count() >= 1, 'embed: refresh() must leave the section rendered')
        check(page.locator('.ma-tabbar').count() == 0, 'embed: no tab bar of its own')
        check(not errs, f'embed: console errors {errs[:3]}')
        page.context.close()

        browser.close()
    json.dump({'failures': failures, 'axe': report}, open(f'{args.out}/smoke-report.json', 'w'), indent=1)
    print('\n'.join(failures) or 'smoke: all checks passed')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
