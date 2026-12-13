## 901. ERI Auto: the Android Auto companion app for Google Play (2026-12-13, branch `feat/app-auto`)

ERI in the car without depending on how ERI Chat was installed. Android Auto lists Car App Library apps
only when Google Play started the install (§183: «Unknown sources» does not cover them, and the sideload
route through Obtainium and Shizuku is fragile). So the car screen of §170 also ships as a small app of its
own, `:app-auto` (`io.github.enricof64.eri.auto`), meant for Google Play. ERI Chat, ERI Brain and the others
stay on Obtainium, unchanged. This section says what ERI Auto is, what it deliberately is not, and what it
needs from the server (nothing new).

### 901.1 Contract

- **What it is.** The car call of §170 and the car phone tools of §172, in a Car App Library app (category
  IOT, template screens only, car API level 1 minimum): «Parla con ERI», «Scorciatoie» (take me home, music),
  the spoken and on-screen «Conferma»/«Annulla» before a call, approvals asked by ERI (§26) answered by voice
  or buttons. The call is one conversation of the person's history (`client: chat`, `mode: car`): ERI Chat
  shows it afterwards. The server sees the same `hello` as ERI Chat's car call.
- **The tools of the call** (announced in `hello.device_tools`, in `CarPhoneTools.ORDER` without what the app
  does not have): `set_timer`, `contacts_search`, `call`, `navigate`, `media_control`, `set_volume`.
- **What it does NOT have, on purpose.** No `send_sms`, no `read_notifications` (notification access), no
  calendar tools, no `current_location`: they need permissions Google Play restricts (SMS and call log only for the
  default handler, with a declaration form and a review of weeks) or sensitive access. «Mando un SMS» and «leggimi
  i messaggi» stay in ERI Chat's car call. The server never offers the model a tool the app did not announce, so
  nothing changes there.
- **Permissions** (manifest, guarded by `AutoGuardTest`): `INTERNET`, `ACCESS_NETWORK_STATE`, `RECORD_AUDIO`,
  `MODIFY_AUDIO_SETTINGS`, `CALL_PHONE` (always after a spoken «Confermi?», §172), `READ_CONTACTS`. Nothing else.
  A missing one is said once at the start of a call and never asked at the wheel (the phone page asks, parked).
- **Access.** The app has its OWN profile and token (its own Keystore key) and talks to the server directly. It
  shares nothing with the other ERI apps through signature permissions: its signing key may differ (Play App
  Signing), so «use the Second Brain profile», the profile exchange and the hand-off of calls to ERI Telefono do
  not exist here. Onboarding is the one of `core:onboarding` without «sign in with a provider»: the server
  address and the token, or the QR code (the secret card of §838 reaches the apps with its own work). The token
  is never logged nor shown after it is entered.
- **The phone page** (`MainActivity`): sign in or out, the permissions with their reasons, «Take me home» (the
  addresses of «casa» and «lavoro», kept on the phone), and whether Android Auto will list the app (§183:
  installed by Google Play or not).
- **Server.** No change. `client: chat` is the existing client of ERI Chat; ERI Auto adds no endpoint.

### 901.2 Google Play preparation

- `docs/store/eri-auto/`: the listing (short and long text in Italian and English, category, content rating
  notes), the data-safety answers, the permission declarations (none restricted), the privacy notice and the
  checklist of the internal test for the owner.
- A bundle build (AAB) of `:app-auto` signed with an UPLOAD key kept in repository secrets, as a SEPARATE job of the
  release workflow, OFF until the owner has a Play Console account and sets the repository variable
  `ERI_AUTO_PLAY_ENABLED`. Nothing is uploaded to Play by the workflow: the owner uploads the bundle in the
  console for the internal test.
- `eri-auto` is in `.github/android-apps.json` with `"release": false` and `"github_release": false`: CI builds
  and tests it, and `android-release-carry.py plan` never selects it (not even for `apps=all`), so no
  ERI Auto APK reaches the GitHub Releases or Obtainium: a copy installed by hand would be hidden by Android Auto.

### 901.3 Tests and what is verified

- `AutoGuardTest`: the manifest holds exactly the permissions above and none that Play restricts; the car app
  is declared with the IOT category; the quick rows need no restricted access; English and Italian strings have the same
  keys. `CarPhoneToolsTest`: the permission messages name another app and page when asked to.
- NOT verified on a device or in a car: the look of the screens, the car microphone, the audio focus, the call
  hand-off, Android Auto listing the app when installed from Play, TalkBack. The code is compiled and tested by CI
  only.
- NOT done: the secret card in the app (§838), a launcher icon of its own (ERI Chat's orb is reused for now),
  Apple CarPlay (a different path: Apple grants an entitlement per app category).
