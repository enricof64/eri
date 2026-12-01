# SPDX-License-Identifier: AGPL-3.0-only
"""The sandbox `docker run` argv: hardening, network, mounts."""
from code_runner import config, sandbox
from code_runner.engine import PiEngine
from code_runner.workspace import Workspace


def _ws(env, mode="worktree"):
    root = str(env["root"])
    if mode == "worktree":
        return Workspace(mode="worktree", path=f"{root}/wt-code-repo-aaaa", sid="a" * 32,
                         repo=f"{root}/repo", branch="eri/code/x", base="abc",
                         admin_dir=f"{root}/repo/.git/worktrees/wt-code-repo-aaaa")
    return Workspace(mode=mode, path=f"{root}/proj", sid="a" * 32)


def _pairs(argv, flag):
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag]


def test_engine_argv_hardening(env):
    s = config.settings()
    argv = sandbox.engine_argv(s, _ws(env), "a" * 32, 1, f"{env['state']}/sessions/x/agent",
                               PiEngine.command("eri-nothink", "a" * 32))
    assert argv[:4] == ["docker", "run", "-i", "--rm"]
    for flag in ("--cap-drop", "--security-opt", "--read-only", "--pids-limit"):
        assert flag in argv
    assert _pairs(argv, "--cap-drop") == ["ALL"]
    assert _pairs(argv, "--security-opt") == ["no-new-privileges"]
    assert _pairs(argv, "--memory") == _pairs(argv, "--memory-swap")       # no swap
    assert _pairs(argv, "--network") == ["code-sandbox"]
    assert _pairs(argv, "--user") == [f"{s.file_uid}:{s.file_gid}"]
    assert "--privileged" not in argv and "--network=host" not in argv
    vols = _pairs(argv, "-v")
    root = str(env["root"])
    assert vols == ["/host/projects/wt-code-repo-aaaa:/work:rw",
                    f"/host/projects/repo/.git:{root}/repo/.git:ro",
                    f"/host/projects/repo/.git/worktrees/wt-code-repo-aaaa:"
                    f"{root}/repo/.git/worktrees/wt-code-repo-aaaa:rw",
                    "/host/state/sessions/x/agent:/home/agent/.pi/agent:rw"]
    assert not any("docker.sock" in v for v in vols)
    envs = _pairs(argv, "-e")
    assert not any("KEY" in e and "GIT_CONFIG_KEY" not in e for e in envs)  # no credentials in env
    i = argv.index("code-sandbox:test")
    assert argv[i + 1:i + 4] == ["pi", "--mode", "rpc"]
    assert "--session-id" in argv and "/opt/eri/eri-pi/src/runner/gate.ts" in argv
    assert "ERI_HOST_PLATFORM=generic" in envs


def test_engine_argv_passes_the_platform_profile(env, use_platform):
    for value, name in (("unraid", "unraid"), ("typo", "strict")):
        use_platform(value)
        argv = sandbox.engine_argv(config.settings(), _ws(env), "a" * 32, 1,
                                   f"{env['state']}/sessions/x/agent", PiEngine.command("eri-nothink", "a" * 32))
        assert f"ERI_HOST_PLATFORM={name}" in _pairs(argv, "-e")


def test_only_folder_mounted_for_new_and_direct(env):
    s = config.settings()
    for mode in ("new", "direct"):
        argv = sandbox.engine_argv(s, _ws(env, mode), "a" * 32, 1, f"{env['state']}/a",
                                   ["pi"])
        assert _pairs(argv, "-v") == ["/host/projects/proj:/work:rw", "/host/state/a:/home/agent/.pi/agent:rw"]


def test_check_argv_no_network(env):
    argv = sandbox.check_argv(config.settings(), _ws(env, "new"), "a" * 32, "pytest -q")
    assert _pairs(argv, "--network") == ["none"]
    assert argv[-3:] == ["sh", "-c", "pytest -q"]
    assert "-i" not in argv


def test_pi_config_files_have_no_real_key(env):
    files = PiEngine.config_files([{"id": "eri-nothink"}, {"id": "eri-high", "max_tokens": 32768}],
                                  "http://code-egress:8080/v1", "ecs1.session-token", "eri-nothink")
    import json
    cfg = json.loads(files["models.json"])["providers"]["eri"]
    assert cfg["baseUrl"] == "http://code-egress:8080/v1" and cfg["apiKey"] == "ecs1.session-token"
    assert [m["id"] for m in cfg["models"]] == ["eri-nothink", "eri-high"]
    assert json.loads(files["settings.json"])["defaultModel"] == "eri-nothink"


def test_reply_language_instruction(env, monkeypatch):
    from code_runner.engine import language_note, VISION_NOTE
    note = "Reply in the user's language (default: Italian); keep code, identifiers and commit messages in English."
    prompts = _pairs(PiEngine.command("m", "a" * 32, reply_language="Italian"), "--append-system-prompt")
    assert note in prompts
    assert VISION_NOTE in prompts
    prompts_off = _pairs(PiEngine.command("m", "a" * 32, reply_language="off"), "--append-system-prompt")
    assert VISION_NOTE in prompts_off and note not in prompts_off
    prompts_none = _pairs(PiEngine.command("m", "a" * 32), "--append-system-prompt")
    assert VISION_NOTE in prompts_none and note not in prompts_none
    assert language_note("  French \n") == note.replace("Italian", "French")
    # configuration: CODE_REPLY_LANGUAGE, else ASSISTANT_LANGUAGE, else Italian
    monkeypatch.delenv("CODE_REPLY_LANGUAGE", raising=False)
    monkeypatch.delenv("ASSISTANT_LANGUAGE", raising=False)
    assert config.Settings.from_env().reply_language == "Italian"
    monkeypatch.setenv("ASSISTANT_LANGUAGE", "English")
    assert config.Settings.from_env().reply_language == "English"
    monkeypatch.setenv("CODE_REPLY_LANGUAGE", "Deutsch")
    assert config.Settings.from_env().reply_language == "Deutsch"


# ── full access (SPEC §83) ──────────────────────────────────────────────
def test_engine_argv_full_access_git(env):
    import dataclasses
    s = dataclasses.replace(config.settings(), full_access=True)
    argv = sandbox.engine_argv(s, _ws(env), "a" * 32, 1, f"{env['state']}/sessions/x/agent",
                               PiEngine.command("eri-nothink", "a" * 32, full_access=True),
                               full_access=True)
    envs = _pairs(argv, "-e")
    assert f"GIT_CONFIG_GLOBAL={sandbox.AGENT_DIR}/gitconfig" in envs
    # the env carries paths, never the secret
    assert not any("TOKEN" in e.upper() for e in envs)


def test_engine_argv_default_regime_no_git_global(env):
    argv = sandbox.engine_argv(config.settings(), _ws(env), "a" * 32, 1,
                               f"{env['state']}/a", ["pi"])
    assert not any("GIT_CONFIG_GLOBAL" in e for e in _pairs(argv, "-e"))


def test_tools_arg_full_access():
    from code_runner.engine import FORGE_TOOLS, GRAPH_TOOLS, HOST_TOOLS, _tools_arg, tool_list
    assert _tools_arg(True, False) == tool_list(True)   # legacy allowlist unchanged
    fa = _tools_arg(True, True).split(",")
    assert all(t.startswith("+") for t in fa)           # defaults + additions
    for t in GRAPH_TOOLS + FORGE_TOOLS + HOST_TOOLS:
        assert f"+{t}" in fa
    assert _tools_arg(False, True) == ",".join("+" + t for t in GRAPH_TOOLS + FORGE_TOOLS)


def test_config_files_full_access(env):
    import json
    g = {"user_name": "Alice", "user_email": "e@x"}
    mcp = {"mcpServers": {"eri-brain": {"url": "http://h:8767/mcp"}}}
    extra = {"AGENTS.md": "# ctx\n", "models.json": "EVIL"}
    files = PiEngine.config_files([{"id": "m"}], "http://egress/v1", "tok", "m",
                                  github=g, mcp=mcp, extra_files=extra)
    gc = files["gitconfig"]
    # identity only: no credential helper, no credential file (SPEC §83.3)
    assert "credential" not in gc and "helper" not in gc
    assert ".git-creds" not in files
    assert "[safe]" in gc and "directory = *" in gc
    assert "name = Alice" in gc and "email = e@x" in gc
    assert json.loads(files["mcp-adapter.json"]) == mcp
    assert files["AGENTS.md"] == "# ctx\n"
    # the host dir can never overwrite the engine config
    assert json.loads(files["models.json"])["providers"]["eri"]["apiKey"] == "tok"
    # default regime: no credential files at all
    f2 = PiEngine.config_files([{"id": "m"}], "http://egress/v1", "tok", "m")
    assert "gitconfig" not in f2 and "mcp-adapter.json" not in f2 and ".git-creds" not in f2
