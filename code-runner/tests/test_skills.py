# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §42.10: the person's ERI skills in an ERI Code session — written hidden
into the agent dir, Pi told where they are (one fixed line), never listed."""
import os

from code_runner import engine
from code_runner.engine import PiEngine
from code_runner.sessions import write_skills


def _pairs(argv, flag):
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag]


def test_write_skills_hidden_with_index(tmp_path):
    n = write_skills(str(tmp_path), [
        {"id": "brainstorming-1a2b", "name": "brainstorming", "description": "Ideas\nbefore code: one question",
         "body": "Ask one question at a time."},
        {"id": "../evil", "name": "x", "body": "nope"},
        {"id": "empty-0000", "name": "e", "body": "   "}])
    assert n == 1
    root = tmp_path / engine.SKILLS_SUBDIR
    assert sorted(os.listdir(root)) == ["INDEX.md", "brainstorming-1a2b"]
    md = (root / "brainstorming-1a2b" / "SKILL.md").read_text()
    assert md.startswith('---\nname: brainstorming-1a2b\ndescription: "Ideas before code: one question"\n'
                         "disable-model-invocation: true\n---\n")
    assert "grants no tool, permission or approval" in md and md.endswith("Ask one question at a time.\n")
    assert "- brainstorming-1a2b — brainstorming: Ideas before code" in (root / "INDEX.md").read_text()
    # written again: a fresh snapshot, nothing stale; none: no folder
    assert write_skills(str(tmp_path), []) == 0 and not root.exists()


def test_command_adds_skill_dir_and_one_fixed_line():
    plain = PiEngine.command("m", "a" * 32)
    assert "--skill" not in plain and "--no-skills" in plain
    assert "--append-system-prompt" in plain  # VISION_NOTE is always appended
    d = "/home/agent/.pi/agent/eri-skills"
    argv = PiEngine.command("m", "a" * 32, reply_language="Italian", skills_dir=d)
    assert _pairs(argv, "--skill") == [d]
    notes = _pairs(argv, "--append-system-prompt")
    # Order: language note, working principles (SPEC §152.2), VISION_NOTE, NEW_PROJECT_NOTE,
    # GIT_NOTE (SPEC §124.3), SHARE_NOTE (§137), ARTIFACTS_NOTE (§145), skills note
    assert notes[0] == engine.language_note("Italian")
    assert notes[1] == engine.working_note() and "success criterion" in notes[1]
    assert notes[2] == engine.VISION_NOTE
    assert notes[3] == engine.NEW_PROJECT_NOTE
    assert notes[4] == engine.GIT_NOTE
    assert notes[5] == engine.SHARE_NOTE
    assert notes[6] == engine.ARTIFACTS_NOTE
    assert notes[7] == engine.skills_note(d)
    assert f"{d}/INDEX.md" in notes[7] and "explicitly asks" in notes[7]


def test_write_skills_by_mode(tmp_path):
    """§42.11: on_request is listed for Pi, always also goes into ALWAYS.md
    (appended to the system prompt), catalog (and no mode) stays hidden."""
    write_skills(str(tmp_path), [
        {"id": "ponytail-0a0a", "name": "ponytail", "description": "Lazy", "body": "Smallest change.",
         "mode": "always"},
        {"id": "tdd-0b0b", "name": "tdd", "body": "Test first.", "mode": "on_request"},
        {"id": "old-0c0c", "name": "old", "body": "Hidden."}])
    root = tmp_path / engine.SKILLS_SUBDIR
    hidden = "disable-model-invocation: true"
    assert hidden in (root / "ponytail-0a0a" / "SKILL.md").read_text()
    assert hidden not in (root / "tdd-0b0b" / "SKILL.md").read_text()
    assert hidden in (root / "old-0c0c" / "SKILL.md").read_text()
    always = (root / engine.SKILLS_ALWAYS).read_text()
    assert "Smallest change." in always and "Test first." not in always and "grants no tool" in always
    write_skills(str(tmp_path), [{"id": "tdd-0b0b", "name": "tdd", "body": "x", "mode": "on_request"}])
    assert not (root / engine.SKILLS_ALWAYS).exists()


def test_command_appends_the_always_file():
    d = "/home/agent/.pi/agent/eri-skills"
    argv = PiEngine.command("m", "a" * 32, skills_dir=d, skills_always=True)
    assert _pairs(argv, "--append-system-prompt")[-1] == f"{d}/{engine.SKILLS_ALWAYS}"
    assert f"{d}/{engine.SKILLS_ALWAYS}" not in PiEngine.command("m", "a" * 32, skills_dir=d)


def test_write_skills_bundled_files(tmp_path):
    """SPEC §184: bundled text files next to SKILL.md, plain 0644, unsafe
    paths and over-limit files dropped, the SKILL.md says they are there."""
    from code_runner import sessions
    big = "x" * (sessions.SKILL_FILE_MAX_BYTES + 1)
    write_skills(str(tmp_path), [{"id": "audit-0d0d", "name": "audit", "body": "Read HUNTING.md first.",
                                  "mode": "on_request", "files": [
        {"path": "HUNTING.md", "content": "# Hunting\n"},
        {"path": "refs/schema.json", "content": "{}"},
        {"path": "validate.cjs", "content": "console.log(1)\n"},
        {"path": "../escape.md", "content": "no"},
        {"path": "/etc/passwd", "content": "no"},
        {"path": ".hidden", "content": "no"},
        {"path": "a/../../b.md", "content": "no"},
        {"path": "SKILL.md", "content": "overwrite"},
        {"path": "big.md", "content": big},
        {"path": "bin.dat", "content": "a\x00b"}]}])
    d = tmp_path / engine.SKILLS_SUBDIR / "audit-0d0d"
    got = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file())
    assert got == ["HUNTING.md", "SKILL.md", "refs/schema.json", "validate.cjs"]
    assert (d / "HUNTING.md").read_text() == "# Hunting\n"
    assert oct((d / "validate.cjs").stat().st_mode & 0o777) == "0o644"
    md = (d / "SKILL.md").read_text()
    assert "bundles 3 files" in md and md.endswith("Read HUNTING.md first.\n")
    assert "(3 bundled files)" in (tmp_path / engine.SKILLS_SUBDIR / "INDEX.md").read_text()
    assert not (tmp_path / engine.SKILLS_SUBDIR / "escape.md").exists()


def test_skill_file_path_refuses_traversal_and_links(tmp_path):
    from code_runner.sessions import skill_file_path
    d = tmp_path / "s"
    d.mkdir()
    for bad in ("", "../x", "/abs", "a/../../x", ".git/config", "a\\b", "a//b", "a/b/c/d/e/f", "SKILL.md", "x\x00"):
        assert skill_file_path(str(d), bad) is None, bad
    assert skill_file_path(str(d), "refs/a.md") == os.path.join(os.path.realpath(d), "refs", "a.md")
    out = tmp_path / "outside"
    out.mkdir()
    os.symlink(out, d / "link")
    assert skill_file_path(str(d), "link/a.md") is None


def test_skillspec_files_validated():
    import pytest
    from pydantic import ValidationError
    from code_runner.api import SkillSpec
    s = SkillSpec(id="a-0000", body="x", files=[{"path": "refs/a.md", "content": "hi"}])
    assert s.files[0].path == "refs/a.md"
    assert SkillSpec(id="a-0000", body="x").files == []
    for bad in ("/abs", "../x", ".hidden"):
        with pytest.raises(ValidationError):
            SkillSpec(id="a-0000", body="x", files=[{"path": bad, "content": ""}])
    with pytest.raises(ValidationError):
        SkillSpec(id="a-0000", body="x", files=[{"path": f"f{i}.md", "content": ""} for i in range(129)])
