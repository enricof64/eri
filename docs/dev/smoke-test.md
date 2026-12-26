# Smoke test: Files, the share gateway and the search gateway together

Per-crate tests start one service in-process. They cannot show that the services, as **containers on one network with the
real sandbox flags**, still work together after two independent changes land. `scripts/smoke-files-share-search.sh` does:
see [ci.md](ci.md) for why this class of failure exists.

```
scripts/smoke-files-share-search.sh            # build the three binaries from this checkout, run everything, clean up
scripts/smoke-files-share-search.sh --no-build # reuse the image built by an earlier run with --keep
scripts/smoke-files-share-search.sh --keep     # leave the stack up to inspect it (the last line prints the removal command)
```

Needs Docker with Compose v2.26 or newer (a volume `subpath` is used). The first build compiles the Rust workspace members
(heavy, minutes): on a busy shared host set `ERI_BUILD_LOCK=<lock file>` and the script builds under `flock`, waiting at most 28 minutes.

## What it does

A compose project `tmp-eri-smoke-<random>` with an **internal** network of the same name (no way out, nothing published on the
host, no host path mounted except the read-only `scripts/smoke`), containers named `tmp-eri-smoke-<random>-<service>`, and
named volumes. Everything is removed on exit, also on failure or Ctrl-C. The data is invented.

| Container | Role |
|---|---|
| `files` | the real ERI Files server, `ERI_FILES_PUBLIC_LINKS=1`, with the group and volume layout of `docs/operate/share-gateway.md` (events read-only, gateway group) |
| `share` | the real gateway, non-root, read-only root, `cap_drop ALL`, a read-only `/bundles` (so its own start-up self-check runs for real) |
| `search` | the real search gateway with one provider |
| `fakes` | `scripts/smoke/fakes.py`: a fake attachment gate (refuses a body containing a marker) and a fake SearXNG-shaped metasearch plus a page |
| `driver` | `scripts/smoke/driver.py`: the checks, from inside the network |

Steps: upload; create a share link (the fake gate says clean); a file the gate refuses gets no link; the gateway's password form,
a wrong password, the right one, the file list, the **same bytes** on download, the ZIP; a public **report** puts the link on
hold (403 on every route); the owner sees `held`, the access report, **releases** it and the file downloads again; revoke closes
it at once; search without a token is refused, with a token it answers through the fake provider (SearXNG-shaped and typed API);
**fetch** of the fake page is attempted: the page is on a private address on purpose, so the gateway's SSRF guard must refuse it
and nothing of the page may come back. When the checkout has no `/v1/fetch` yet the step prints `SKIP`; when it has
(`rust/bins/eri-search/src/fetch.rs` exists) the script enables `[fetch]` and the step is mandatory.

Exit code 0 only if every step passed.

## Not covered, on purpose

Real providers, real antivirus, TLS, the public edge, mobile clients, and anything that needs a database. It is not a required
check: it is a command to run before and after a risky merge. Since 2026-12-26 `.github/workflows/smoke-files.yml` also runs it after a push to `main` that touches `rust/`, `third-party/` or the smoke stack, weekly (Monday 04:20 UTC) and by hand; never on a pull request, never required.

## When it fails

The last 25 log lines of `share`, `files` and `search` are printed. Run with `--keep`, then
`docker logs tmp-eri-smoke-<random>-share` (the project name is on the last line). A 507 `no_space` from Files means the disk
holding Docker's volumes has less than 10% free (a fixed reserve, see the share-gateway page).
