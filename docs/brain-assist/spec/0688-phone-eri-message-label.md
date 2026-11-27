## 688. ERI Telefono: the contact-card row is called ERI Message (2026-11-27, branch `fix/phone-eri-message-label`)

Follow-up of §687 (the messaging app is shown as ERI Message). The «App collegate» row of the contact card in
ERI Telefono, which opens the messaging app, was still labelled «ERI Messaggi».

- Changed: the label (`ContactSections.kt`) and the comments that name it. The target is unchanged (explicit
  intent into the app, `io.github.enricof64.eri.messaggi`).
- **Parity of ERI Telefono changes by exactly one row of text**: the six contact-card screenshots
  (`contact-scheda` dark / light / fold, en and it) show «ERI Message» instead of «ERI Messaggi». Rendered with
  `:app-phone:recordParityShots` before and after: those six PNGs differ, every other one is byte-identical.
- Tests: `:app-phone:testDebugUnitTest` green. NOT verified on a device.
