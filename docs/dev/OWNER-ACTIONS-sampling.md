# Owner actions after per-model sampling (SPEC §842)

The PR changes no host. These steps are yours.

1. **llama-swap `--temp` of Qwen3.8 ThinkingCap.** Production has `--temp 1.0` on the `qwen38-27b` entry. brain-assist now
   sends the temperature explicitly (0.8 thinking, 0.6 not, from the model's sampling record), so `--temp` is only a fallback
   for callers that go around brain-assist (direct LiteLLM jobs). Set it to the same value the record says for the mode those
   callers use: **0.8** for the driver. Edit `/mnt/user/appdata/llama-swap/config.yaml` (back it up first), then let
   llama-swap reload the model. The same for any other model whose `--temp` should match its record.
2. **Look at the records.** Settings > Models, «Sampling»: check the vendor figures next to ours for each local model (the
   Qwen3.8 and Qwen4 figures 1.0 / 0.7 are the ones given for this work; other families have none until you add them to
   `model_sampling.VENDOR_FAMILIES`) and the range (0.2 to 1.2).
3. **API models.** Check once that the adjustable flag matches what you know of each provider and model (a new reasoning
   model that ignores the temperature must show «not adjustable»; the list is `model_sampling.CLOUD_RULES`).
4. **Release.** The Style slider needs the new Android/iOS builds; until then those apps keep working (they never send a
   style, the server uses the chat's or the project's stop).
5. **Qwen4 driver** (`OWNER-ACTIONS-llm.md` item 5): the hard-coded 0.6/0.95 for local thinking models is still the base of
   `top_p`; the temperature is now the model's record. Put the Qwen4 vendor `top_p`/`top_k` in Settings > Models > surface
   sampling if they differ.
