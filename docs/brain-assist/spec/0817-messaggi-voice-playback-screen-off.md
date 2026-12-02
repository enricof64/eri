## 817. Messaggi voice playback keeps going with the screen off (2026-12-02, branch `fix/messaggi-audio-playback`)

Amends §320 (the `ON_STOP` pause rule is removed) and §196. ERI Messaggi (Android) only.

Real-device reports: (1) a 1:14 voice message played with headphones «switched off» after about a minute;
(2) with the screen turned off (power button) the audio stops. Root cause of both, the same line:
`ConversationScreen` calls `AudioPlaybackController.onHostStopped()` on `ON_STOP`, which paused any note not on the
earpiece. Screen timeout or power button stops the activity, so playback was paused — nothing was ever keeping the
process or the CPU awake for it. The proximity wake lock was NOT the cause: with an external output `start()` returns
before registering the sensor, and the lock is held only on the earpiece route.

### 817.1 Contract

- **Playback continues with the screen off or the app in the background.** `onHostStopped()` is a no-op. Playback ends
  when the note finishes, the person pauses/closes it, or the conversation screen is left for good (ViewModel cleared).
- **Foreground service `VoicePlaybackService`** (`foregroundServiceType="mediaPlayback"`, permission
  `FOREGROUND_SERVICE_MEDIA_PLAYBACK`, plus the existing `POST_NOTIFICATIONS`) started when a note starts or resumes,
  stopped when the controller resets. It owns no player: `VoicePlaybackBridge` carries a snapshot
  (playing, position, duration, speed, sender name) controller → service and transport commands service → controller.
  It exposes a framework `MediaSession` (play, pause, seek, stop: lock screen, headset buttons) and a media
  notification (play/pause, close). While paused it detaches from the foreground (dismissible notification).
  Same shape as `VoiceRecordingService`; no shared playback service existed in the other ERI apps.
- **Partial wake lock only while playing:** `MediaPlayer.setWakeMode(PARTIAL_WAKE_LOCK)`. No WifiLock: the file is
  always fully downloaded to `MediaFileCache` before playback (§ `MediaFileCache` doc), nothing streams.
- **Audio focus** `AUDIOFOCUS_GAIN` (speech): permanent loss pauses and does not resume; transient loss, including
  `CAN_DUCK`, pauses (spoken word is never ducked) and resumes on gain only if focus caused the pause. A note is
  played even if focus is not granted (e.g. in a call). Pure rule: `focusAction`.
- **`ACTION_AUDIO_BECOMING_NOISY`** (headphones unplugged, Bluetooth dropped) pauses.
- **Proximity screen-off lock** only on the earpiece route and only when no external output is connected, re-checked at
  every proximity event with ALL output devices (A2DP/BLE headsets connected mid-note do not show in
  `availableCommunicationDevices`). Pure rule: `mayHoldProximityScreenOff`. Released on pause, stop, completion;
  10-minute safety timeout unchanged.
- Not done on purpose: no keep-screen-on flag (the point is the screen may sleep); no ducking; the notification title is
  the sender name, no cover art.

### 817.3 Start latency (tap to first sound)

Stages, in order: (1) file availability — the bubble fetches the file into `MediaFileCache` as soon as it composes, so
at the tap it is normally a cache hit (a stat, microseconds; no E2EE here, the bridge rooms are not encrypted, so no
decrypt stage); a miss costs the whole download, the play button shows a spinner meanwhile. (2) `MediaPlayer`
preparation, now `prepareAsync` (it was a blocking `prepare()` on the main thread). (3) route set-up (audio mode,
communication device, sensor). (4) the deliberate `PLAY_START_DELAY_MS` = 500 ms before the first word (time to raise
the phone; not with headphones). Change: the 500 ms is now counted from the TAP, so (2)+(3) overlap it instead of
stacking after it (`remainingStartDelay`). The 500 ms itself is unchanged: it is a product choice. Each play logs
`VoiceLatency` lines (file hit/download, tap to prepared, tap to started).

### 817.2 Tests and what is verified

`PlaybackPolicyTest` (focus decisions, screen-off lock rule); `VoiceStartLatencyTest` (delay budget, timeline, cache-hit cost); `ProximityRoutingTest` unchanged. NOT verified: a real
phone (no device here): foreground-service start/promotion on Android 14/15, the notification/MediaSession on OEM
skins, `becoming noisy` on a real unplug, resuming from the notification while the app is in the background.
iOS Messaggi: not checked (Mac off); to compare later (`AVAudioSession` category `.playback` + background audio mode).
