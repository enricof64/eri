## 723. A one-line description on the chat registry rows (2026-11-28; the composer reorder, §722, reads it)

The web part and the app part follow in their own PRs; this one is the server's: the chat registry
(`GET /v1/models/registry?use=chat`) rows may carry `description: {it?, en?}`, one line (at most 120 characters) for the model
picker.

- A registry file model may set `description` (a string, or `{"it": ..., "en": ...}`): it always wins.
- Without one, a model whose NAME says what kind it is gets a short sentence about the kind and nothing more (`Opus`, `Sonnet`,
  `Haiku`: the Claude tiers; `Flash`, `FlashX`, `Mini`, `Lite`: a fast and cheap tier; `Max`, `Prime`, `Pro`: the flagship tier).
  A name that says nothing (`Gemini 4 Hydrogen`) gets no description: the picker then shows tag and price only.
- No capability, score or price is ever stated by a description: those come from the registry's own fields.
- Code: `brain-assist/assist/model_blurbs.py`, `model_registry.visible`.
