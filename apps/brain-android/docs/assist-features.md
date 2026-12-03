# Assist features: Eyes, Voice, Local, Agenda, Wake word

Back to the [README](../README.md).

## Eyes (P3)

Logic in `core/assist/…/assist/vision/` (attachments in `core/model/…/assist/vision/Images.kt`) ("look" phrases, excluded apps, text
filter, sizes, single rule `VisionPolicy`); Android in
`androidApp/…/assist/vision/` (AssistStructure, JPEG, CameraX) and
`AssistMediaActivity` (gallery/shooting/permission on behalf of the pill).
For the screen to arrive, on the phone: Settings → Default apps →
Digital assistant → **Use text from screen** and **Use screenshot**.
Contract: SPEC §5.

## Voice (P1)

Logic in `core/assist/…/assist/voice/` (common, tested with a fake microphone and
server); Android in `androidApp/…/assist/voice/`. **Trying it on the emulator without a
microphone** (debug build only): `adb push question.wav
/sdcard/Android/data/io.github.enricof64.eri.debug/files/voice-test.wav` → the Assist uses
the WAV in place of the microphone, at real speed; `adb logcat -s BrainVoice`
shows the `MISURA` lines with the timings. Remove the file to go back to the microphone.

## Local (P4)

4-level routing (SPEC §4.B): common logic in `core/assist/…/assist/local/`
(`LocalRules`, `TierRouter`, `LocalAssistant`, `LocalFirst`, offline queue) and
`core/assist/…/assist/offline/ModelFiles.kt` (generic download with resume and
SHA-256); Android in `androidApp/…/assist/local/` (LiteRT-LM, files, network, system
TTS, queue) and the **Profiles → Model on the phone** card.
**Trying it from adb without UI or server** (debug only):
`adb shell am broadcast -n io.github.enricof64.eri.debug/io.github.enricof64.eri.debug.LocalTestReceiver --es text "'timer di 3 minuti'" [--ez offline true] [--ez raw true]`
and `adb logcat -s BrainLocalTest BrainLocal` (`MISURA_P4` lines). Any `.litertlm`
in `/sdcard/Android/data/io.github.enricof64.eri.debug/files/local-model-test.litertlm`
replaces the downloaded model.

## ERI Agenda (SPEC brain-assist §35)

Profiles → "ERI Agenda" (`agenda/AgendaSettingsCard.kt`): morning briefing
on/off, time (06:00–11:00 band of the job), days, sections, and the
**phone's work calendar**. READ_CALENDAR is asked only when it is
turned on, after a line of explanation; you tick the calendars to read (e.g.
only "Work", Exchange/Outlook/work Google synced by Android) and the
choice stays on the phone (`AgendaSettings`). Those calendars are also the
only ones the `calendar_events` tool reads.

`AgendaWork` (WorkManager, daily, 30 min before the briefing on the chosen
days) reads today and tomorrow of the ticked calendars and sends to
`POST /v1/agenda/phone-events` only title, start, end, all-day,
place and calendar name, with a TTL that expires one hour after the briefing. The
server keeps them in memory and deletes them as soon as the briefing is composed. A
late run (Doze) beyond the briefing + 1 h sends nothing. Pure logic
in `core:model` (`AgendaPlan`, JVM tests), client in `core:network` (`AgendaApi`).

## Wake word (offline)

The word you SAY is one of those the included keyword-spotting model
can recognise (sherpa-onnx KWS, zipformer gigaspeech 3.3M, English,
open vocabulary). It is chosen in **Profile → Offline voice → Wake
word**: "Hey ERI" (default) or "Ehi ERI".
Changing it rebuilds the spotter on the fly, without downloading anything again. A stored
value that is no longer in the catalogue becomes the default (`VoicePacks.migrateWakeWordId`).
Catalogue and tuning in `VoicePacks.WAKE_WORDS` (`ERI`, `EHI_ERI`), choice in
`WakeWordConfig`; measurements in SPEC §178. The model package id is `kws-wake-word`;
on disk it lives in the model's own folder, so the id is only an in-memory key.

Measured on the server (2026-11-06): with synthetic Italian voices "Ehi ERI" is
recognised about a third of the time, against more than nine in ten for a common English
word, at equal false alarms. The settings say so. A configurable assistant name (user-chosen
phrase, tokenised on the device) is planned; a purpose-trained model (or a multilingual KWS)
would be needed for better recognition.

A build can impose its own word (and then the settings offer no
choice), without retraining:

1. Tokenise the phrase with the package's `bpe.model` (sentencepiece, or sherpa-onnx's
   `sherpa-onnx-cli text2token` tool), e.g. "HEY ERI".
2. Set at build time (Gradle property or environment variable):
   - `brain.wakeWord.keywords` / `BRAIN_WAKE_WORD_KEYWORDS`: one phrase per line,
     lines separated by `;`, in sherpa-onnx's format
     (`<token…> :<boost> #<threshold> @<name>`);
   - `brain.wakeWord.label` / `BRAIN_WAKE_WORD_LABEL`: what the UI shows. Alone
     (without keywords) it only renames the chosen word.
3. Try it and tune it: raise the threshold (`#`) and lower the boost (`:`)
   until the false alarms disappear without losing real calls.
