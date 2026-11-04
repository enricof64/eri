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
