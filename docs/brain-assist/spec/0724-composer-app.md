## 724. The composer, reordered, in the app (2026-11-28; the web part is §722, the registry description §723)

ERI Chat on Android and iOS (the shared `core/chatui`). Same rules as §722.1.

- **+ menu** (`Composer.kt`): the attachments and «Link folder», then Generate image (§712), Deep Search (check when on) and
  Second opinion (opens the «Second opinion from» list). Not offered: in image mode, offline, with no available API model or no
  conversation with messages, in the temporary chat (the pane passes no second opinion / Deep Search there, §713).
- **Pills** under the field: the model chip, and the removable ones while on: Deep Search ✕, Second opinion «<model>» ✕ (tap the
  name to change the model), Image ✕ + the image model. No permanent Deep Search, Second opinion or «Reasoning · X» pill.
- **Second opinion armed**: send runs it (same paid confirmation as before; the field's text is not used). Arming turns off
  Deep Search and image mode, and the reverse.
- **Model chip + Effort**: the chip shows name, tag and, only when the reasoning level in force differs from the recommended one
  (`ThinkingUi.recommended`: the default level, else the start option), an amber dot with the level. The level itself is the
  «Effort» row of the picker (value, «Recommended») and its levels screen.
- **Picker** (`ModelPickerSheet.kt`): a bottom sheet (full width on a phone, 640 dp at most on a wide screen) with title and ✕;
  groups «Local and phone» and «Cloud API» (first three plus the selected one), «More models» closed; each row = name, tag,
  `description` (§723), price, check.
- *(Superseded by §736: ERI Code now uses this picker.)* ERI Code keeps `ReasoningChip`, `ModelRow` and the iOS `Chip`/`ModelRow` in `chatui/composer/ComposerControls.kt` (used by its
  composer chips): not touched.
