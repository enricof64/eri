# agentmemory (retired)

agentmemory (Rohit Ghumare, Apache-2.0, on the iii engine, Elastic-2.0) was the memory of the coding agents
until 2026-12-01. It was a side dependency: never published as an image (its engine's licence forbids
offering it as a service), built locally, reached through `agentmemory-gateway`.

It is **retired**. Coding sessions of any CLI are now captured by ERI itself: `eri-capture`
(`integrations/eri-capture/`) and the `/v1/capture/*` routes of eri-brain-api, stored in the Second Brain and
searched with the tools that already exist. Design, contract and the retirement checklist: SPEC §810.
The old data can be imported once with `scripts/agentmemory-migrate.py` (read-only on the source,
dry run by default).

What was removed from this repository: the `agentmemory/` build, the `agentmemory-gateway` service
and its image, the dashboard's AgentMem tab and its nginx route, and the health probe. Left on purpose,
inert without configuration: `CODE_AGENTMEMORY_URL` in ERI Code (a fallback for lessons) and the
`agentmemory` client name in the agent-token form.
