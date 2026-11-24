# eri

ERI Code in your terminal: QuERI, ERI's models, the approval policy of ERI
Code, the advisor, the activity line, your spend. The same rules as ERI Code in
the app, on your own machine (Mac, a server over ssh, Termux).

```bash
npm install -g https://<your-server>/app/eri/enricof64-eri-0.3.0.tgz   # Node ≥ 22.19 (also Termux)
npm install -g ./enricof64-eri-0.3.0.tgz                               # or from a downloaded file
eri login https://<your-server>                # «Accedi con Pocket ID»: open the URL, enter the code
eri                                            # interactive; eri -p "…" prints one answer
eri update                                     # the latest release of your ERI server
eri doctor                                     # server, token, models, advisor, spend, sync
eri about                                      # what eri is built on, and the licences
eri logout                                     # revokes the token on the server, then forgets it
```

`eri login` offers «Accedi con <provider>» first when the server has one (device
grant, SPEC §94.6); `--provider <id>` picks one, `--no-provider` goes straight to
pasting the «Collega l'app» QR text or code. `/login` inside a running session
offers the same ERI sign-in instead of the engine's own AI-model providers, even before
a first `eri login` (SPEC §140).

`eri --help` lists eri's own commands, then the options of the agent engine.
Contract: SPEC §93, §94.6, §480 (advisor and spend) and §481 (this file's
naming) of the ERI repository; design: ADR 0006.

**Where things live.** `~/.eri/agent` (sessions, settings, `eri.json`, the
token in a 0600 file, `advisor.json`); a project's own settings in `.eri/`.
Your own `~/.pi` or `PI_CODING_AGENT_DIR`, if you also use Pi, are never read
or touched.

## Built on Pi

eri is built on [Pi](https://github.com/earendil-works/pi) (MIT, © 2025 Mario
Zechner, Earendil Works), the coding agent it runs as a dependency, not a fork.
Its licence text ships in this package (`eri about --license`), and so does the
one of pi-advisor (MIT, RimuruW), the advisor tool. `THIRD_PARTY_NOTICES.md` of
the ERI repository lists everything else.

## 0.3.0

- **Advisor.** The executor can ask a stronger model of yours (an API key under ERI > Models) for a second
  opinion: `/advisor on`. Nothing is consulted before you say yes, once, with the cost and the fact that the
  context leaves your computer in the question; the offer made when the model keeps failing is that same
  question, never a second one.
- **Spend.** The status line shows your server's own figures (today, month against the cap); Pi's own `$`
  total is no longer drawn, so there is one number and it is the ledger's.
- **Without Pi's name.** `eri` is its own thing on screen and on disk (`~/.eri`); your `~/.pi` is never read.
  The credit and licences stay in `eri about`.
- **QuERI on mirrored sessions.** Sessions that sync to ERI Code are marked as terminal sessions.
- **Not yet.** The Brain (memories, documents, journal) is not in the CLI: use the app or ERI Code.

## Troubleshooting

- **macOS: `EHOSTUNREACH` to a server on your LAN.** macOS «Local Network»
  privacy is blocking `node`, even when the permission looks granted. In
  *System Settings → Privacy & Security → Local Network*, turn your terminal
  app off and on again, then quit the terminal with Cmd+Q and reopen it.
