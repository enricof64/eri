# eri

ERI Code in your terminal: [Pi](https://github.com/earendil-works/pi) (MIT, by
Earendil Works) with the ERI layer on top — QuERI, ERI's models, the approval
policy of ERI Code, the activity line. The same engine and the same rules as
ERI Code in the app.

```bash
npm install -g https://<your-server>/app/eri/enricof64-eri-0.2.0.tgz   # Node ≥ 22.19 (also Termux)
npm install -g ./enricof64-eri-0.2.0.tgz                               # or from a downloaded file
eri login https://<your-server>                # «Accedi con Pocket ID»: open the URL, enter the code
eri                                            # interactive; eri -p "…" prints one answer
eri update                                     # the latest release of your ERI server
eri logout                                     # revokes the token on the server, then forgets it
```

`eri login` offers «Accedi con <provider>» first when the server has one (device
grant, SPEC §94.6); `--provider <id>` picks one, `--no-provider` goes straight to
pasting the «Collega l'app» QR text or code. `/login` inside a running session
offers the same ERI sign-in instead of Pi's own AI-model providers, even before
a first `eri login` (SPEC §140).

`eri --help` lists eri's own options above Pi's help. Contract: SPEC §93 and
§94.6 of the ERI repository; design: ADR 0006.

## Troubleshooting

- **macOS: `EHOSTUNREACH` to a server on your LAN.** macOS «Local Network»
  privacy is blocking `node`, even when the permission looks granted. In
  *System Settings → Privacy & Security → Local Network*, turn your terminal
  app off and on again, then quit the terminal with Cmd+Q and reopen it.
