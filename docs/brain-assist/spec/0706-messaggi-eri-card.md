## 706. ERI Message: suggestions from ERI wear an ERI identity (2026-11-27, branch `feat/messaggi-eri-card`)

The cards that ERI puts in the app (the calendar suggestion at the top of a chat, «Sovrapposto con … Aggiungi
all'agenda / Ignora», and the other ERI answers) were plain white cards, identical to the rest of the UI. The owner: they
should stand out so it is clear it is ERI.

### 706.1 Contract

- **One shared frame, `EriCard`** (app-messaggi, `EriCard.kt`; no «ERI card» existed in `core/*` to reuse: Chat,
  Note and Brain have their own unrelated cards). Soft tint made of the orb's colours (aqua, lilac, amber from
  `BrainColors`, 9-13 % alpha over the surface), a 1 dp border in the same gradient, a header with the small orb and
  the label «ERI», `contentDescription` «Suggerimento di ERI» (en «Suggestion from ERI»). Text stays in the normal ink
  (`t1`/`t2`) on at most ~13 % tint, so contrast is that of the plain surface in light and dark.
- **Buttons**: the main action is a filled tonal button (`EriCardPrimaryButton`), the secondary one stays a text button.
- **Motion**: nothing animates by default; the orb pulses only while ERI is working AND the system has not asked for
  reduced motion (`reducedMotion()`).
- **Cards that use it**: the calendar card at the top of a chat (`ScheduleCardTop`: «Aggiungi all'agenda» is the tonal
  button, «Ignora» and «Annulla» stay text), «Chi aspetta una risposta» in the chat list (`PendingRepliesCard`), the
  inline «Riassumi» result (`ChatAssistSummaryCard`) and the «Chiedi a ERI» / «Bozza di risposta» panel
  (`ChatAssistPanel`, its submit and «Usa questa bozza» buttons). The bottom sheet of the orb keeps its own sheet style.
  `ReplyWithEriCard` and `ChatEriSummaryCard` have no caller and were left alone.
- **No function changes**: same actions, same callbacks, same entry points; only the look and the header.

### 706.2 Tests and what is verified

`:core:messaggi` and `:app-messaggi` unit tests and `:app-messaggi:lintDebug` green. Parity: four new PNGs
(`preview-EriCard-EriCardDark/LightPreview`, en and it); the other Messaggi PNGs compared before/after differ only in
the clock-driven time labels (the previews use «now»), none of them renders an ERI card. NOT verified: the cards on a
device with real server data; the light variant of the new preview rendered dark in the JVM harness, so the light
contrast rests on the colour arithmetic, not on a screenshot.
