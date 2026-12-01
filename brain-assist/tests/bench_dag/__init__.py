# SPDX-License-Identifier: AGPL-3.0-only
"""Benchmark of long multi-step tasks, three arms (docs/design/2026-11-15-local-dag-planning.md, section 4).

Synthetic tasks over FAKE tools (an in-memory world, no service, no real data), scored by a
deterministic oracle on the final state of the world. `tasks.py` = the tasks, `world.py` = the
fake tools, `arms.py` + `run.py` = the runner (needs a model endpoint; the unit tests do not)."""
