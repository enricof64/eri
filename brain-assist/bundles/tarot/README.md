# Optional bundle: Tarot agent (example)

An agent, a Tool sources template, tool sub-packs, routing words and eval cases for a
Tarot MCP server. The server itself is a separate project that is not part of this
repository. **None of this is in the image or loaded by default**; it is an example of a
bundle you can enable, copy or adapt.

| File | What it is | How to enable |
|---|---|---|
| `presets/eri-tarot.json` | the agent preset | add this directory to `AGENT_PRESETS_DIR` (a `:`-separated list; keep the image's `/app/presets` in it) |
| `mcp-template.json` | the Tool sources template (`eri-tarot`) | `MCP_EXTRA_TEMPLATES_FILE=/path/mcp-template.json` |
| `subpacks.json` | themed sub-packs of the server's tools | `TOOL_SUBPACKS_FILE=/path/subpacks.json` |
| `routing_cases.fragment.json` | roster line and a routing case | merge the `agents` and `cases` lists into a copy of `assist/agents/routing_cases.json` and run `python -m assist.agents.routing_eval <file>` |
| `eval/agent-packs-tarot.json` | live eval cases (SPEC section 745.6 shape) | run by path with the eval CLI |

The test suite switches the bundle on through the `tarot_bundle` fixture
(`tests/conftest.py`) and checks it in `tests/test_tarot_agent.py`.
