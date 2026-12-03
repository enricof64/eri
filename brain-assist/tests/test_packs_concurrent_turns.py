# SPDX-License-Identifier: AGPL-3.0-only
"""V2-M2 (external audit): the server packs and tools of a turn were module-level dicts written by
`available()`/`split()` on every turn, so two concurrent turns offered different subsets of the SAME MCP server
(two people, or two agents with different allowlists) overwrote each other's index lines and tool schemas.
The state now lives with the turn's `avail`. Fictional servers only."""
import asyncio

from assist.tools import ServerTool, packs


def _t(name, desc="Does it"):
    async def handler(ctx, args):
        return name
    return ServerTool(name, f"[Notes box] {desc}", {"type": "object", "properties": {"q": {"type": "string"}}},
                      handler, source="mcp:x", ability="tools of «Notes box»", read_only=True)


A_TOOLS = [_t("mcp__notes__alpha_list", "alpha tool"), _t("mcp__notes__alpha_get", "alpha get")]
B_TOOLS = [_t("mcp__notes__beta_secret", "beta tool only bob may use")]


def test_interleaved_turns_keep_their_own_server_tools():
    avail_a = packs.available([], A_TOOLS)           # turn A starts
    avail_b = packs.available([], B_TOOLS)           # turn B starts before A has finished
    idx_a = packs.index_block(avail_a, "dispatch")
    assert "alpha_list" in idx_a and "beta_secret" not in idx_a
    assert "beta_secret" in packs.index_block(avail_b, "dispatch")
    txt_a = packs.text(["mcp-notes"], avail_a)
    assert "alpha_get" in txt_a and "beta_secret" not in txt_a
    # a tool outside this turn's subset is unknown to it, even though another turn offered it
    assert packs.tool("mcp__notes__beta_secret", avail_a) is None
    assert packs.tool("mcp__notes__alpha_list", avail_a) is A_TOOLS[0]
    pk = packs.TurnPacks("dispatch", avail_a)
    name, _args, err = pk.resolve({"name": "mcp__notes__beta_secret", "args": {}})
    assert err and "unknown tool" in err


def test_split_subpacks_are_per_turn_too(monkeypatch):
    monkeypatch.setenv("TOOL_SUBPACKS", "1")
    a = packs.split(packs.available([], A_TOOLS))
    b = packs.split(packs.available([], B_TOOLS))
    for av, other in ((a, "beta_secret"), (b, "alpha_list")):
        assert other not in packs.index_block(av, "dispatch")


def test_many_concurrent_turns_never_see_each_other():
    async def turn(i):
        mine = [_t(f"mcp__notes__only_{i}_{k}") for k in range(3)]
        avail = packs.available([], mine)
        await asyncio.sleep(0.001 * (i % 3))                     # let the others run in between
        idx = packs.index_block(avail, "dispatch")
        return all(f"only_{i}_{k}" in idx for k in range(3)) and all(
            f"only_{j}_" not in idx for j in range(20) if j != i)
    async def go():
        return await asyncio.gather(*(turn(i) for i in range(20)))
    assert all(asyncio.run(go()))
