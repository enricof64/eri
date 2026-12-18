# Prebuilt images, and when you have to build

*Design: SPEC §830.4.*

`./install.sh` first tries to **pull** prebuilt images from
`ghcr.io/enricof64/eri/<service>` (a few minutes). Only when that fails does it **build** them on
your machine (15-25 minutes the first time). It tells you which, and why.

| What you see | Meaning |
|---|---|
| `pulling the prebuilt images from … (a few minutes, no build)` then `images pulled` | the normal path |
| `the pull failed: building locally instead, 15-25 minutes` + a `why:` paragraph | the registry did not hand the images over: no network to it, packages still private, or no image for your CPU under that tag |
| `--build` | you asked for a local build |

## Architectures

The release images are published for `linux/amd64`. A `multiarch` index (amd64 + arm64: Apple
Silicon, Raspberry Pi, ARM servers) is built by the workflow `Images arm64`
(`.github/workflows/images-arm64.yml`): on version tags, on Monday night and by hand. Its
amd64 half is the digest of the matching version tag on a `v*` run, otherwise of `dev`, its arm64 half is built natively. The installer uses
`SB_TAG=multiarch` on an arm64 machine when it exists; otherwise it uses the amd64 images
emulated, or builds natively with `--build`.

Runner: on a **public** repository the workflow runs on GitHub's native arm64 runner
(`ubuntu-24.04-arm`) with no variable to set; GitHub documents these runners as free for public
repositories (verify the current terms). On a private repository it falls back to `ubuntu-24.04`
with QEMU (slow, uses private-repository minutes). `ARM64_RUNNER` (a JSON list of labels)
overrides both. The workflow never touches `latest`, `sha-*` or `pr-*` tags, and does not run on
pull requests.

## For the owner: make the packages public

The `enricof64/eri` packages are public: an anonymous `docker pull` works (checked 2026-12-18 for `eri-brain-api`, `eri-core`, `eri-mcp`, `brain-assist`). This section is for a fork, or for a package that is new.

A repository being public does **not** make its container packages public. Until each package
is public, anonymous `docker pull` fails and every installer falls back to the long local build.
Visibility is a deliberate owner action (nothing in the workflows changes it):

1. GitHub → your profile or organisation → **Packages**.
2. Open a package (`eri/eri-brain-api`, `eri/eri-rag-api`, `eri/eri-mcp` (the former `eri-brain-mcp` and `eri-coding-mcp`), `eri/eri-core` (the four in one image: the core topology), `eri/brain-assist`,
   `eri/eri-brain-dashboard`, `eri/eri-brain-ingest`, and any optional service you publish).
3. **Package settings** (right-hand side) → **Danger Zone** → **Change visibility** →
   **Public** → type the package name to confirm. This cannot be undone for a package that
   has been public.
4. Repeat for every package, then check from a machine that is not logged in:
   `docker logout ghcr.io; docker manifest inspect ghcr.io/enricof64/eri/eri-brain-api:latest`.

Check every package once: changing the visibility of the repository does not change the
visibility of the packages it already published.
