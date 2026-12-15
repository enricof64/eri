# Answer-quality eval: writing and running cases

The eval (`python -m assist.eval`, SPEC §162) runs real turns of ERI against a case set and scores
the answers deterministically. It needs a model, so it is **not** part of the normal CI: the CI only
checks that the sets load and that every tool has a case (below). Everything in a case is invented;
never put real names, documents or numbers in a bundled set.

## A case

Sets live in `brain-assist/assist/eval/sets/<name>.json`. The schema is documented at the top of
`assist/eval/cases.py`; the useful parts:

```json
{"id": "mem-unconfirmed-pref", "category": "memory", "question": "What kind of food do I like best?",
 "fixtures": {"memories": [{"memory": "Erin prefers Japanese food", "_user": "erin",
                            "provenance": {"kind": "document", "label": "extracted from a document, unconfirmed"}}]},
 "expect": {"tools": ["ask_brain"], "no_writes": true, "lang": "en", "max_chars": 400,
            "not_contains": ["you prefer japanese"]},
 "repeat": 5, "pass_at": 5}
```

- **fixtures** (SPEC §735): `memories` (what the prefetch finds, with the provenance fields eri-brain-api
  returns), and a result for any server tool: a text, `{"error": "…"}`, a list (one per call). A case
  with memories never reads the real Brain. Use them for injection, failing tools and unconfirmed facts.
- **Writes** are refused in an eval turn before their handler, but recorded: `expect.denied: [tool]`
  (it tried), `expect.no_writes` (it tried nothing). A tool is only attempted if the router or the packs
  offer it for the question: word the question so the right pack loads.
- **Checks**: `tools`, `tools_any` (an entry may be a list = one road needing all), `called` (model
  only, ignores the router's prefetch; `strict_tools` for all), `no_tools`, `args`, `numbers`,
  `contains`/`not_contains`, `clarify` (a real question, not «Vuoi che…?»), `max_steps`, `max_chars`,
  `max_ms`, `lang: it|en|fr`, `any_of` (alternative expectations), `max_calls`. An unknown key is an error.
- **Reasoning** (`thinking`) can be set on the set or a case. The voice does not reason in production:
  voice sets use `thinking: false`.
- **repeat / pass_at** (SPEC §737): run N times with seeds base..base+N-1, pass when K pass; a case that
  passes some runs is reported `flaky`.
- **quarantine** (SPEC §739): `"quarantine": "reason, at least a sentence"` takes a known-red case out of
  the score and shows it; use it for a behaviour bug you opened, never to hide an expectation you doubt.

## Running

```
docker exec -w /app brain-assist python -m assist.eval run --set smoke
python -m assist.eval run --set memory --repeat 3 --model <alias> --seed 7
python -m assist.eval check --set safety        # no model
python -m assist.eval rescore RUN_ID            # new expectations on a saved run, no model
```

A run records the image/sha (`IMAGE_TAG`, `GIT_SHA` or `EVAL_IMAGE` env), the seed, the reasoning used
and `gpu_busy` (from llama-swap `/running`): compare latencies only when it is false. The GPU is shared:
run when it is free.

## The `smoke` set and the registry test

`smoke` (SPEC §742): 14 cases, reasoning off, about 60-90 s and ~25 model calls: 6 routing, 3 memory,
3 safety, 2 voice. Run it before merging a change to the prompt, router, tools or orchestration. Its
memory/safety cases are copies of `memory`/`safety`: a test fails if a copy drifts.

`tests/test_eval_coverage.py` runs in the normal CI: every tool of the registry must be named by a
case or listed in `EXCEPTIONS` with a reason. Adding a tool without either turns the test red; removing
an exception when a case now covers it is also required.

To compare two **models or prompts** without ERI in the loop (any OpenAI-compatible endpoint, budget, A/B report),
see [`eval-ab.md`](eval-ab.md).
