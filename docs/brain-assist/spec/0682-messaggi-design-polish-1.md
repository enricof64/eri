## 682. ERI Message design polish, step 1: bubble groups, flat list rows, accessibility (2026-11-27, branch `feat/messaggi-design-1`)

The owner liked the HTML mockup of a refined Messaggi (light and dark, palette `BrainColors`) and asked
for it **with every existing function and button kept**: the mockup is a visual direction, not a
functional spec. This section is the first of six small PRs (1 polish, 2 send/read ticks, 3 loading and
errors, 4 channel and SIM, 5 list and search, 6 visible rename to «ERI Message»). It holds the
inventory that all six follow, so nothing disappears by accident.

### 682.1 Inventory: where every existing function lives in the new UI

Rule: **nothing is removed**. A control that the mockup did not draw stays exactly where it is today.

| Function today | Place in the new UI | Step |
|---|---|---|
| List: title, ERI orb (inbox summary), `tune` menu (Archivio, Impostazioni, Esci) | unchanged header; the title is already large and the search is already always visible | 1 (no change) |
| List: account chips, «Non lette» toggle, Canali/Archivio groups | unchanged; counts and type filters are step 5 | 5 |
| List row: swipe-left tray (Archivia, Silenzia + durations, Sposta in Canali), swipe-right (Letto/Non letto), long-press pin | unchanged gestures; the row is now flat, the trays sit under it | 1 |
| List row: avatar with channel badge, name, preview with kind icon, OTP masking, time, unread badge, muted outline badge, manual-unread dot, muted bell | unchanged content; time of an unread chat in accent, row flat with an inset divider | 1 |
| List: pending-replies card, bridge banner, FAB «Nuova» (Fold: pill) | unchanged | 1 (no change), 3 for the banner |
| Conversation header: back, avatar, name, call, media gallery, search, `menu` (Info chat, Chiedi a ERI, Riassumi, Bozza) | unchanged | 1 (no change) |
| Bubbles: sender name in groups, tone per chat (pastel, «Minimal»), tail corner, time, «modificato», «da questo telefono» | grouped: name on the first bubble of a run, time and group photo on the last, inner corners tight; tone and tail kept | 1 |
| Bubbles: long-press menu (reactions row, Rispondi, Copia, Inoltra, Condividi, Modifica, Seleziona), swipe-to-reply, reaction pills, reply quote, link preview card, AI chips (Trascrivi, Riassumi), voice note player, photo/video/file/map bubbles | unchanged; the photo bubble gets a content description | 1 |
| In-chat search (counter, prev/next, highlight), selection mode (copy, forward, share, delete), day separators, scroll-to-reply highlight | unchanged | 1 (no change) |
| Composer: attach sheet (photo/video, camera, file, location, GIF/sticker, contact, schedule, Chiedi a ERI), voice note record/pause/stage, send-with chip (channel, SIM), native-SMS bypass, edit mode, reply chip, mentions | unchanged; the channel line above the field is step 4 | 4 |
| New chat (contact picker, channel pick, native SMS) | explicit channel choice with explanation | 4 |
| Settings (chat colours, link previews, status, schedule, SMS) | unchanged | 1 (no change) |
| «sta scrivendo», ticks, «Letto» | data feasibility checked in step 2/3 | 2, 3 |

### 682.2 Step 1 contract

- **Bubble groups.** Consecutive messages join one group when same sender (own messages: `mine`, whatever
  ghost MXID carried them), no day separator or bridge notice between, at most 5 minutes apart
  (`bubbleGroupPositions`, pure and tested). In a group the corners on the sender's side are 6 dp inside the
  run, 20 dp only on the first bubble; every bubble keeps the 6 dp tail at the bottom; the vertical gap
  drops from 8 dp to 2 dp inside a run. In a group chat the sender name moves to the first bubble and the
  sender photo (28 dp) to a left gutter on the last bubble; a 1:1 has no gutter. The time is shown on the
  last bubble of a run only; «modificato» and «da questo telefono» stay on every bubble they belong to.
  Reply quotes, reactions, menus and swipe-to-reply are untouched.
- **List rows.** A flat row on the screen background with a hairline divider inset to the text (was a
  bordered card per row); the selected row on the Fold pane keeps `s2`. The swipe trays lose the rounded
  clip. Name 16 sp, time of an unread chat in the accent colour and semibold.
- **Accessibility.** The row announces its channel, unread count and muted state; the muted bell and the
  photo bubble have a content description; strings in English and Italian.
- **Not done on purpose:** no new function; the large title and always-visible search of the mockup were
  already the current design; ticks and «Letto» are step 2.

### 682.3 Tests and what is verified

`BubbleGroupingTest` (first/last positions, other sender or side, long pause, day separator, bridge notice,
own ghost MXIDs); the existing `:app-messaggi` unit tests pass unchanged; Android parity screenshots of the
Messaggi list and conversation rendered before and after (changes are intentional: flat rows, grouped
bubbles). Other apps' parity is untouched (only `:app-messaggi` and the strings of `:core:messaggi` change).
