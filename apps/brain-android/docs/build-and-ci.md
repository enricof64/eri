# Build, CI, signing and third parties

Back to the [README](../README.md).

## How to build

iOS only, on Linux and optional: `.github/workflows/ios-compile-linux.yml` compiles all the modules and the app-ios-* to klib on every PR that touches them (it does not verify iOS linking or tests; see `docs/dev/ios-build-ci.md`).

In CI: `.github/workflows/_android-app.yml` (apps and tasks in
`.github/android-apps.json`; on PRs all the touched apps in a single job, from
`pr.yml`), called on main by `android-apk.yml` (all the apps touched by the merge in a
single job; ERI Brain → artifact `brain-android-debug`, file
`second-brain-<ver>-debug.apk`; ERI Chat → `eri-chat-debug`, `eri-chat-<ver>-debug.apk`;
ERI Note → `eri-note-debug`, `eri-note-<ver>-debug.apk`). The per-app workflows
`android-{chat,notes,tasks,phone}-apk.yml` are manual only. Test → lint → `assembleDebug`
(the apps released by `android-release.yml` — Brain, Chat, Note, Task, Phone, Message — also build the R8 release, unsigned, so a missing keep rule fails the PR; ERI Auto, never released on its own, does not). A change in `core/`, `build-logic/` or
`gradle/` rebuilds both; a change in one app only that one; `.md` files
none. On the server, without touching `docker.img` (serialised with the lock):

```bash
# persistent SDK (without emulator) in /srv/appdata/android-dev/sdk-brain
flock /srv/appdata/brain-assist/gradle.lock \
docker run --rm -e ANDROID_HOME=/sdk -e ANDROID_SDK_ROOT=/sdk -e LANG=C.UTF-8 \
  -v /srv/appdata/android-dev/sdk-brain:/sdk \
  -v /srv/projects/<worktree>/apps/brain-android:/src \
  -v /srv/appdata/android-dev/gradle-cache:/root/.gradle \
  -w /src android-dev:local ./gradlew --no-daemon \
  :core:model:testDebugUnitTest :core:network:testDebugUnitTest \
  :core:assist:testDebugUnitTest :core:onboarding:testDebugUnitTest \
  :core:push:testDebugUnitTest :core:sync:testDebugUnitTest :app-chat:testDebugUnitTest :app-notes:testDebugUnitTest :androidApp:lintDebug \
  :app-chat:lintDebug :app-notes:lintDebug \
  :androidApp:assembleDebug :app-chat:assembleDebug :app-notes:assembleDebug
```

For the Assist on the emulator: `adb shell cmd role add-role-holder
android.app.role.ASSISTANT io.github.enricof64.eri.debug 0` and then
`adb shell input keyevent KEYCODE_ASSIST`.

On the phone: Settings → Apps → Default apps → **Digital assistant** →
ERI Brain; on One UI then Advanced features → Side key → Press and hold →
Digital assistant.

### Signing

All the apps are signed with **the same key** (in-place updates +
profile sharing). Search order (build-logic):
`BRAIN_KEYSTORE_PATH` (+ `BRAIN_KEYSTORE_PASSWORD`, `BRAIN_KEY_ALIAS`,
`BRAIN_KEY_PASSWORD`; in CI from the secret `BRAIN_DEBUG_KEYSTORE_B64`) →
AGP's per-machine debug key (there is NO keystore in the repo) (forks, contributors: those APKs do not update
the published ones). **Never rotate the key**: Android would refuse
updates of installed apps.

The **release** (R8, no `.debug`) has **its own** key, separate from the debug one
and never in the repo: `BRAIN_RELEASE_KEYSTORE_PATH` +
`BRAIN_RELEASE_KEYSTORE_PASSWORD` + `BRAIN_RELEASE_KEY_ALIAS`
(+ `BRAIN_RELEASE_KEY_PASSWORD`). Without them, the release APK comes out unsigned.
With `-Pbrain.release.signWithDebugKey=true` it comes out signed with the debug
key: only to try it on a phone, never to publish. Commands and signature
verification: `docs/dev/android.md`, "Release build (signed)".

## Third parties

- [`gkonovalov/android-vad`](https://github.com/gkonovalov/android-vad) (MIT),
  `silero` module: contains the Silero VAD model (MIT) and brings
  `onnxruntime-android` (MIT). From JitPack, limited to its group in
  `settings.gradle.kts`. Debug APK: +~17 MB (compressed native libraries, only
  arm64-v8a and x86_64).
- [LiteRT-LM](https://github.com/google-ai-edge/LiteRT-LM) 0.18.0
  (`com.google.ai.edge.litertlm:litertlm-android`, Apache-2.0, Google Maven):
  the model on the phone (P4). It brings `liblitertlm_jni.so` (+~22 MB compressed
  in the APK for arm64-v8a + x86_64), Gson and kotlin-reflect. The **model is not
  in the APK**: Gemma 4 E2B (2.59 GB) / E4B (3.66 GB) from
  `huggingface.co/litert-community`, Apache-2.0 licence, downloaded on request.
- [CameraX](https://developer.android.com/jetpack/androidx/releases/camera)
  1.4.2 (`camera-camera2`, `camera-lifecycle`, `camera-view`, Apache-2.0):
  preview and last frame of the turn-based video call (P3). No ML Kit.
- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 1.13.8 (Apache-2.0),
  `static-link-onnxruntime` AAR downloaded and verified by the build
  (`androidApp/build.gradle.kts`, `third_party/` folder ignored by git):
  STT/TTS/KWS of the offline voice (P4b). APK: +~21 MB (two ABIs).
- [Apache Commons Compress](https://commons.apache.org/proper/commons-compress/)
  1.28.0 (Apache-2.0): extraction of the models' `.tar.bz2` packages.
- Models (downloaded by the user, never in the APK): Parakeet TDT 0.6B v3 (CC-BY-4.0),
  Piper voices paola (CC0 data), siwis (CC-BY-4.0), cori (public domain), KWS
  zipformer gigaspeech (Apache-2.0).
- The Home Assistant Android app (Apache-2.0) was only a **reference** for
  the assistant/audio-streaming scheme: no code copied.
