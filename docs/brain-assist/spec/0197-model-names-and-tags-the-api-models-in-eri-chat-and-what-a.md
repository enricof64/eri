## 197. Model names and tags, the API models in ERI Chat, and what a chat spends (2026-11-15, branch `feat/model-chips-cost`)

Owner requests after adding an OpenRouter key.

- **The model's own name.** `model_registry.display_name` no longer appends «- locale» / «- API» (§191.2) and strips an
  aggregator's company prefix from an API model («Google: Gemini 4 Hydrogen» → «Gemini 4 Hydrogen»; also the picker's catalog
  rows of §194). Where a model runs is a coloured tag the clients draw next to the name: **API** (lilac), **locale** on the owner's
  server (blue), **telefono** on the device (green) — in the model pickers of ERI Chat and ERI Code on the web and on the phone.
  The yellow «a pagamento» badge / select is gone from them. Native selects that remain (forms, the advisor and second-opinion
  lists) still read «Name - API» through `pickerText`.
- **Web.** `js/chat/model-menu.js`: a small listbox (a native select cannot draw a tag): a button with the current model and its tag,
  a popup with every entry; a pick is a bubbling `mmenu-pick` event. Used by the chat composer and ERI Code's model chip.
- **The API models were missing in ERI Chat.** The list of the registry was fetched once per page and kept: a key (or its models)
  added meanwhile showed in ERI Code, which asks every time, not in ERI Chat. The web now asks again when the tab is shown and
  when the lists refresh, and forgets it when the space changes; the phone asks again when the app comes back to the foreground.
- **What a chat spends.** The conversation's spend on API models — as the main model, a second opinion or (ERI Code) an advisor —
  shows beside the context ring and in its popup («spesa ≈ 0,04 $»): web chat (`GET /v1/models/paid/usage?ref=`, loaded when a
  conversation opens and after a turn or a second opinion), web and phone ERI Code (the session's cost), phone chat (popup; the
  inline total was already there).
- Tests: `test_models_unified.py` (names), `model-menu.test.mjs`, `ProximityRoutingTest`… (unchanged), Android CI.
- **The same menu everywhere a model is picked.** The web's new-session form (executor, planner), the ERI Code advisor and the
  chat's «Secondo parere» use the tag menu too (`menuHtml` options may have no `location` — a «none» / «off» entry — a `button`
  text of their own, a `placeholder` for an action menu, `down` to open below); the phone's new-session rows show the coloured tag
  instead of «Name - API» and the yellow badge. No native select with model names is left in ERI Chat / ERI Code.
- **Agents and settings too.** The agent builder's model (web «Studio Agenti», phone «Agenti»), and the chat's default model in
  the settings (web, phone) use the same tag menu: the model's own name and API / locale. The menu can stand in for a form field
  (`inputName` → a hidden input read with FormData, `inputPref` → a hidden `data-pref` field that fires `change`), and it
  updates itself on a pick (`setCurrent`). The catalogue rows of `GET /v1/agents/tools` already carried `paid` / `cloud`
  (the registry rows): `AgentModel` on the phone reads them. No native select with model names is left anywhere.

