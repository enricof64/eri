## 531. ERI Messaggi: the domain, the Matrix DTOs and the SMS rules move to `:core:messaggi` (2026-11-25, branch `refactor/messaggi-share-2`)

Step 2 of the audit `audit-messaggi-phone-20261125` (stacked on 530). No visible change on Android; no function removed. Package names are unchanged, so no import in `:app-messaggi` changed.

### 531.1 What moved (`git mv`, history kept)
- `domain/` (17 files, `RoomAccumulator` included: the merge of a Matrix `/sync` into rooms, 1125 lines) and `domain/sms/` (6 files: `SmsMerge`, `UnifiedRooms`, `SmsNotifyPolicy`, `SmsAddress`, `LocalSms`, `SmsBridgeHealth`), `data/MatrixDto.kt` (the DTOs and the JSON helpers of `/sync`), `data/MatrixSession.kt` (the stored account) and `data/ForwardContent.kt`: about 3000 lines, to `core/messaggi/src/commonMain`.
- 15 test files (2883 lines) to `commonTest`: `RoomAccumulatorTest`, `MatrixDtoTest`, `ChatModelsTest`, `SmsMergeTest`, `SmsAddressTest`, `ForwardPlanTest`, … They run in `:core:messaggi:testDebugUnitTest` (the same JVM runner as before: the Android target of the module).
- `PureCommonMainTest` is in the module: no `android.*`, `java.*`, `String.format` in `commonMain`.

### 531.2 What was rewritten to be common
- `java.text.Normalizer` (`foldForSearch`, `SmsAddress.normalizeBody`): `expect fun unicodeNfc` / `unicodeNfd` (`domain/UnicodeText.kt`, internal), actual on Android with `Normalizer`, on iOS with `NSString` (`precomposedStringWithCanonicalMapping` / `decomposedStringWithCanonicalMapping`).
- `java.security.MessageDigest` + `"%02x".format` (`SmsNotifyPolicy.fingerprint`): `sha256` of `:core:network` (already an expect/actual) and a manual hex: same 20 hex characters as before, so the stored ledger of notified messages stays valid (`SmsNotifyPolicyTest` pins a value).
- `ChatListScreen`: `room.lastMessage` is read through `?.let` (a smart cast does not cross a module).

### 531.3 Left in `:app-messaggi` on purpose
`SmsNotifyPolicyTest` (it needs `LocalSmsReadState`, SharedPreferences), `LinkPreviewTest`, `WhatsAppStatusTest`, `SmsPrivacyTest`, `FilterRoomsTest`, … (they exercise `ui/` or `data/` classes that stay Android until steps 3 and 4). `MatrixApi`, `MatrixSyncEngine` (`java.io.File`, `URLEncoder`, `UUID`, `synchronized`, `Log`), `OggOpusRemux`, the stores and everything Android: not in this step.

### 531.4 iOS
`UnicodeText.ios.kt` is written but cannot be compiled from this server (Linux): to check on a Mac with `:core:messaggi:compileKotlinIosSimulatorArm64`. No iOS app uses the module and none of the tasks of `ios-build.yml` reaches it.

### 531.5 Checked
- `:core:messaggi:testDebugUnitTest` (204 tests, the moved ones), `:app-messaggi:testDebugUnitTest` (443), `lintDebug` of both, `:app-messaggi:assembleDebug`, `:core:messaggi:compileCommonMainKotlinMetadata`, `scripts/spec-sections.py`.
- The reference shots of ERI Messaggi (`MessaggiParityTest`, 100 images) rendered on the branch of 530 and on this one at the same moment (100 images) (the previews show wall-clock times): byte-identical.
