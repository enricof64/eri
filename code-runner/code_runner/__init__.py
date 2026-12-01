# SPDX-License-Identifier: AGPL-3.0-only
"""code-runner: the only component of ERI «Code» that holds Docker access.

It owns workspaces (git worktrees / new projects / direct folders under one
configured root), one sandbox container per running prompt, the engine pipe
(Pi `--mode rpc`), budgets, the loop guard and the GPU slot. It never decides
on its own about anything risky: approvals are forwarded to brain-assist.
"""
__version__ = "0.1.0"
