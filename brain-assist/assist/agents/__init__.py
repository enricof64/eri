"""Custom agents (SPEC §17): presets of ERI with their own instructions,
model, tool allowlist, reference documents and starter prompts."""
from . import service  # noqa: F401
from .routes import router  # noqa: F401
from .service import AgentTurn, feeds_memory, for_turn, knowledge_block, turn_block  # noqa: F401
