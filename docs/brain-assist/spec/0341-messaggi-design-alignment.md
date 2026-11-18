## 341. Messaggi design alignment (2026-11-18, branch `msg-design-align`)

### 341.1 Contract

- Chat-list account filters and the composer «Invia con» chips share one pill chip (`MessaggiChip`) built on the
  design-system tokens (`BrainTheme`, `BrainType`): animated fill, haptic tick, visible 32 dp (28 dp compact) with a
  48 dp touch target. The shared `BrainChip` is unchanged (ERI Chat/Brain and the iOS parity shots depend on it).
- «Invia con»: with a single channel it is a one-line, non-interactive caption (account badge + name); the chips
  appear only when there is a real choice (native-SMS alternative).
- Send/record button: 48 dp, visibly dimmed when disabled; the camera button inside the text field is a 48 dp target;
  «Nuovo» FAB is a pill with a soft shadow.
- No behaviour change: same callbacks, same channel selection, no sync/Matrix code touched.
- Not done on purpose: header/dismiss icon buttons (28-36 dp) are left as they are, they sit in dense rows.

### 341.2 Tests and what is verified

Existing unit tests and lint pass; `@Preview`s (light/dark) in `MessaggiControls.kt`. The module has no Roborazzi,
so no screenshot was taken and nothing was seen on a device.
