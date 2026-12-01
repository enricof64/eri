# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/github-hook-ranges.py: the public proxy's GitHub webhook ranges (SPEC §70)."""
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "github-hook-ranges.py"
_spec = importlib.util.spec_from_file_location("github_hook_ranges", SCRIPT)
gh = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gh)

META = {"hooks": ["192.30.252.0/22", "2a0a:a440::/29", "185.199.108.0/22", "140.82.112.0/20"],
        "web": ["1.2.3.4/32"]}


def test_render_sorted_and_only_hooks():
    out = gh.render(gh.ranges(META))
    body = [x for x in out.splitlines() if not x.startswith("#")]
    assert body == ["@github_hooks {", "\tmethod POST", "\tpath_regexp ^/hooks/github/[A-Za-z0-9_-]{16,64}$",
                    "\tclient_ip 140.82.112.0/20 185.199.108.0/22 192.30.252.0/22 2a0a:a440::/29", "}"]
    assert "1.2.3.4" not in out                                   # only the `hooks` key


@pytest.mark.parametrize("bad", [{}, {"hooks": "x"}, {"hooks": ["not-an-ip", "1.2.3.0/24"]},
                                 {"hooks": ["1.2.3.0/24"]}])
def test_bad_answers_refused(bad):
    with pytest.raises(ValueError):
        gh.ranges(bad)


def test_main_writes_only_on_change_and_keeps_old_on_error(tmp_path, capsys):
    meta, out = tmp_path / "meta.json", tmp_path / "github-hooks.caddy"
    meta.write_text(json.dumps(META))
    assert gh.main(["--out", str(out), "--meta-file", str(meta)]) == 10
    first = out.read_text()
    assert gh.main(["--out", str(out), "--meta-file", str(meta)]) == 0
    meta.write_text(json.dumps({"hooks": []}))
    assert gh.main(["--out", str(out), "--meta-file", str(meta)]) == 1
    assert out.read_text() == first
    with pytest.raises(ValueError):
        gh.render(["1.2.3.0/24"], name="x y")
