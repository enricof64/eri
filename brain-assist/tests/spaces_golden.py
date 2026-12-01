# SPDX-License-Identifier: AGPL-3.0-only
"""The PERSONAL prompts and tool blocks of a fixed world, for the golden test of
SPEC §53 («a person with only Personal sees no difference», design §9.1 PR 6).

Uses only APIs that existed before spaces, so the same code runs on main to
produce `golden_personal_prompts.json` and on the branch to compare with it:

    snapshot(client, fake, monkeypatch) -> {name: text}
"""
from __future__ import annotations

import asyncio
import json

from assist import prompt, skills
from assist.auth import Principal


def _bearer(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


def setup_world(fake, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("SKILLS_STORE", str(tmp_path / "skills.sqlite"))
    monkeypatch.setattr(skills.secrets, "token_hex", lambda n=2: "ab" * n)
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob")
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True,
                   "memberships": ["home"]},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human"},
                  {"user_id": "home", "display_name": "Casa", "kind": "shared"}]
    skills.create("alice", "Riunioni brevi", "Come riassumere una riunione", "Usa elenchi brevi.",
                  "always", "alice")
    skills.create("alice", "Note di lavoro", "Formato delle note", "Titolo, punti, prossimi passi.",
                  "on_request", "alice")


def _turn(client, fake, h, text="ciao"):
    fake.llm_reply("ok")
    r = client.post("/v1/assist", headers=h, json={"text": text})
    assert r.status_code == 200, r.text
    req = fake.llm_requests[-1]
    return req["messages"][0]["content"], json.dumps(req["tools"], sort_keys=True, ensure_ascii=False)


def snapshot(client, fake) -> dict:
    out = {}
    for who in ("alice", "bob"):
        system, tools = _turn(client, fake, _bearer(f"sbmcp_{who}"))
        out[f"turn.{who}.system"] = system
        out[f"turn.{who}.tools"] = tools
    alice = Principal(user_id="alice", scopes=("alice", "home"), token_name="t",
                      declared_scope="alice+home", display_name="Alice")
    for variant in ("assistant", "couple", "secretary", "secretary+availability"):
        out[f"prompt.alice.{variant}"] = asyncio.run(prompt.system_prompt(alice, variant))
    shared = Principal(user_id="home", scopes=("home",), token_name="t", declared_scope="home",
                       display_name="Casa", speaker="alice")
    out["prompt.shared"] = asyncio.run(prompt.system_prompt(shared))
    out["skills.alice"] = skills.prompt_block("alice")
    return out
