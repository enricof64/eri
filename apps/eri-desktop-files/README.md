# ERI Files for the Mac

Compose Desktop (JVM) app: the shared ERI Files screens (`FilesRoot`: spaces, folders, files, search, shares, invitations, devices,
the files address) plus **Folders on this Mac**, which keeps ordinary folders in step with a space through the `eri-sync` engine
(`docs/dev/eri-files-sync.md`, "The Mac client contract"). Design and reasons: `docs/dev/eri-files-mac.md`, section 14.

It is **its own Gradle build** (`settings.gradle.kts` here). It compiles the `commonMain` sources of `:core:model`, `:core:network`,
`:core:store`, `:core:designsystem`, `:core:files` and `:core:filesui` by path, so the Android and iOS builds, their module graph and
their dependency verification are untouched. What the shared code asks of the platform is in `src/jvmMain/.../Platform*.kt`.
Not in CI yet: a Mac builds it. Its dependencies are checked against `gradle/verification-metadata.xml`.

```bash
# a Mac, JDK 17, the Rust toolchain of rust/rust-toolchain.toml
apps/eri-desktop-files/scripts/build-mac-app.sh           # eri-sync (release) + "ERI Files.app", unsigned
cd apps/eri-desktop-files && ../brain-android/gradlew jvmTest
ERI_SYNC_BIN=.../eri-sync ERI_FILES_BIN=.../eri-files ../brain-android/gradlew jvmTest   # also runs the engine test on real binaries
```

`ERI_FILES_HOME` moves the app's own folder (default `~/Library/Application Support/ERI Files`: `config.json` mode 0600, the offline
cache `eri-files.db`, `folders.json`).

Secrets and transport: the device token is in the Keychain (service `ERI Files`), both the app's own and, for each synced folder, the engine's
(`eri-sync` reads it through `security`; `.eri-sync/config.json` holds no token). A plain `http://` address is refused unless the host is this Mac.
