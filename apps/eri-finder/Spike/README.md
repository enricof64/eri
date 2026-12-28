# Spike harness (not the product)

A host app plus a File Provider extension over the in-memory `FakeBackend`, assembled by hand, to see what the system does on a Mac
(`docs/dev/eri-files-finder.md`, section 7). Invented content only; the state is lost when the extension process ends.

    apps/eri-finder/Spike/build.sh <out-dir> -          # ad-hoc signed, no profile, no App Group
    open -W --stdout /tmp/out.txt -a "<out-dir>/ERI Files TEST.app" --args add     # also: list, url [id], signal, remove
    apps/eri-finder/Spike/run-matrix.sh <out-dir>       # after turning "ERI Files TEST" on in System Settings > File Providers

The host commands must run in the login session (`open`), not as a plain child of a remote shell. `run-matrix.sh` removes the domain when it
ends; remove the built app and the output directory yourself.
