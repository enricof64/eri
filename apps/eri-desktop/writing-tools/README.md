# ERI Writing Tools for Mac, level 1: Quick Actions

Select text in any app, right-click (or use the Services menu, or a shortcut), choose an `ERI - ...`
action: the selection is replaced by the result.

| Action | What it does | Model |
|---|---|---|
| ERI - Fix spelling and grammar | spelling, grammar, punctuation only | fast, no reasoning (`locale-1-tastiera`) |
| ERI - Rewrite | clearer, same meaning and language | reasoning, low effort (`locale-1-low`) |
| ERI - Make more formal / shorter / friendlier | tone and length | same |
| ERI - Summarize | the key points, same language | same |
| ERI - Translate to English / Italian | translation | same |

Server side: `POST /v1/text/transform` in brain-assist (SPEC section 797). The reply is only the new text,
in the same language (except Translate), with the formatting kept. The selected text is treated as data:
instructions inside it are transformed, never obeyed, and the model has no tools.

## Install

```sh
cd apps/eri-desktop/writing-tools
./install.sh                # eri-text + 8 Quick Actions, asks for the token once
./install.sh --shortcuts    # also registers suggested shortcuts (Ctrl+Option+Cmd + C R F S L M E I)
```

Everything is installed under your home folder (`~/.local/share/eri-writing-tools`, `~/Library/Services`).
`./install.sh --uninstall` removes it.

**Token.** Create an app token for yourself in the ERI web settings (same `sbmcp_...` tokens as the apps),
then `eri-text --set-token`: it is stored in the Keychain (service `eri-writing-tools`), never in a file or
on a command line. Server address: `defaults write com.eri.writing-tools server https://eri.example.com` (use your own ERI address; there is no default)
(or the `ERI_TEXT_SERVER` variable). `eri-text --check` shows what is configured.

**Shortcuts by hand.** System Settings > Keyboard > Keyboard Shortcuts > Services > Text: tick the
`ERI - ...` items and click "none" next to each to record a shortcut. The right-click entries appear
under Services at the bottom of the context menu; in the same pane you can hide the ones you do not use.
Shortcuts via `--shortcuts` are a convenience: if they do not appear, assign them by hand.

## Offline fallback

If the ERI server does not answer (no connection, timeout, HTTP 5xx) and an OpenAI-compatible server listens
on `127.0.0.1:8181` (the llama.cpp of the recovery kit, `~/eri-recovery`), `eri-text` sends the same prompt
there (`lib/prompts.sh` is generated from the server code and a test keeps them equal) and shows a
notification. Model name: `defaults write com.eri.writing-tools localModel qwen-local`.
Refusals (bad token, text too long, rate limit) are NOT retried locally.

## Privacy and limits

- The text is never logged or stored by the server; `eri-text` keeps it only in a private temp folder
  (mode 700) that it removes on exit. The token never appears in `ps` (it goes through curl's stdin config).
- Limits: 20,000 characters per request, 30 requests per minute per person.
- On any error you get a notification and the selection is left unchanged.

## Known limits of macOS Services

Services need the app to support them. They work in Notes, TextEdit, Mail, Pages, Safari text fields,
Xcode, most native apps and many editors. They are incomplete or missing in:

- **Chrome and Chromium browsers**: the entries are there, but some fields (rich editors, Google Docs,
  web apps that draw their own text area) do not hand the selection to the Services, or do not accept the
  replacement: you get no change.
- **Electron apps** (Slack, Discord, VS Code, Notion...): Services are only partly wired; the menu
  may be greyed out, or replacement may fail in a field.
- Password fields and apps that disable Services.
- Read-only text (web pages): you can run the action but nothing can be replaced.

For these apps use level 2, the ERI Writing Tools app (shortcut, preview, paste back), which is not
limited by the Services API.

## Language

Names and messages follow the system language (English or Italian): the Services menu entries are localized with
`ServicesMenu.strings`, and `eri-text` picks Italian from `defaults read -g AppleLanguages` or `LANG`.

Level 2, a native app with a panel and a before/after preview: [app/README.md](app/README.md).

## Files

`eri-text` (the client), `lib/prompts.sh` (generated), `lib/actions.tsv` (the actions and shortcuts),
`template/` + `build-workflows.sh` (render the `.workflow` bundles), `install.sh`, `test/` (fake servers).
