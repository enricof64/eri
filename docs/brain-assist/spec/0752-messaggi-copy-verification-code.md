## 752. ERI Message: «Copy code» on verification-code messages, in the notification and in the chat (2026-11-29, branch `feat/message-copy-code`)

### Problem

A message with a one-time verification code (2FA / OTP) had to be opened, the digits selected by hand and copied. The person is usually typing the code into another app within seconds.

### Decision

- **Detector** (`OtpCodeDetector`, pure Kotlin, on the phone only). A code is 4-8 digits (`123456`, `123-456`, `1234 5678`), or 5-8 upper-case letters and digits only right after a strong keyword. It needs a keyword nearby, in Italian, English or French: `codice`, `code`, `OTP`, `PIN`, `password`, `one-time`, `monouso`, `mot de passe` (strong); `verification`, `vérification`, `verifica`, `authentification`, `sicurezza`, `conferma`, `confirm`… (weak: the code must follow directly, only `:` / `è` / `is` / `est` between). No keyword, no code. A text longer than 600 characters never is one.
- **Not a code**: part of a date, time, decimal or longer/grouped number; an amount or a quantity (`€`, `EUR`, `min`, `km`, `%`); a year that is not right after the keyword; part of a URL; a number introduced by an order, tracking, invoice, reference, phone or postal word (`ordine`, `order #`, `commande`, `n°`, `tel`, `CAP`…); and a keyword used as a qualifier (`codice fiscale`, `promo code`, `code postal`, `tracking code`, `codice cliente`…). With several candidates the one nearest a keyword wins.
- **Notification**: a received message with a code gets a third action, **«Copia codice 123456»**, placed first, next to «Segna come letto» and «Rispondi». It is a broadcast `PendingIntent` (`FLAG_IMMUTABLE`) to the app's own non-exported receiver: it copies without opening the app. The action is rebuilt with the notification each time, so the stacked notification of one chat (stable id per room) never gets two copies of it; a later message without a code keeps the button for 10 minutes, a later message with a code replaces it.
- **Clipboard**: the clip is marked sensitive (`ClipDescription.EXTRA_IS_SENSITIVE`, Android 13+), a short «Codice copiato» toast is shown, and after 60 seconds the clipboard is emptied only if it is still that clip (Android 13+ `clearPrimaryClip`, older versions an empty clip). Whether it is still the same clip is decided on the clip description's creation time (an app in the background cannot read the text on Android 10+), plus the text when readable; an unreadable or different clip is left alone. Two timers: a main-thread `Handler` and a WorkManager job for when the process is gone.
- **Lock screen**: a notification with a code is `VISIBILITY_PRIVATE` with a public version that says only «Codice di verifica» (app name as title, no sender, no digits). The public version has its own «Copia codice» button that requires unlocking. Effect: the notification's default visibility was already PRIVATE without a public version, so with «hide sensitive content» the lock screen showed the system's generic placeholder; now it shows «ERI Message — Codice di verifica» and a button. With the phone setting «show all content» the lock screen still shows everything: only `VISIBILITY_SECRET` would hide it, and that would also hide the fact that a code arrived.
- **Chat**: under the text of a received message with a code, a «Copia codice» chip (the same pill as «Riassumi»), same clipboard rules.
- Everything is local: the code is not sent to any server, not logged and not in any analytics; the classes that carry it print `***` in `toString`.
- Strings in en, it and fr (`values-fr` holds only these four for now; every other string falls back to English).

### Tests

`OtpCodeDetectorTest`: synthetic corpus in it/en/fr (positives, several candidates, texts with no keyword, other kinds of code, dates, times, amounts, phones, years, tracking). `OtpNotificationTest` (Robolectric): actions and their intents/flags, one copy action however many rebuilds, public version without the digits and with an authentication-required button, the clipboard's sensitive flag and the clear-only-if-ours rule.

### Limits

Not tried on a real phone nor on a Samsung lock screen. A code in a message that is image-only, or longer than 600 characters, gets no button. A code written with words, or split by more than one separator, is not found.
