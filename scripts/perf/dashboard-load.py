#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Measure how long the dashboard takes to load, request by request.

Read-only: it opens the page and records timings, it never clicks or writes.

    docker run --rm --network host -v "$PWD/scripts/perf:/p:ro" \
        --entrypoint python3 ghcr.io/enricof64/eri/browser-agent:<tag> \
        /p/dashboard-load.py http://127.0.0.1:8769/ [--runs 2] [--tab oggi]

Prints, per run: time to the first KPI/agenda card filled in, time until the
network is idle, and the slowest requests. Pass --json for a machine-readable line.
"""
import argparse
import json
import sys
import time

from playwright.sync_api import sync_playwright

# A card counts as filled once it holds something other than a spinner.
# Per-card probe: the KPI row and each Oggi card body (data-body=...).
CARDS_JS = """() => {
  const out = {};
  const k = document.querySelector('#oggi-kpi');
  if (k) out.kpi = !k.querySelector('.spinner, .skeleton') && k.children.length > 0;
  for (const b of document.querySelectorAll('.oggi-card-b[data-body]'))
    out[b.dataset.body] = !b.querySelector('.spinner, .skeleton');
  return out;
}"""


def run_once(pw, url, tab):
    browser = pw.chromium.launch(args=["--no-sandbox"])
    ctx = browser.new_context()
    page = ctx.new_page()
    if tab:
        page.add_init_script(f"try{{localStorage.setItem('sb-tab','{tab}')}}catch(e){{}}")
    t0 = time.monotonic()
    starts, rows = {}, []
    page.on("request", lambda r: starts.__setitem__(r, time.monotonic() - t0))

    done_set = set()

    def done(r):
        done_set.add(r)
        s = starts.get(r)
        if s is not None:
            rows.append((r.url.split("?")[0].split("//", 1)[-1][-60:], s, time.monotonic() - t0))
    page.on("requestfinished", done)
    page.on("requestfailed", done)
    page.goto(url, wait_until="commit")
    # Own idle detector: the page keeps a long-lived stream open, so
    # Playwright's "networkidle" never fires. Idle = nothing in flight for 1.5 s
    # (streams and service calls that outlive the load are ignored after 40 s).
    quiet_since = None
    cards = {}
    while time.monotonic() - t0 < 40:
        try:
            for name, ok in page.evaluate(CARDS_JS).items():
                if ok and name not in cards:
                    cards[name] = round(time.monotonic() - t0, 2)
        except Exception:
            pass
        pending = [r for r in starts if r not in done_set]
        if pending:
            quiet_since = None
        elif quiet_since is None:
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since > 1.5:
            break
        page.wait_for_timeout(100)
    capped = quiet_since is None
    still = [u.url.split("?")[0][-50:] for u in starts if u not in done_set] if capped else []
    idle = (quiet_since or time.monotonic()) - t0
    first = min(cards.values()) if cards else None
    browser.close()
    rows.sort(key=lambda r: r[2] - r[1], reverse=True)
    return {"first_card_s": first and round(first, 2), "idle_s": round(idle, 2),
            "requests": len(rows), "cards_filled_s": cards,
            "idle_capped": capped, "still_pending": still,
            "slowest": [{"url": u, "start_s": round(s, 2), "dur_s": round(e - s, 2)}
                        for u, s, e in rows[:6]]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--tab", default="oggi")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    with sync_playwright() as pw:
        for i in range(a.runs):
            r = run_once(pw, a.url, a.tab)
            if a.json:
                print(json.dumps(r))
            else:
                print(f"run {i + 1}: first card {r['first_card_s']} s, idle {r['idle_s']} s, "
                      f"{r['requests']} requests{' (idle capped at 40 s; open: ' + ', '.join(r['still_pending']) + ')' if r['idle_capped'] else ''}")
                print("   cards filled at (s):", r["cards_filled_s"])
                for s in r["slowest"]:
                    print(f"   {s['dur_s']:6.2f} s  (start {s['start_s']:5.2f})  {s['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
