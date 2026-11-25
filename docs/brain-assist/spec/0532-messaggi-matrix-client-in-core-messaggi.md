## 532. ERI Messaggi: the Matrix client (`MatrixApi`, `MatrixSyncEngine`) and the cache store move to `:core:messaggi` (2026-11-25, branch `refactor/messaggi-share-3`)

Step 2b of the audit `audit-messaggi-phone-20261125` (stacked on 531: the part of step 2 that needed platform seams). No visible change on Android; no function removed; package names unchanged.

### 532.1 What moved (`git mv`)
- `MatrixApi` (the Client-Server REST calls over ktor, 536 lines), `MatrixSyncEngine` (the sync loop, mutations and history paging, 777 lines) and `MessaggiLocalStore` (the JSON layer over the shared `MessaggiDatabase` of `:core:store`) to `commonMain`. `MatrixApiTest` to `commonTest`.
- `:core:messaggi` now depends on `:core:store` (api) and on kotlinx-coroutines; tests on ktor's `MockEngine` and coroutines-test.

### 532.2 What was rewritten to be common
- `java.net.URLEncoder` (every path of the API): `urlEncode` (`data/UrlEncoding.kt`), same rules (letters, digits and `.-*_` stay, space is `+`, the rest is upper-case `%XX` over UTF-8). `UrlEncodingTest` (JVM) compares it with `URLEncoder` on every BMP character, surrogate pairs and a corpus of Matrix identifiers: identical. `MatrixApiTest` decodes paths with ktor's `decodeURLPart`.
- `java.util.UUID` (transaction ids): `kotlin.uuid.Uuid.random()` (same 36-character lower-case form).
- `java.io.File` in `downloadMediaToFile`: the common member is `downloadMediaStreaming(…, openSink: () -> DownloadSink)` (the sink is opened only after a 2xx answer and closed when the body ends or fails, as before); `downloadMediaToFile(…, dest: File)` stays in `:app-messaggi` as an extension in the same package (`MatrixApiFiles.kt`), so `MediaFileCache` did not change.
- `synchronized`, `android.util.Log.w`, `Dispatchers.IO`, `System.currentTimeMillis`, `@Volatile`: `data/Platform.kt` (`expect class PlatformLock` re-entrant, `logWarning`, `ioDispatcher`; actual Android: `ReentrantLock`, `Log.w`, `Dispatchers.IO`; actual iOS: `NSRecursiveLock`, `println`, `Dispatchers.IO`), `kotlin.time.Clock.System`, `kotlin.concurrent.Volatile`.
- `RoomLocalPrefs` (SharedPreferences) is now an interface in `commonMain`; the Android implementation is `SharedPreferencesRoomLocalPrefs` (same file `messaggi_room_local`, same keys) and `RoomLocalPrefs(context)` is a function with the old call. The `MessaggiDatabase(context)` factory (Android SQLite) moved to `MessaggiDatabaseAndroid.kt`.

### 532.3 Left in `:app-messaggi`
`MessaggiApplication` (wires the engine), the stores on `SharedPreferences`, `MediaFileCache`, the loaders, everything Android. The view models (step 3) still depend on `MessaggiContainer`, the Android `Application`: they read `Context`, `Manifest` permissions, `NativeSmsSender`, `MessaggiNotifier` and `java.io.File`, so they cannot move before those are behind ports (the audit's «zero android.*» for the view models was wrong: `ConversationViewModel` imports `android.Manifest`, `PackageManager`, `ContextCompat`).

### 532.4 iOS
`Platform.ios.kt` is written but cannot be compiled from this server: to check on a Mac with `:core:messaggi:compileKotlinIosSimulatorArm64`. No iOS app uses the module.

### 532.5 Checked
`:core:messaggi:compileCommonMainKotlinMetadata`, `:core:messaggi:testDebugUnitTest` (`MatrixApiTest`, `UrlEncodingTest`, the earlier moved tests), `:app-messaggi:testDebugUnitTest`, `lintDebug` of both, `:app-messaggi:assembleDebug`; the 100 reference shots of ERI Messaggi are byte-identical to those of the branch of 531; `scripts/spec-sections.py`.
Not checked: a sync against a real homeserver (only the request shapes pinned by `MatrixApiTest`), a device run, the iOS compile.
