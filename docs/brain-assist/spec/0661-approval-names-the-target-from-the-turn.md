## 661. An approval names its target from the turn's own search (2026-11-26, branch `fix-approval-preview-target`)

Follow-up of §394/§395: an approval for `media.aggiungi_film {tmdb_id, cerca_subito}` said «Bersaglio non indicato dall'anteprima, controlla i parametri: …». The tool is a one-step write with only opaque arguments, so the person approved a number without knowing the film.

### 661.1 Contract

- **Source.** `action_text.resolve_target(args, messages)`: the target is read ONLY from a structured (JSON) tool result of the same turn (`role: tool`, the last 12; the `<dati_esterni>` wrapper is peeled off) that contains an object with the SAME id key and the SAME value as the argument (`tmdb_id: 603`) and a `titolo`/`title`/`nome`/`name` (plus `anno`/`year`): `cerca_film`, `cerca_da_richiedere`. Prose, assistant messages and the model never name a target; no id found, or two different names for the same id, means no name and the §394 marker stays.
- **Effect.** The resolved name is added to the arguments the *sentence* is built from (`titolo: Matrix (1999)`): the model prompt and the deterministic fallback both see it, the grounding check accepts it, and the opaque marker is not applied. The frozen parameters of the request, the card, the fingerprint and the policy input are untouched: nothing becomes automatic and the approval is not bypassed.
- **Not done.** No call to the media-agent from brain-assist (it has no preview endpoint for `aggiungi_film`, and a lookup would add a hidden tool call before the approval): when the search is not in the turn, the marker stays.

### 661.2 Tests and what is verified

`tests/test_approval_grounding.py`: named from a wrapped and from a bare result, with and without the model, marker kept without a matching result, prose and assistant text never used, ambiguous id left unnamed, arguments unchanged. Not verified: a real `aggiungi_film` approval on the phone.
