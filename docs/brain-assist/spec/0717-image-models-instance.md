## 717. Image models in System > Instance and the paid cloud picker (2026-11-28, branch `feat/image-more`)

The image models were environment-only (`IMAGE_MODEL`, `IMAGE_MODELS`, `IMAGE_MODELS_PAID`). To enable a
cloud model without editing a compose file, they are now installation settings like the hourly limit.

### 717.1 Contract

- `brain_core.instance` fields `image_model` (one alias), `image_models` and `image_models_paid` (CSV of
  aliases), default empty, admin-only (not public). Validation: an alias is letters, digits and `. _ : / @ + -`
  (so a key pasted by mistake, with `=` or spaces, is refused); CSV is trimmed, de-duplicated, at most 600 chars.
- Rule as ever: environment > value saved in System → Instance > empty. `image_gen.default_model()`,
  `allowed_models()` and `is_paid()` read them through `instance.resolved()` (refreshed every 2 minutes). An
  existing installation that pins the environment behaves exactly as before; the seed copies those values to
  the dashboard, where they show as locked.
- `IMAGE_GEN` (the on/off) stays environment-only; so do the byte, timeout, format and URL-host limits.
- Dashboard: System → Instance → «Image generation» gets the three fields (en/it).
- Paid cloud: unchanged §711.2/§712.1 flow (draft + Yes card; the «yes» is a normal message, so the same
  on web, desktop and phones). `docs/operate/image-generation(.it).md` says exactly what to set, with the
  LiteLLM alias (`mode: image_generation`, `max_budget` as the hard stop for an alias ERI does not price).

### 717.2 Tests and what is verified

`packages/brain_core/test_instance.py` (validation, precedence), `brain-assist/tests/test_image_gen.py`
(saved values feed the picker, paid flag, environment wins), `mem0-dashboard/tests/istanza.test.mjs`.
Not verified: a real cloud image provider (none is configured on the server; nothing was enabled).
