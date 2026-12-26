# SPDX-License-Identifier: MPL-2.0
"""scripts/bench/rust_vs_python.py: the Python side and the report, with no Rust binary and no network.
The Rust side is exercised by running the script with the binaries (docs/dev/rust.md, "Night benchmark")."""
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("rust_vs_python", REPO / "scripts/bench/rust_vs_python.py")
rvp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rvp)


def test_quantile_and_format():
    assert rvp.quantile([1, 2, 3, 4], 0.5) == 2.5
    assert rvp.quantile([], 0.5) != rvp.quantile([], 0.5)  # nan
    assert rvp.fmt_ms(0.0123) == "0.012" and rvp.fmt_ms(1234.5) == "1,234"


def test_measure_marks_noise_and_net_ratio():
    calls = []

    def py(_):
        calls.append("p")

    def rs(_):
        calls.append("r")

    r = rvp.measure("w", [(1, py, rs)] * 3, rounds=1, with_rust=True, noise=0.15, floor=0.0)
    assert r["noise"] is True  # a single round is never quotable
    assert "ratio" in r and "ratio_net" in r
    assert calls.count("p") == 6 and calls.count("r") == 6  # one warm-up pass + one counted pass, each side


def test_python_only_report(tmp_path):
    out, raw = tmp_path / "r.md", tmp_path / "r.json"
    rc = rvp.main(["--python-only", "--rounds", "1", "--quick", "--out", str(out), "--json", str(raw)])
    assert rc == 0
    text = out.read_text()
    assert "# Rust against Python" in text
    for w in ("match: transfers", "match: subscriptions", "engine: pac", "engine: fire", "200 paths"):
        assert w in text
    assert "20000 paths" not in text  # --quick skips it
    assert "not run" in text  # no Rust side
