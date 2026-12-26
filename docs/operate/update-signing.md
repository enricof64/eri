# Signing `eri update`

`eri update` installs code with `npm install -g`, so it checks WHO made the package, not only that the download is intact
(the sha256 sits next to the tarball on the same server and proves nothing about the author).

- `latest.json` carries an Ed25519 signature `sig` over `eri-update-v1\n<version>\n<tarball>\n<sha256>\n`.
- The public key is compiled into the CLI: `PINNED_UPDATE_KEYS` in `apps/eri-cli/cli/src/update.ts`.
- The signature is **mandatory**. A release that is unsigned, badly signed, re-targeted (another version, tarball or hash) or
  signed by a key that is not pinned is refused, also by `eri update --check`. Only `https` (or loopback) sources are used.
- `apps/eri-cli/scripts/pack.mjs` refuses to build without `ERI_UPDATE_SIGNING_KEY` (path of the PEM private key).
- `ERI_UPDATE_PUBKEY` (several keys separated by `;`) ADDS trusted keys on one machine, e.g. for a self-built fork. It never
  replaces the pinned ones.

## Where the private key is

The `release` environment secret `ERI_UPDATE_SIGNING_KEY` (PEM) in the GitHub repository, used by
`.github/workflows/eri-cli-pack.yml`. The maintainer keeps one offline copy. It is never committed and never printed in logs.

## Rotating the key

Installed CLIs only trust the keys they were built with, so rotate in two releases:

1. Generate a new pair:
   `openssl genpkey -algorithm ed25519 -out new.pem` then
   `openssl pkey -in new.pem -pubout -outform DER | python3 -c "import sys,base64;print(base64.b64encode(sys.stdin.buffer.read()[-32:]).decode())"`.
2. **Release A (transition):** add the new public key to `PINNED_UPDATE_KEYS` next to the old one, sign with the OLD key,
   publish. Everybody who updates now trusts both.
3. Wait until the installed base has moved to release A (or accept that the stragglers must reinstall by hand).
4. Replace the secret: `gh secret set ERI_UPDATE_SIGNING_KEY -R <owner>/eri --env release < new.pem`, then shred `new.pem`.
5. **Release B:** sign with the NEW key; remove the old public key from `PINNED_UPDATE_KEYS`.

If the private key leaks: skip the wait, ship a release signed with the new key that pins only the new key, tell people to
reinstall by hand from a trusted source, and delete the old secret. Anyone still on the old key can be served a malicious
update by whoever holds the leaked key until they update.
