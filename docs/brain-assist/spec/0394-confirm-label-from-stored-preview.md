## 394. A confirm step's label comes only from its stored preview (2026-11-18, branch `fix/preview-label-fidelity`)

Incident (2026-11-18): the agent «ERI media» asked to delete a Jellyfin collection. The approval card said «Cancella The Lord of the
Rings: The Return of the King dalla libreria.» but the confirm step deleted a different film from Radarr. Two causes, both in
`mcp_client`: (1) the preview's token key was `codice_conferma`, which did not match `approvals.SECRET_KEY_RX` (it ends in «conferma»),
so the preview was never stored and the confirm step was labelled by the LLM fallback (`action_text.summarize`, from the conversation);
(2) even a stored preview ignored a title nested in a sub-dict (`verra_cancellato.titolo`).

### 394.1 Rule

- A confirm step whose token matches a stored preview is labelled **only** from that preview's stored fields
  (`action_text.from_preview`). Never from the model's wording, the conversation, or `action_text.summarize`.
  `approvals` `outcome_title` and `summary` are built from the same label, so card, push and outcome say the same thing.
- `_remember_preview` reads the to-confirm / effect / label field families from the flat payload first (priority), then from every
  nested dict (any key, one level, scalars only), first non-empty value wins.
- A preview with no usable to-confirm/label does **not** get an invented title: the label is the marker `approval_unnamed`
  («the preview did not name the target, check the parameters») plus the generic tool label plus the frozen preview parameters.
- `SECRET_KEY_RX` also matches the compounds `codice_conferma`, `confirmation_code`, `token_confirm`, `conferma_codice`
  (never a bare `confirm` flag), so such previews are stored and their value is hidden from the card.

### 394.2 Compatibility and tests

Additive: no wire change; only the label text of previews that previously had none, and a new text `approval_unnamed` (en/it/fr in
`mcp_client/texts.py`). Tests: `tests/test_approval_labels.py` (nested title, flat priority, unnamed marker, summarize never called,
token key). Not verified: a live Jellyfin/Radarr two-step flow on the server.
