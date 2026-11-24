## 441. ERI Chat mobile: a visible «Second opinion» pill (2026-11-23, branch `feat/mobile-second-opinion`)

The second opinion (SPEC §193.2; iOS §391) existed on Android and iOS only as the last section of the composer's model menu, so it was hard
to find. The web has a separate «Secondo parere» select next to the model chip; mobile now has the same, as a pill.
**No server change** (`POST …/conversations/{id}/second-opinion`).

### 441.1 Contract

- **Pill.** «Second opinion» / «Secondo parere» with a lightbulb, in the composer's chip row next to the model chip, same style as the
  other chips (shared `Chip` in `:core:chatui` `ComposerControls`, used by iOS; `ChatChip` in `:app-chat` `Composer.kt` on Android). Tapping
  opens a menu of the paid, available API models (name, location tag, price). The menu section in the model menu stays.
- **Same rules as before.** A tap asks the paid confirmation (the paid-turn dialog), then one call; the answer joins the chat labelled with its
  model; the chat's own model is not changed. The server keeps enforcing model access and budgets (`models.budget_exceeded`).
- **Hidden** when: no paid available model, nothing stored yet / no message, a turn is running (pill disabled), offline or local chat, and now
  also a **read-only** chat (shared with the person), as on the web. Shared code: `ChatController.secondOpinionModels()` checks `readOnly`.
  Android: `ConversationPane` also requires at least one message and a writable chat (the server would answer 409 `advisor.empty`).
- Strings `second_opinion_chip` (en/it) in `extras_strings.xml` and `strings_code_p3.xml`.

### 441.2 Tests and what is verified

- `ChatExtrasControllerTest.noSecondOpinionInAReadOnlyChat` plus the existing second-opinion tests (`:core:chatui` JVM tests).
- **Not verified:** the pill on screen on Android and iOS (no device or Mac here); iOS code is shared Compose and only compiled for review.
