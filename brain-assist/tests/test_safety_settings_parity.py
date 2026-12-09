# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §857: brain-assist's validation of the person's safety settings is a copy of the runner's (the images are separate);
this fails when the two drift: same fields, defaults, catalogue, lists and the same verdict on a table of inputs."""
import sys
from pathlib import Path

import pytest

# the runner's module is pure (stdlib only): load it from the repository next to brain-assist
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "code-runner"))
from code_runner import classic_params as C  # noqa: E402


@pytest.fixture(scope="module")
def S():
    from assist import safety_settings as mod
    return mod


def test_same_fields_defaults_catalogue_and_lists(S):
    assert S.FIELDS == C.FIELDS and S.DEFAULTS == C.DEFAULTS.as_dict()
    assert S.TOOLCHAIN == tuple(C.TOOLCHAIN) and S.AUTONOMY == C.AUTONOMY and S.MAX_HOSTS == C.MAX_HOSTS
    assert S.GUARD_ARMED_BY == C.GUARD_ARMED_BY and S.GUARD_NOT_ARMED_BY == C.GUARD_NOT_ARMED_BY and S.HARD_DENIES == C.HARD_DENIES


CASES = [{}, {"relaxed": False}, {"relaxed": "x"}, {"known_hosts_extra": ["Docs.Example.org", "docs.example.org"]}, {"known_hosts_extra": ["localhost"]},
         {"known_hosts_extra": ["10.1.1.1"]}, {"known_hosts_extra": ["a.local"]}, {"known_hosts_extra": ["a.example"]}, {"known_hosts_extra": ["x"]},
         {"known_hosts_extra": [f"h{i}.example.org" for i in range(21)]}, {"known_hosts_extra": "docs.example.org"},
         {"own_toolchain": ["pytest", "go"]}, {"own_toolchain": ["rm"]}, {"own_toolchain": []}, {"own_toolchain": "pytest"},
         {"default_autonomy": "plan"}, {"default_autonomy": "yolo"}, {"human_gate_default": False}, {"human_gate_default": 1}, {"nope": 1},
         {"relaxed": None, "default_autonomy": None}]


@pytest.mark.parametrize("raw", CASES)
def test_same_verdict(S, raw):
    try:
        want = C.validate(raw).as_dict()
    except C.ParamError as e:
        with pytest.raises(Exception) as got:
            S.validate(raw)
        assert got.value.code.split(".", 1)[1] == e.code, raw
        return
    assert S.validate(raw) == want, raw
