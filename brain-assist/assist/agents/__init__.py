# SPDX-License-Identifier: AGPL-3.0-only
"""Custom agents (SPEC §17): presets of ERI with their own instructions,
model, tool allowlist, reference documents and starter prompts."""
from . import service  # noqa: F401
from .routes import router  # noqa: F401
from .service import (RESUME_TOOLS_NOTE, AgentTurn, feeds_memory, for_turn, knowledge_block,  # noqa: F401
                      turn_block)
