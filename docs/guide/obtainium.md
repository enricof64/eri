# Install the ERI Android apps with Obtainium

[Obtainium](https://github.com/ImranR98/Obtainium) installs and updates the apps straight from this repository's
GitHub Releases. Every app has its own release (tag `<app>-vX.Y.Z`, title `ERI Chat 1.1.24`), so each app is its own
entry in Obtainium. Setting names below are those of the current Obtainium English UI; older builds word a few
of them differently (for example *Filter APKs by regular expression* for *Filter links by regex*).

| App | Filter links by regex | Package file |
|---|---|---|
| ERI Brain | `^eri-brain-` | `eri-brain-<version>.apk` |
| ERI Chat | `^eri-chat-` | `eri-chat-<version>.apk` |
| ERI Note | `^eri-note-` | `eri-note-<version>.apk` |
| ERI Task | `^eri-task-` | `eri-task-<version>.apk` |
| ERI Telefono | `^eri-phone-` | `eri-phone-<version>.apk` |
| ERI Message | `^eri-messaggi-` | `eri-messaggi-<version>.apk` |

## Steps (once per app)

1. In Obtainium, **Add App** and paste the repository URL (`https://github.com/enricof64/eri`).
2. Open the app's additional options before adding it and set **Filter links by regex** to the value in the table.
   The release also carries a mapping file and `SHA256SUMS`; the filter keeps only the APK.
3. Turn **Fallback to older releases** ON: the newest release of the repository is often another app's, and with
   the fallback off Obtainium stops at it.
4. Set **Version regex** to `\d+\.\d+\.\d+` so the tag `chat-v1.1.24` is read as `1.1.24`, the installed version name.
5. Leave **Verify the 'latest' tag** OFF (its default). Our per-app releases are created with `latest=false`
   (six apps would fight over one badge), so verifying it would only look for a release that is not there.
6. Add the app, then install. Repeat for the other apps; they share one signing key and update in place.

Optional: **Filter release titles by regex** (for example `^ERI Chat `) also pins an entry to its own app's
releases; it is not needed once the links filter and the fallback are set.

## Stable and dev

Stable is the default: a normal release. **Dev** builds are GitHub *pre-releases* of the same app (same package
name, same key). To receive them turn on **Include prereleases** in that app's options; turn it off again to go
back to stable only. Versions rise across both channels (one tag sequence per app), so moving between them is a
normal in-place update and, once a dev build is promoted, the stable release is the very same APK. Android never
installs a lower version over a higher one: going back to an older build means uninstalling the app first (its
data is lost unless the server holds it).

## Verify a download

Each release has `SHA256SUMS`: compare it with `sha256sum eri-chat-<version>.apk`. All six apps are signed with the
same release certificate; `apksigner verify --print-certs <apk>` must show the same SHA-256 certificate digest for
each. The release workflow can pin that digest in the repository, but this repository does not publish the value:
trust the one you saw on your first install and treat a change as a reason to stop.

See also: [Android apps](modules/android-apps.md), [release process](../dev/android.md).
