# Session-mode prompts (ERI Code, SPEC §25.16)

Prompts the runner sends to the agent in the `plan` and `task` session modes.
They are a compact translation of the OpenSpec workflow prompts
(`openspec init --tools pi` → `.pi/prompts/opsx-{propose,apply,verify,archive}.md`,
OpenSpec 1.14.1, https://github.com/Fission-AI/OpenSpec, MIT licence) for a
runner-driven flow: the runner creates the change, keeps the agent read-only
while it plans, feeds the tasks one by one, ticks them off, runs the checks and
archives. The agent never runs `openspec init`, `new change` or `archive`.

Placeholders use `string.Template` syntax (`$change`, `$task`, …).
