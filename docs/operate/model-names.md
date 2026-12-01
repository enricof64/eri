# Model names: nicknames, not weights

Model aliases in LiteLLM are **role nicknames**. The owner decides which model sits behind each one, and the
weights (Qwen, ThinkingCap, heretic, ...) never appear in a name, so swapping a model never renames anything.

| Prefix | Meaning | Examples |
|---|---|---|
| `local` / `local-<role>` | A model that comes **directly** from llama-swap / the LLM, no Brain | `local` (everyday), `local-nothink`, `local-keyboard`, `local-uncensored`, `local-image` |
| `eri-*` | **Reserved** for API models that point at the Brain (the brain-assist harness, with the Brain's knowledge; also callable from external services) | `eri` |

A new direct model is `local` or `local-<role>` (lowercase letters, digits, dashes). brain-assist refuses
`eri-*` for a direct model and only warns when a nickname contains a weight name.

## Where the mapping is edited

Settings > Models > Local models (web, owner only). For every nickname the page shows the llama-swap model
behind it (a select of the models llama-swap reports on `/v1/models`) and the thinking defaults that belong to
the nickname itself (`local-nothink` = `enable_thinking: false`, a `reasoning_effort`). Saving a change calls
LiteLLM's `PATCH /model/{id}/update` (a new nickname: `POST /model/new`, copying the connection of an existing
local one), so it is live with no restart. Needs `LITELLM_ADMIN_KEY` and LiteLLM running with
`STORE_MODEL_IN_DB`. Without the database, edit `litellm/config.yaml` and restart LiteLLM.

## Legacy names, to migrate later (not touched yet)

These still point at the Qwen 3.8 everyday model and the `locale-1*` thinking aliases. They keep working;
moving consumers to `local*` is a separate migration, one consumer at a time.

`eri-nothink`, `eri-high`, `eri-medium`, `eri-low`, `eri-neutro`, `eri-veloce`, `eri-tastiera`, `locale-1-nothink`,
`locale-1-low`, `locale-1-medium`, `locale-1-high`, and the older `jarvis*` aliases.
