## 736. ERI Code uses ERI Chat's model picker (2026-11-29, branch `feat/code-model-picker`)

ERI Code (Android and iOS, the shared `core/chatui`) uses the model picker and the effort logic of ERI Chat (§722, §724). One
control, two places; nothing about ERI Code's rules changes (mode, planner, advisor, costs, paid confirmation, «only between prompts»).

### 736.1 Contract

- **Composer of a session**: the chip «<model> · tag» (`ModelSelector`) opens `ModelPickerSheet` (groups «Local and phone» /
  «Cloud API» with the first three plus the selected one / «More models», description §723, price, check, «Effort» row and its
  levels screen). Android: `CodeModelChips` in the shared composer's `leadingChips`; iOS: `CodeChips`. Both go through
  `ModelPickerControl`. No «Reasoning · X» pill any more; the chip shows the amber dot and the level only when the level in force
  is not the recommended one (`CodeEffort.marked` = `isCustomEffort`).
- **Effort of ERI Code** (`CodeModelChoice.effort`): the options of the model, the option in force (the choice if the model
  offers it, else its `start_reasoning`: ERI Code's own rule, unchanged) and the recommended level = ERI Chat's rule
  (`ChatModels.recommended`: the model's default level, else its start option). `start_reasoning` is the person's own default
  (`default_option`: their chat preference, else the model's default), so the mark shows from the first message only for a person
  whose default differs from the model's: the same case ERI Chat marks, since its option comes from the same preference.
- **New session (Android)**: «Model» and «Planner» are the same chip and picker (planner: its own list, a «No planner» row at the
  top instead of «Automatic»; its «Effort» row for the planner's reasoning). The old list of rows and the «Reasoning level» chip are gone.
- **Texts**: a session's model reads «Qwen 3.8 27B · High» (header, lists, settings summary, the «Model: …» step), the picker's
  «Effort» words (`effortName`), not «… · Reasoning · High».
- **Unchanged on purpose**: the permission-mode chip, the advisor chip with its own menu (an «off» is a choice there, §193), the
  paid confirmation dialog, the Agents editor's model chips (`ModelRow` stays for those two menus).
- **Differences from ERI Chat's picker, on purpose**: no «Automatic»/default row and no phone model (a session always has a
  model; the group still reads «Local and phone»); an unavailable model is listed dimmed and says why instead of its description
  (`explainUnavailable`, Code only: ERI Chat's rows do not change); the planner's list has a «No planner» row at the top of the
  local group; the vendor name and the work-space-key marker the old rows showed are gone (the picker shows description and price).
  The note under the API group says the confirmation is asked «the first time … in a chat»: ERI Code asks at every switch to a paid
  model (§125), unchanged.
- **No model choice** in the «New project» flows (Android and iOS): nothing to change there.
- §724's last bullet (ERI Code keeps `ReasoningChip` / `ModelRow`) is superseded by this section.

### 736.2 Tests and what is verified

`CodeModelPickerTest` (groups and effort with ERI Code's rows: variants folded, roles, unavailable, the mark, no effort row for a
model without reasoning), `ModelPickerTest` (§722). Android before/after screenshots of ERI Chat and ERI Code states; klib iOS on
Linux. Not verified: the iOS screens (no Mac available).
