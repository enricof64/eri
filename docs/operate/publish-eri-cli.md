[Index](README.md)

# Publishing a release of the `eri` CLI

`eri update` reads `{server}/app/eri/latest.json` and installs the tarball it names after checking its sha256. The server serves the
folder `app-download/eri/` of brain-assist (on Unraid: `/mnt/cache/appdata/brain-assist/app-download/eri/`). Publishing is copying two
files; no restart.

## 1. Build

```bash
cd apps/eri-cli
npm ci && npm test
npm run pack            # apps/eri-cli/release/enricof64-eri-X.Y.Z.tgz and release/latest.json
```

`latest.json` has this shape (all four keys; `eri update` rejects a missing or malformed `version`, `tarball` or `sha256`):

```json
{ "version": "0.3.0", "tarball": "enricof64-eri-0.3.0.tgz", "sha256": "<64 hex>", "pi": "1.3.0" }
```

The tarball bundles **every** dependency (Pi and its whole tree, about 27 MB), installed during `npm run pack` by
`npm ci` from `apps/eri-cli/package-lock.json` (each package is checked against the lock's integrity hash; a mismatch stops
the build). Nothing is resolved or downloaded when someone installs, and `sha256`/`sig` in `latest.json` cover all the
third-party code. Reason: npm ignores an `npm-shrinkwrap.json` inside a tarball installed from a file or URL, which is how
`eri update` installs, so a shrinkwrap alone pins nothing. The shrinkwrap is still shipped, as the record of what is inside.
To change a dependency: edit the pin, `npm install` in `apps/eri-cli` (updates the lock, review the diff), then pack again.
`pack.mjs` refuses a platform-specific package (os/cpu) or an unexpected install script in the tree.

## 2. Check in a clean prefix

```bash
npm install -g --prefix /tmp/eri-try --offline --cache "$(mktemp -d)" release/enricof64-eri-X.Y.Z.tgz   # offline: nothing may be fetched
/tmp/eri-try/bin/eri --version && /tmp/eri-try/bin/eri about --license | head
```

## 3. Publish

```bash
D=/mnt/cache/appdata/brain-assist/app-download/eri
cp release/enricof64-eri-X.Y.Z.tgz "$D/"                     # the tarball first
cp "$D/latest.json" "$D/latest.json.bak-<previous version>"  # keep the old pointer
cp release/latest.json "$D/latest.json"                      # then the pointer
sha256sum "$D/enricof64-eri-X.Y.Z.tgz"                       # must equal "sha256" in latest.json
curl -s https://<your-server>/app/eri/latest.json
```

Order matters: a client that reads `latest.json` before the tarball exists would fail its download. Older tarballs stay in the folder.

## 4. Check from a client

`eri update --check` on a machine with the previous version prints `eri X.Y.Z is available (you have …)`.

## Rollback

`cp "$D/latest.json.bak-<previous version>" "$D/latest.json"`. A client already on the new version is not downgraded by `eri update`
(it only moves forward): reinstall it by hand from the old tarball.
