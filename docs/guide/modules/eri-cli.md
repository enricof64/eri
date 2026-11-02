# ERI CLI (`eri`)

Italiano: [eri-cli.it.md](eri-cli.it.md)

`eri` brings ERI Code to your terminal. It is [Pi](https://github.com/earendil-works/pi) (MIT) with
the ERI layer on top: QuERI, ERI's models, the approval policy of ERI Code, and the activity line.
The same engine and rules as ERI Code in the app. Full README: [`eri-pi/cli/README.md`](../../../eri-pi/cli/README.md).

## What you need

- Node.js 22.19 or newer (`engines` in `eri-pi/cli/package.json`). It also runs on Termux.
- An ERI server, and a way to sign in: a provider button (see [OIDC](oidc.md)), a pairing code, or a token
  from the dashboard «Collega l'app».

## Install

The package is `@enricof64/eri`, version 0.2.0 (`eri-pi/cli/package.json`). The README installs it from a
tarball served by your ERI server, or from a file you have downloaded:

    npm install -g https://<your-server>/app/eri/enricof64-eri-0.2.0.tgz
    npm install -g ./enricof64-eri-0.2.0.tgz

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

## Limits

- On macOS, «Local Network» privacy can block `node` (`EHOSTUNREACH` to a LAN server). In System Settings →
  Privacy & Security → Local Network, switch your terminal app off and on, then quit it with Cmd+Q and reopen it.
- The sign-in options depend on what the server offers (`GET /v1/auth/providers`).
- The server-side settings are on the [OIDC](oidc.md) page. This page does not cover client-side variables.
