# Spike harness (not the product)

A host app plus a File Provider extension over the in-memory `FakeBackend`, assembled by hand, to see what the system does on a Mac
(`docs/dev/eri-files-finder.md`, section 7). Invented content only; the state is lost when the extension process ends.

    apps/eri-finder/Spike/build.sh <out-dir> -          # ad-hoc signed, no profile, no App Group
    open -W --stdout /tmp/out.txt -a "<out-dir>/ERI Files TEST.app" --args add     # also: list, url [id], signal, remove
    apps/eri-finder/Spike/run-matrix.sh <out-dir>       # after turning "ERI Files TEST" on in System Settings > File Providers

The host commands must run in the login session (`open`), not as a plain child of a remote shell. `run-matrix.sh` removes the domain when it
ends; remove the built app and the output directory yourself.

**Real backend (section 11 of the document).** `BACKEND=http` (the default) builds the real extension over the server API instead of the in-memory
one; `APPID` sets a fresh bundle id (a removed domain's id can stay refused); `TEST_CONFIG_REL` names the settings file the extension may read.
Host commands added: `watch <settings>` (polls the server and signals the working set; keep it running), `id <path>`, `evict <id>`, `download <id>`.
`run-live.sh` is the online half of the matrix and needs a TEST server; never point it at a real one.

**Host app and signed build (section 12).** With `BACKEND=http` the host is `App/Host.swift`, the menu-bar agent with the long-lived poller (it replaces the
old `watch` command): `open -a <app>` starts it; commands (`add`, `list`, `remove`, `signal`, `status`, `allow-deletions`, `login-item`, `connect`,
`keychain-selftest`) need `open -n -W --stdout <file> -a <app> --args <command>` while it runs. `DISPLAY_NAME` gives each run its own app name, which is
how System Settings lists the extension; `enable-provider.applescript` flips its switch (run it from Terminal.app). `../scripts/build-signed.sh` is the
signed build and must run in the owner's own session.
