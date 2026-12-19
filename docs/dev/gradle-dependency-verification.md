[Index](README.md)

# Gradle dependency verification (apps/brain-android)

`apps/brain-android/gradle/verification-metadata.xml` lists the sha256 of every artifact (jar, aar, klib, pom, Gradle module
metadata, plugin, the Kotlin/Native compiler) the Android and iOS builds download. When that file exists Gradle checks each
download against it, and **fails the build on an artifact that is not listed or whose hash differs**: strict mode is the
default, so no workflow had to change. CI therefore breaks if a dependency changes under the same version, or if a new
dependency arrives without a reviewed hash.

What it protects against: a tampered or replaced artifact on Maven Central, Google's Maven, the Gradle plugin portal or JitPack
(the same version served with different bytes), and an unreviewed new transitive dependency. What it does not: a dependency that
was malicious when its hash was first recorded (review the diff of the XML like a lock file), and the gaps listed below.

The Gradle wrapper itself is pinned separately (`distributionSha256Sum` in `gradle/wrapper/gradle-wrapper.properties`).

## Regenerate it

After changing `gradle/libs.versions.toml`, a plugin, or any dependency, or after a Renovate PR that bumps one. On the Mac, with
JDK 17 and the Android SDK (`ANDROID_HOME`), from a checkout (only the iOS tasks need Xcode, which the Mac has):

```bash
cd apps/brain-android
export JAVA_HOME=<a JDK 17>  ANDROID_HOME=<the Android SDK>
bash gradle/verification/regenerate.sh
git diff --stat gradle/verification-metadata.xml     # read it: only the dependency you changed should appear
```

The script runs `./gradlew --write-verification-metadata sha256` over every module's unit tests, lint, debug build, the R8
release build of the four apps CI publishes, and the iOS klib compilation, plus `resolveAll` (init script
`gradle/verification/resolve-all.init.gradle`), which resolves every configuration of every project and adds the **Linux x86_64
variants** of aapt2 and the Kotlin/Native compiler. Gradle records only the variant of the machine it runs on, and CI also runs
on Linux, so without them the Linux jobs would fail on the first run. It uses a **clean Gradle home** (a temporary directory, about 15 to 25 minutes): Gradle writes a checksum only for what it
resolves in that very build, and with a warm `~/.gradle` it left entries out (a plugin-classpath pom) that the next clean build
then rejected. Gradle merges into the existing file and never drops an
entry: delete the file first (and rerun) to prune versions no longer used. Failing tests or lint do not matter for this; a
task that does not run does, so read the cause of any `BUILD FAILED`.

Check without writing, from a clean Gradle home (`GRADLE_USER_HOME=$(mktemp -d)`): run the same tasks without the
`--write-verification-metadata` flag; any missing checksum stops the build with a "Dependency verification failed" report
(`build/reports/dependency-verification/`). Never turn verification off (`--dependency-verification off|lenient`,
`org.gradle.dependency.verification`): `tests/test_gradle_dependency_verification.py` fails if a workflow or `gradle.properties` does.

## What breaks, and what is not covered

- **Renovate's Gradle PRs go red** until the XML is regenerated on the Mac: Renovate cannot run this. Push the regenerated file to
  the PR branch (that is the intended review step: the XML diff shows what the bump pulls in).
- **A new platform** (a Windows or Intel-Mac developer, an arm64 Linux runner) needs its aapt2 and Kotlin/Native variant added in
  `resolve-all.init.gradle`; the file holds osx arm64 and linux x86_64 only.
- **Not verified by Gradle** (outside dependency resolution): the Gradle distribution (pinned by its own sha256, above);
  Kotlin/Native's LLVM and sysroot downloads into `~/.konan` (iOS builds on macOS use Xcode, on Linux CI the cache is keyed on
  `libs.versions.toml`); Robolectric's `android-all` jars, downloaded while tests run (see `.github/gradle/ci-robolectric.init.gradle`);
  GitHub Actions (pinned by commit sha); the Android SDK packages the runners install.
- Signatures are not verified (`verify-signatures` false): only checksums. Most artifacts are unsigned or signed by keys that cannot
  be pinned here; the sha256 of the version you reviewed is the control.
