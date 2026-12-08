# SPDX-License-Identifier: AGPL-3.0-only
def test_hook_python_falls_back_when_the_interpreter_cannot_start(monkeypatch):
    """A wrapper-based runtime can expose a real binary that dies on a missing libpython: the hooks would fail silently."""
    import sys
    from eri_capture import install
    assert install.python_for_hooks()
    monkeypatch.setattr(sys, "executable", "/nonexistent/python3.99")
    monkeypatch.setattr(install.shutil, "which", lambda name: "/usr/local/bin/python3")
    assert install.python_for_hooks() == "/usr/local/bin/python3"
    assert "/nonexistent" not in install.hook_command("claude")
