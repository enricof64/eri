## 320. Messaggi voice proximity pause (2026-11-18, branch `msg-voice-proximity`)

ERI Messaggi (Android) plays voice notes with the WhatsApp proximity behaviour.

### 320.1 Contract

- While a voice note plays and the proximity sensor reports NEAR (debounced), the audio goes to the
  earpiece and the proximity screen-off wake lock is held (already the case before this section).
- When the sensor then reports FAR, the note PAUSES and route, audio mode and screen are restored
  (the speaker is the default again). The pause is armed only after a NEAR was really applied: the first
  FAR after registration, or a flapping sensor, never pauses. Pure rule: `ProximityGate`.
- With headset, Bluetooth, wired or hearing-aid output the sensor is ignored (no route change, no
  pause, screen stays on). With no sensor nothing happens.
- ~~`ON_STOP` of the conversation pauses the note~~ — superseded by §817: playback continues with the screen off
  or the app in the background (foreground `mediaPlayback` service).
- Sensor, wake lock and forced communication device are released on pause, stop, completion and
  when the controller is released.
- Not done on purpose: no change to the `MediaPlayer` stack (`setCommunicationDevice` + `USAGE_VOICE_COMMUNICATION`, API 31+).

### 320.2 Tests and what is verified

`ProximityRoutingTest` covers `ProximityGate` (first FAR, NEAR then FAR, repeated NEAR, external route,
headset while near, reset). NOT verified: a real phone (sensor, earpiece routing on OEM audio policies,
whether some OEM delivers `ON_STOP` when the proximity lock darkens the display).
