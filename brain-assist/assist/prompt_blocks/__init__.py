# SPDX-License-Identifier: AGPL-3.0-only
"""On-demand prompt blocks (issue #354): instructions ERI reads only when it
needs them, never in the base prompt.

A block is a STABLE text shipped with ERI (`prompt_blocks/<id>.md`): the same
bytes every time it is read, so the prompt cache can hold it. It reaches the
model as the RESULT of a tool call (`mostra_ui()` with no arguments returns
the OpenUI spec), appended after the conversation: the cached prefix (tools +
system prompt + history) never moves. Skills on request (`load_skill`, SPEC
§42) follow the same pattern with the person's own text.

After the turn a block stays WHOLE in the session history, at the place where
it was read (`keep_whole`), like a loaded skill: the next turn of the same
conversation finds it in the cached prefix instead of paying its prefill
again. Measured on the local driver (qwen38-27b, 2026-10-21): ~1.1 ms per
token of block appended (1.4k tokens 1.6 s, 3.2k tokens 3.6 s), ~0.2 s when
it is already in the cached prefix.
"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Optional

DIR = os.path.dirname(os.path.abspath(__file__))
HEAD = "[Istruzioni "            # first bytes of every block (see is_block)


@lru_cache(maxsize=16)
def text(block_id: str) -> str:
    """The block as the model reads it: a fixed header, then the file as
    shipped. Raises KeyError for an unknown id."""
    path = os.path.join(DIR, f"{block_id}.md")
    if "/" in block_id or not os.path.isfile(path):
        raise KeyError(block_id)
    with open(path, encoding="utf-8") as f:
        body = f.read().strip()
    return f"{HEAD}{block_id}]\n{body}"


def block_id(content: Optional[str]) -> Optional[str]:
    """The id of the block a tool result is, None when it is not one."""
    c = content or ""
    if not c.startswith(HEAD):
        return None
    end = c.find("]", len(HEAD))
    bid = c[len(HEAD):end] if end > 0 else ""
    try:
        return bid if bid and text(bid) == c else None
    except KeyError:
        return None


def is_block(content: Optional[str]) -> bool:
    return block_id(content) is not None
