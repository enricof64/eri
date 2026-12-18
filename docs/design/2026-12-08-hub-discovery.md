# Hub discovery (SPEC §852)

Status: **phase 1 specified in SPEC §852** (`docs/brain-assist/spec/0852-hub-discovery.md`); later phases are design only.

**Problem.** The Hub has (soon) hundreds of skills and agent presets, many from third parties. A person who asks for something hard does not know a
ready-made skill or agent exists, and browsing the Hub tab is a separate trip. The idea: ERI knows the Hub exists, looks when the task is complex,
says "there is a skill for this, want it?" and installs it on one tap.

## What phase 1 does

```
person asks something hard
  → ERI loads the `skills` pack (its index line says the Hub exists), calls hub_search("kotlin pull request review")
  → local cached index, keyword match, 8 lines of third-party text inside a delimited data block
  → hub_describe(id) when one fits (licence, files, scripts, tools that write)
  → ERI tells the person in one sentence; if they want it: hub_propose_install(id, why)
  → an approval card (frozen payload) → Approve → the shop's own install → ERI can use it by name (load_skill)
```

Nothing is added to the prompt except one clause in the pack index line (the pack index is in the system prompt in pack mode); the three tools
sit at the tail of the declared block and inside the `skills` pack, so the cached prefix does not move.

## Decisions

| Question | Choice | Why |
|---|---|---|
| Where does the catalogue live? | A compact JSON file next to the stores, refreshed once a day | 400+ items = tens of KB; offline works; no per-turn network |
| How is it searched? | Keywords (id/name/tags ≫ description), English | Instant, offline, no model. Embeddings are phase 2 (the catalogue is short lines; measure recall first) |
| Who installs? | Only the person, on a card | A hub text must not be able to cause an install: the model has no approving tool, the payload is frozen and hashed |
| Skill mode on install | `catalog` | Costs nothing; never enters a prompt by itself; the person can promote it |
| Scripts | Always OFF | SPEC §184: Chat never sees scripts; ERI Code / QuERI only after the person confirms in Studio |
| Agents | Card only for read-only presets | A preset that writes needs its tools ticked one by one (§42.12); that is Studio's job |
| Setting | Default ON for search/suggest, per person, off switch | Suggesting costs nothing and installs nothing |

## Threat model

Hub content is written by strangers. Risks and answers:
1. **Prompt injection in a description or body** → cleaned, shortened, wrapped as data, the tools' instructions outside the block, no tool in the
   chain installs; the worst case is a bad suggestion that the person can ignore.
2. **Swap after review** → the card freezes sha256 (text), files digest and commit; a changed text is refused at install.
3. **Scripts** → off by default and always off from this path.
4. **Spam of cards** → hourly cap per person plus the approval limits (duplicates, recently refused).
5. **Privacy** → the catalogue is public data; the query goes nowhere (local search). The install fetches from the operator's configured hubs only.

## Agent presets

Same path, narrower gate: only presets whose computed permissions hold no writing tool and no «any tool» entry are offered by a card, installed
with their read-only tools ticked. A preset that writes (or needs a connector the person has not set up) is described, and the person is sent to
Studio → Models and presets → Hub, which already shows the full permission review.

## Phase 2

- Embedding re-rank (bge-m3 through LiteLLM, cached vectors per item) once recall on real queries is measured.
- ERI Code and QuERI: they already have `GET /v1/hub/discover`; they need a card in their own UI and the confirmation of scripts there.
- Native apps' card (web first, as §157).
- Hub-side hints: a `use_when` line in `meta.json` for better matches; "most installed" ranking.
- Suggest proactively from the conversation (today ERI searches only when a task looks hard; no background scanning).
- Done in phase 1 because the official hub grew (381 skills, 76 agents, ~900 KB): the index size cap is its own setting (1.9 MB; the
  128 KB of a SKILL.md would have refused it), the 50-agent limit became `HUB_AGENTS_MAX` (200), and the daily refresh is conditional (commit
  or ETag), so an unchanged index costs one small request. Search results stay ≤ 8 short lines.
- Watch: the index will pass 2 MB some day; then it must be split or paged on the hub side (`tools.web.fetch` cuts at 2 MB).
