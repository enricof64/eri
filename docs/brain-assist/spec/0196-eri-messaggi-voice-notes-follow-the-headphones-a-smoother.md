## 196. ERI Messaggi: voice notes follow the headphones, a smoother ear switch, half a second before the sound, files that open (2026-11-15, branch `fix/messaggi-audio-pdf`)

- **Headphones.** `ProximityEarpieceRouter` looked for an external output only among `availableCommunicationDevices`, where
  Bluetooth A2DP earbuds do not appear, so it saw nothing connected and forced the loudspeaker; the note also played as
  `USAGE_VOICE_COMMUNICATION`, which Android treats as a call. Now `externalRouteActive()` asks ALL output devices (A2DP, wired,
  BLE, hearing aid, USB); with one connected the note is plain media (`playbackUsage`): no communication mode, no forced
  device, no proximity switching, the screen stays on.
- **Smoother ear/speaker switch.** The sensor flaps and used to re-route (and stutter) on every event: the last value within
  120 ms (near) / 250 ms (far) is applied, a route is applied only when it changed (`shouldSwitchRoute`), and the volume dips to
  zero while the output moves and comes back in five steps (`fadeInSteps`).
- **Half a second.** The sound starts 500 ms after the tap on play (`PLAY_START_DELAY_MS`; also after a pause), so the phone can be
  raised first; the bubble shows «playing» at once. Not with headphones. The playback speed is never applied before the player
  really started (it would act as `start()`).
- **Files that do not open.** A downloaded attachment was written straight into its final cache file, and any non-empty file was
  taken as complete: a download cut by a process kill left a truncated PDF that every later tap handed to the viewer. Now the
  download goes to a `.part` file renamed only when whole, and a cached file smaller than the message's declared size
  (`info.size`, a floor, never an exact match: a bridge may re-encode) is dropped and downloaded again.
- Tests: `ProximityRoutingTest`, `MediaFileCacheTest`.


