# ERI CLI (`eri`)

Italiano: [eri-cli.it.md](eri-cli.it.md)

`eri` brings ERI Code to your terminal. It is [Pi](https://github.com/earendil-works/pi) (MIT) with
the ERI layer on top: QuERI, ERI's models, the approval policy of ERI Code, and the activity line.
QuERI is the duck in its header. The same engine and rules as ERI Code in the app. Pi stays an unmodified dependency and
is credited by `eri about` (`eri --help` itself speaks only of `eri`, by design: SPEC §481). Full README: [`eri-pi/cli/README.md`](../../../eri-pi/cli/README.md).

## What you need

- Node.js 22.19 or newer (`engines` in `eri-pi/cli/package.json`). It also runs on Termux.
- An ERI server, and a way to sign in: a provider button (see [OIDC](oidc.md)), a pairing code, or a token
  from the dashboard «Collega l'app».

## Install

The package is `@enricof64/eri`, version 0.3.2 (`eri-pi/cli/package.json`). The README installs it from a
tarball served by your ERI server, or from a file you have downloaded:

    npm install -g https://<your-server>/app/eri/enricof64-eri-0.3.2.tgz
    npm install -g ./enricof64-eri-0.3.2.tgz

The package is not published on the public npm registry yet: install the tarball.

## Setup and basic use

1. Sign in: `eri login https://<your-server>`. If the server has a provider, `eri` offers «Accedi con <provider>»
   first. `--provider <id>` picks one; `--no-provider` goes straight to pasting the «Collega l'app» QR text or code.
2. Start it: `eri` (interactive), or `eri -p "…"` to print one answer.
3. Keep it current: `eri update` installs the latest release of your ERI server.
4. Sign out: `eri logout` revokes the token on the server, then forgets it locally.

To get a pairing code, open the dashboard's «Collega l'app» page.

Signing in from inside a session with `/login` instead of `eri login` on the command line offers ERI's own
sign-in (Pocket ID or the server's provider, else pasting a token), not Pi's AI-model providers — and works
even before a first `eri login` (internal ticket #48).

## How to test

Run `eri --help` for the options. Then run `eri -p "ciao"`: you should get one answer from your server.

## Terminal sessions in ERI Chat/Code (read-only)

When the server sets `CODE_CLI_SYNC=1`, `eri` copies its sessions to your server after each turn, so you see them in the dashboard's
ERI Code list (a «Terminal» card, read-only). Known secrets are masked on your machine before sending (environment variables, `.env`
files, tokens, keys, git-ignored files): a heuristic, not a guarantee. Only sessions on ERI's models are copied, and not sessions that
existed before it was turned on.

- `eri sync status` · `eri sync pause|resume` · `eri sync disable|enable` (add `--here` for this folder only: it creates `.eri/no-sync`).
- `eri sync purge` deletes every session uploaded with this login from the server (after a re-login under another name the old ones stay: delete them from the dashboard).
- `eri doctor` checks versions, server, token and the mirror (exit 1 on a problem).

## Writing to a terminal session from the web (read-only, off by default)

When the server also sets `CODE_CLI_REMOTE=1`, you can type one message to an `eri` session that is open on your machine, from ERI Code in the browser
(signed in with your identity provider; not from the phone yet). It is **read-only**: the message starts a turn that can read the project and answer, and nothing
else (no command, no edit, no approval from remote), whatever mode the terminal is in. It is off until you run `eri remote enable` in that terminal and type «yes».

- `eri remote enable|disable|status`. The connection is outbound to your own server: no port is opened on your machine.
- In the session's page in ERI Code: the composer appears only while that session is open and connected; «Revoke this machine» switches it off at once.
- Not verified yet against a real terminal session; see SPEC §580.
- `ERI_NO_SYNC=1` turns it off. With `ERI_TOKEN` in the environment (CI) it is off, unless `eri sync enable --ci`.

## API models and budgets

The CLI can use the API (paid) models you have in ERI Brain, through your server: the provider key never leaves the server. Their cost is
counted in the same monthly budgets as ERI Chat and ERI Code (including your share of a key someone shared with you): when a budget is
used up the call is refused with a «budget used up» message. A call that ends without a usage figure (a cut stream, a timeout) is counted
as an estimate, on the high side.

## Limits

- On macOS, «Local Network» privacy can block `node` (`EHOSTUNREACH` to a LAN server). In System Settings →
  Privacy & Security → Local Network, switch your terminal app off and on, then quit it with Cmd+Q and reopen it.
- The sign-in options depend on what the server offers (`GET /v1/auth/providers`).
- The server-side settings are on the [OIDC](oidc.md) page. This page does not cover client-side variables.
