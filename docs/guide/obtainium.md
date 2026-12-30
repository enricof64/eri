# Install the ERI Android apps with Obtainium

[Obtainium](https://github.com/ImranR98/Obtainium) installs and updates the apps straight from this repository's
GitHub Releases. Every app has its own release (tag `<app>-vX.Y.Z`, title `ERI Chat 1.1.24`, APK
`eri-<app>-<versionName>.apk`), so **each app is its own entry** in Obtainium, with the same settings except one
(the links filter). The names below are the labels of Obtainium's English UI (`assets/translations/en.json`).

## Settings per app

Set these in the app's additional options when you add it (or later, from its page).

| Setting (exact label) | Value | Why |
|---|---|---|
| Filter links by regex | per app, see the next table | keeps this app's APK; the release also holds a mapping file and `SHA256SUMS` |
| Fallback to older releases | **ON** | the newest release of the repository is often another app's |
| Version regex | `\d+\.\d+\.\d+` | reads the tag `chat-v1.1.24` as `1.1.24`, the installed version name |
| Reconcile with installed app | **ON** | compares the release with the version Android reports, no false updates (older builds: *Reconcile version string with version detected from OS*) |
| Attempt to filter APKs by CPU architecture if possible | **ON** | harmless: the APK is universal, so one file is left either way |
| Include prereleases | **OFF** = stable (default). **ON** = dev builds, and **required for an app that has no stable release yet** (today ERI Files) | dev releases are GitHub pre-releases of the same app; the owner's own phone follows dev |
| Verify the 'latest' tag | **OFF** | our per-app releases are created with `latest=false`, so there is no "latest" to verify |

Every other per-app option: **leave default**. For completeness, the list in the current Obtainium:
Invert regex (links filter), Filter release titles by regex (+ Invert regex), Filter release notes by regex
(+ Invert regex), Include drafts, Sort method, Use latest asset upload as release date, Use release title as version,
Reconcile using, Minimum age for updates, Exempt from background updates, Skip update notifications, Refresh app
details before download, Use the time an update was found as its release date, Include ZIP files and Include tarball
files (with their APK filters), Track-only, App name, Author, Installation method, Set Google Play as the
installation source, Allow insecure HTTP requests, Expected signing certificate hashes, About.
(Optional: **Filter release titles by regex** `^ERI Chat ` also pins an entry to its app; not needed with the above.)

| App | Filter links by regex |
|---|---|
| ERI Brain | `^eri-brain-` |
| ERI Chat | `^eri-chat-` |
| ERI Note | `^eri-note-` |
| ERI Task | `^eri-task-` |
| ERI Phone | `^eri-phone-` |
| ERI Message | `^eri-messaggi-` |
| ERI Files | `^eri-files-` |
| ERI Finance | `^eri-finance-` |
| ERI Mail | `^eri-mail-` |
| ERI Archive (pre-release first: see [Installing ERI Archive via Obtainium](../operate/archive-obtainium.md)) | `^eri-archive-` |

Quick copy:

```
^eri-brain-
^eri-chat-
^eri-note-
^eri-task-
^eri-phone-
^eri-messaggi-
^eri-files-
^eri-finance-
^eri-mail-
^eri-archive-
\d+\.\d+\.\d+
```

## Steps (once per app)

1. In Obtainium, **Add App** and paste the repository URL (`https://github.com/enricof64/eri`).
2. Open the additional options and set the table above, with this app's regex in **Filter links by regex**.
3. Add the app and install. Repeat for the other apps: they share one signing key and update in place.

## Why these settings

With fallback off, Obtainium stops at the newest release even when it is another app's. Obtainium reads a release's
version from its tag; the Version regex turns `chat-v1.1.24` into the `1.1.24` that Android reports, so an app that is
up to date is not offered again. **Verify the 'latest' tag** would ask GitHub for the release marked "Latest", which
none of ours is.

## Stable and dev

**An app with only pre-releases** (ERI Files until its first stable release): with **Include prereleases OFF** Obtainium finds no release and reports no suitable release. Turn **Include prereleases** ON for that entry, keep **Filter links by regex** `^eri-files-` and **Fallback to older releases** ON, and turn prereleases OFF again once a stable release exists. Turning it ON also shows pre-releases of that app only: the filter keeps the entry on its own APK.

Stable is the default. To receive **dev** builds turn **Include prereleases** ON for that app; turn it off again to
go back to stable only. Versions rise across both channels (one tag sequence per app), so moving between them is a
normal in-place update (same package name and key), and a promoted dev release is the very same APK. Android never
installs a lower version over a higher one: going back to an older build means uninstalling the app first (its local
data is lost unless the server holds it).

## Verify a download

Each release has `SHA256SUMS`: compare it with `sha256sum eri-chat-<version>.apk`. From the release after this change each APK also carries a signed build attestation: `gh attestation verify eri-chat-<version>.apk --repo enricof64/eri` proves it was built by the release workflow (checksums alone only catch corruption). All nine apps are signed with the
same release certificate; `apksigner verify --print-certs <apk>` must show the same SHA-256 certificate digest for
each. The release workflow can pin that digest in the repository, but this repository does not publish the value:
trust the one you saw on your first install and treat a change as a reason to stop.

See also: [Android apps](modules/android-apps.md), [release process](../dev/android.md).
