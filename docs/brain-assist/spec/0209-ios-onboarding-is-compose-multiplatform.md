## 209. iOS: onboarding is Compose Multiplatform (2026-11-15, branch `feat/ios-onboarding`)

`:core:onboarding` (adding a profile, readable errors, OIDC sign-in, account screens) now builds for Android and iOS (`iosArm64`, `iosSimulatorArm64`); the Android apps are unchanged.

- **commonMain**: `OnboardingScreen`, `OnboardingViewModel` + `humanMessage`, the account section (`AccountSection`, `TokenRejectedBanner`, `AccountDialogs`), `OidcRedirects`,
  `QrScanResult`, and the pure sharing rule (`ProfileSharePolicy`, `ShareDecision`, `ProfileShareContract`). The view models use the KMP `androidx.lifecycle:lifecycle-viewmodel`
  (new catalog entry, Apache-2.0); `collectAsStateWithLifecycle` comes from `lifecycle-runtime-compose`.
- **Strings**: `src/commonMain/composeResources/values[-it]/strings.xml` and `strings_code_maps.xml` (same XML, `\'` replaced by `'`), read with `org.jetbrains.compose.resources.stringResource(Res.string.x)`.
  `Res` is public (`io.github.enricof64.eri.core.onboarding.generated.resources`); the four permission strings of the manifest stay Android resources (`androidMain/res`). Consumers that read this module's
  strings (`SettingsUi`, `WorkMaps`, `WorkProjects`, `WorkProjectUi`) now use `Res`. A non-composable lookup needs the suspend `getString`.
- **`expect/actual`** (what a screen needs from the platform): `rememberToaster`, `rememberClipboardReader`, `relativeTimeText`, `tokenStorageNote` (`ui/platform`),
  `rememberOidcPlatform` (pending store, device name, open the provider's page; `OidcPlatform`), `rememberQrScanner`, `rememberProfileImporter` (the «Use the ERI Brain profile» button; null = not offered).
- **Android-only (androidMain)**: ZXing scanner, `OidcAndroid` (browser + redirect through the activity), `ImportSharedProfile`/`ProfileSharePlatform`, `ShareIntake`, `ChatHandoff`,
  `ApprovalAuth` (Keystore/biometric), `AppSettingsMirror`, `ServerPrefsDoc`, `PersonPrefsCards`, `CodeMapsPane` (they use SharedPreferences, `java.text`, `TimePickerDialog`).
- **iOS**: manual server + token entry, paste, readable errors and the account screens work from the shared code. **OIDC** uses `ASWebAuthenticationSession` (callback scheme `eri`, shared Safari
  session; the redirect goes to `OidcRedirects` like on Android; closing the sheet shows «Accesso annullato»); the pending PKCE state is in `NSUserDefaults`. **QR** uses AVFoundation
  (`AVCaptureMetadataOutput`) in a full-screen `UIViewController` presented over the app, not a `UIKitView` (no camera object lives in the composition); the host app needs `NSCameraUsageDescription`.
  The toast is a one-button alert; the clipboard is `UIPasteboard`.
- **Out of scope on iOS**: profile sharing between the ERI apps (needs a Keychain access group: paid developer program). `rememberProfileImporter` returns null there; the interface is ready.
- Tests: `ProfileSharePolicyTest` moved to `commonTest` (runs on iOS and Android) plus `OnboardingMessagesTest`; `ChatHandoffTest` stays in `androidUnitTest`.
  There is no `PureCommonMainTest` here: commonMain imports `androidx.compose.*` and `androidx.lifecycle.*`, which that test forbids.
- Not checked: the iOS screens, the ASWebAuthenticationSession sheet and the QR scanner in a running app (compiled and linked only; the simulator has no camera).
