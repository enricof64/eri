## 322. Messaggi voice notes: Riassumi always available, larger controls (2026-11-18, branch `msg-voice-summarise-controls`)

### 322.1 Contract

- «Riassumi» on a voice note: shown whenever a transcript (or a summary) exists; enabled from 60 characters of
  transcript, otherwise disabled with the hint «Too short to summarize». With no transcript yet it is offered
  for notes of 30 s or more (it chains the transcription) and hidden for shorter ones. Pure rule:
  `voiceSummaryAvailability`. Root cause of the old gap: the chip needed `info.duration >= 30 s` (often absent on
  bridged notes) or a 280+ character transcript, and the transcript lived only in the ViewModel.
- A running or failed action never erases an existing transcript/summary (`MessageAiState.Done.busy/failure`).
- Transcripts and summaries are kept on the device (`MessageAiStore`, app-private preferences, newest 300), so they
  are there after reopening the chat. Not in the Matrix cache schema; no sync change.
- Controls: play/pause 48 dp; scrubber 48 dp tall with a visible handle; «elapsed / total»; speed chip
  1× → 1.5× → 2× → 1× with a 48 dp hit area and a haptic tick; AI chips are 36 dp pills.

### 322.2 Tests and what is verified

`MessageAiTest`, `MessageAiCodecTest`, `AudioPlaybackControllerTest`. NOT verified: on a real phone (touch feel,
haptic strength); no screenshot test in this module.
