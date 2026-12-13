# ERI Auto — internal test on Google Play: what the owner does

Order matters: the first two steps are slow, the rest takes an afternoon. Nothing here publishes the app to
the public: an **internal test** is a private channel for up to 100 testers you list by email.

1. **Create the developer account** (Google Play Console, one-time fee). Choose «personal» unless you have an
   organization. Complete the identity verification (can take days). Keep the account's recovery options safe.
2. **Create the app** in the console: name «ERI Auto», language Italian, «App», «Free». Accept the declarations.
3. **Choose the signing.** Let **Play App Signing** be on (the default). Play signs the app that users install with
   its own key; you sign the bundle you upload with an **upload key**. (Do not upload ERI's release key: the
   apps of the family that are installed by hand keep working because ERI Auto shares nothing with them through
   signature permissions, SPEC §901.1.)
4. **Make the upload key** (on a trusted computer, keep the file and the passwords in your password manager):
   `keytool -genkeypair -v -keystore eri-auto-upload.jks -alias eri-auto-upload -keyalg RSA -keysize 4096 -validity 10000`
5. **Put it in the repository secrets** (Settings → Secrets and variables → Actions): `ERI_AUTO_UPLOAD_KEYSTORE_B64`
   (`base64 -w0 eri-auto-upload.jks`), `ERI_AUTO_UPLOAD_KEYSTORE_PASSWORD`, `ERI_AUTO_UPLOAD_KEY_ALIAS`
   (`eri-auto-upload`), `ERI_AUTO_UPLOAD_KEY_PASSWORD` (if different from the keystore password).
6. **Turn the workflow on:** repository **variable** (not a secret) `ERI_AUTO_PLAY_ENABLED` = `true`. Then run the
   workflow «📦 ERI Auto bundle (Google Play)». It produces the artifact `eri-auto-aab` with `eri-auto-<version>.aab`.
7. **Upload the bundle** in Play Console → Testing → **Internal testing** → Create release → upload the `.aab`.
   Fill in the store listing (`LISTING.md`), the data safety form and the content rating (`PLAY-DECLARATIONS.md`),
   and the privacy policy URL (`PRIVACY.md`). An internal release is available within minutes, without review.
8. **Add testers:** a list of Google-account emails (yours, and the people who test in the car). Each opens the
   **opt-in link** from the console on the phone and installs from Play.
9. **Check Android Auto:** with the app installed from Play, open Android Auto → Customize launcher: «ERI Auto» is
   there. In the app, sign in (token or QR), enable the permissions, then in the car tap «Parla con ERI». The
   screen «ERI in auto» of the app says «Installed by Google Play».
10. **Before a closed or open test, or production:** a new personal account may be required to run a closed test with a
    minimum number of testers for a minimum number of days before production access. The numbers change: read
    the current rule in the console. Prepare the demo account for the reviewers (`PLAY-DECLARATIONS.md`).

If something in the console differs from these lines, the console wins; tell me and I fix the text.
