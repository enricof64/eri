# SPDX-License-Identifier: AGPL-3.0-only
"""`python -m assist.eval dump-prompt`: the REAL system prompt and tool schemas of a surface, for the model A/B.

`scripts/eval/run.py` compares models with a seven-line neutral system prompt and 16 invented tools. A model that wins
there can still fail in production, where it reads the whole `RULES` block, ~20 core tools, the abilities block and the
pack index. This writes what a turn of a fictional person really sends (audit E-1):

    system.txt   the system prompt (`prompt.system_prompt`, same variant/client/offered tools as a turn)
    tools.json   the OpenAI tool schemas of the tools that turn is offered
    meta.json    surface, counts, sha256 of both, a rough token estimate

Feed it to the A/B:  scripts/eval/run.py run --system-file DIR/system.txt --extra-tools-file DIR/tools.json ...

Nothing personal is written: the persona and the «sources indexed in the Brain» line come from the live Brain and are
replaced by nothing here, so the dump is the same on every install with the same configuration.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict

SURFACES = ("chat", "pill")
CLIENT = {"chat": "app", "pill": "assist"}


async def build(surface: str = "chat") -> Dict[str, Any]:
    from .. import integrations, prompt, tools
    from ..auth import Principal

    async def no_persona(_p: Any) -> str:
        return ""

    async def no_sources(_uid: str) -> list:
        return []
    real_persona, real_sources = prompt.persona_text, integrations.brain_sources
    prompt.persona_text, integrations.brain_sources = no_persona, no_sources
    try:
        p = Principal("eval-user", ("eval-user",), "eval", "eval-user")
        client = CLIENT[surface]
        offered = await prompt.default_offered(p, client)
        # tool packs depend on the server's configuration (TOOL_PACKS): the dump is the full, unpacked block
        system = await prompt.system_prompt(p, "assistant", clarify=True, client=client, offered=offered)
        names = prompt._order(offered)
        schemas = tools.schemas(names)
    finally:
        prompt.persona_text, integrations.brain_sources = real_persona, real_sources
    return {"system": system, "tools": schemas, "surface": surface, "client": client}


def write(out: str, surface: str = "chat") -> Dict[str, Any]:
    import asyncio
    got = asyncio.run(build(surface))
    d = Path(out)
    d.mkdir(parents=True, exist_ok=True)
    (d / "system.txt").write_text(got["system"], encoding="utf-8")
    blob = json.dumps(got["tools"], ensure_ascii=False, indent=1)
    (d / "tools.json").write_text(blob + "\n", encoding="utf-8")
    meta = {"surface": surface, "tools": len(got["tools"]), "system_chars": len(got["system"]),
            "tools_chars": len(blob),
            "approx_tokens": (len(got["system"]) + len(blob)) // 4,
            "system_sha256": hashlib.sha256(got["system"].encode()).hexdigest()[:16],
            "tools_sha256": hashlib.sha256(blob.encode()).hexdigest()[:16]}
    (d / "meta.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    return meta
