# Settings smoke test

`eri-brain-dashboard/tests/smoke/settings_smoke.py` opens every Settings section (ids read from `SECTIONS` in
`js/tabs/sistema.js`, so a new section is covered by itself), every deep link of `js/settings-routes.json`, and
`chat.html` in headless Chromium. It fails on console errors, uncaught exceptions, a `.empty.settings-err` box, the
texts «Errore nel caricamento» / «is not defined» / «Cannot read prop», or when the active section is not the
requested one.

- **CI** (`settings-smoke` job of `tests.yml`): `--mode fixture`, hermetic, administrator and member. The member run also asserts that no admin section is in the strip. Playwright comes from `.github/requirements-ci.lock`.
- Sections, deep links of the classic strip and the member-strip assertion run with `sb-set-v2=0` (the classic layout, still reachable via «Torna alle impostazioni classiche» in the new one); the new layout is the default since 2026-11-18.
- `--v2` also opens every deep link of the redirect table in the new layout (`sb-set-v2=1`): the page must be the one the table says for that role, the card expanded and nothing broken. CI passes it.
- **After a deploy** (read-only, through the authenticated edge so brain-assist sees a verified identity):

  ```
  python3 eri-brain-dashboard/tests/smoke/settings_smoke.py --mode live --base https://<dashboard host> \
      --header 'Cookie: <session>' --persona admin
  ```

  `gestisci` and `utenti` are skipped unless `--allow-audit-reads`: for an administrator they read another
  person's services and the server records every read in that person's audit log. A red run is reported to the
  administrator channel; there is no automatic rollback.
- Known gaps: `spazi` needs the spaces flag and a fixture; fixtures answer `{}` for unknown routes, so a section
  that needs rich data is covered only as far as the fixtures go (extend them when a section grows).
