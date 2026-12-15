# SPDX-License-Identifier: MPL-2.0
"""Bundled models (compose profile `models`): catalog, config generation,
download guards, hardware tiers in install/models.sh, and the compose overlay.
No network, no Docker daemon, nothing large downloaded."""
import hashlib
import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eri_models", ROOT / "models" / "eri_models.py")
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)

CAT = M.load_catalog()


def test_catalog_is_valid_and_permissive():
    for m in CAT["models"]:
        assert m["licence"] in {"MIT", "Apache-2.0"} or m["licence_accept"] is True, m["id"]
    for t in CAT["tiers"]:
        sel = M.selection(CAT, t["id"])
        assert [x["role"] for x in sel] == ["chat", "embed"]
    assert {m["id"] for m in CAT["models"] if m["role"] == "embed"} == {"bge-m3-q8"}
    assert all(m["dims"] == 1024 for m in CAT["models"] if m["role"] == "embed")


def test_unknown_tier_and_id():
    with pytest.raises(M.ModelsError):
        M.selection(CAT, "nope")
    with pytest.raises(M.ModelsError):
        M.selection(CAT, "tiny", ["not-in-catalog"])


def test_licence_must_be_accepted():
    m = dict(CAT["models"][1], id="x", licence="Custom", licence_accept=True)
    with pytest.raises(M.ModelsError, match="licence not accepted"):
        M.check_licences([m], set())
    M.check_licences([m], {"x"})


def test_config_generation_cpu_and_gpu():
    sel = M.selection(CAT, "8gb", ["q36-27b-q4km"])
    cpu = yaml.safe_load(M.gen_config(sel, gpu=False))
    gpu = yaml.safe_load(M.gen_config(sel, gpu=True))
    assert "-ngl 0 " in cpu["models"]["q35-9b-q4km"]["cmd"]
    assert "-ngl 99 " in gpu["models"]["q35-9b-q4km"]["cmd"]
    assert "-ngl 0" in gpu["models"]["bge-m3-q8"]["cmd"]  # the embedder never takes VRAM
    # thinking OFF behind local-chat, ON behind local-think, same weights
    assert cpu["models"]["q35-9b-q4km"]["aliases"] == ["local-chat"]
    assert '"enable_thinking":false' in cpu["models"]["q35-9b-q4km"]["cmd"]
    assert cpu["models"]["q35-9b-q4km-think"]["aliases"] == ["local-think"]
    assert '"enable_thinking":true' in cpu["models"]["q35-9b-q4km-think"]["cmd"]
    assert "aliases" not in cpu["models"]["q36-27b-q4km"]  # an added model is addressed by its id
    assert cpu["models"]["bge-m3-q8"]["aliases"] == ["bge-m3"]
    assert cpu["groups"]["embed"]["persistent"] is True
    assert len(cpu["groups"]["chat"]["members"]) == 4


def test_disk_guard_refuses_before_downloading(tmp_path):
    sel = M.selection(CAT, "24gb")
    with pytest.raises(M.ModelsError, match="not enough disk space"):
        M.disk_guard(sel, tmp_path, 2, free_bytes=5 * 1024**3)
    M.disk_guard(sel, tmp_path, 2, free_bytes=40 * 1024**3)


class _Resp:
    def __init__(self, data, status=200):
        self.data, self.pos, self.status = data, 0, status

    def read(self, n):
        b = self.data[self.pos:self.pos + n]
        self.pos += len(b)
        return b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _entry(data):
    return {"id": "t", "role": "chat", "repo": "o/r", "file": "t.gguf",
            "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def test_download_ok_resume_and_hash_mismatch(tmp_path):
    data = b"x" * 5000
    m = _entry(data)
    # resume from a partial file: server answers 206 with the tail
    (tmp_path / "t.gguf.part").write_bytes(data[:2000])
    seen = {}

    def opener(req, timeout=0):
        seen["range"] = req.get_header("Range")
        return _Resp(data[2000:], 206)

    M.download(m, tmp_path, opener=opener, log=lambda *_: None)
    assert seen["range"] == "bytes=2000-"
    assert (tmp_path / "t.gguf").read_bytes() == data and not (tmp_path / "t.gguf.part").exists()
    # second run: nothing to download
    M.download(m, tmp_path, opener=lambda *a, **k: pytest.fail("re-downloaded"), log=lambda *_: None)
    # corrupted download: removed, never installed
    bad = dict(m, file="b.gguf", sha256="0" * 64)
    with pytest.raises(M.ModelsError, match="sha256 mismatch"):
        M.download(bad, tmp_path, opener=lambda *a, **k: _Resp(data), log=lambda *_: None)
    assert not (tmp_path / "b.gguf").exists() and not (tmp_path / "b.gguf.part").exists()


def test_unsafe_catalog_entries_are_rejected(tmp_path):
    cat = json.loads((ROOT / "models" / "catalog.json").read_text())
    cat["models"][0]["file"] = "../../etc/x.gguf"
    p = tmp_path / "c.json"
    p.write_text(json.dumps(cat))
    with pytest.raises(M.ModelsError):
        M.load_catalog(p)


def _sh(snippet, **env):
    r = subprocess.run(["bash", "-c", f'. "{ROOT}/install/models.sh"; {snippet}'],
                       capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", **env})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.mark.parametrize("gpu,vram,ram,tier", [
    (0, 0, 4096, "tiny"), (0, 0, 8192, "tiny"), (0, 0, 16384, "cpu"), (0, 0, 24576, "cpu"),
    (0, 0, 28672, "cpu-moe"), (0, 0, 65536, "cpu-moe"),
    (1, 4096, 32768, "tiny"), (1, 6144, 32768, "tiny"), (1, 8192, 32768, "8gb"), (1, 12288, 32768, "8gb"),
    (1, 16384, 32768, "16gb"), (1, 24576, 65536, "24gb"), (1, 32768, 65536, "32gb"),
])
def test_tier_by_hardware(gpu, vram, ram, tier):
    assert _sh(f"models_pick_tier {gpu} {vram} {ram}") == tier


def test_bash_thresholds_match_catalog():
    # the thresholds in models.sh are the catalog's min_budget_gb (GPU) / min_ram_gb (CPU)
    for t in CAT["tiers"]:
        if "min_budget_gb" in t:
            assert _sh(f"models_pick_tier 1 {t['min_budget_gb'] * 1024} 65536") == t["id"], t["id"]
            assert _sh(f"models_pick_tier 1 {t['min_budget_gb'] * 1024 - 1024} 65536") != t["id"], t["id"]
        elif "min_ram_gb" in t:
            assert _sh(f"models_pick_tier 0 0 {t['min_ram_gb'] * 1024}") == t["id"], t["id"]
    assert {t["id"] for t in CAT["tiers"]} == {"tiny", "cpu", "cpu-moe", "8gb", "16gb", "24gb", "32gb"}
    for t in CAT["tiers"]:
        assert _sh(f"models_need_gb {t['id']}") != "", t["id"]
        need = sum(m["size"] for m in M.selection(CAT, t["id"])) / 1024**3
        assert int(_sh(f"models_need_gb {t['id']}")) >= need - 0.01, t["id"]


def test_newest_generation_per_tier():
    chat = {t["id"]: M.by_id(CAT)[t["chat"]] for t in CAT["tiers"]}
    assert "Qwen3.8" in chat["24gb"]["name"] and "Qwen3.8" in chat["32gb"]["name"]
    assert "Qwen3.6" in chat["cpu-moe"]["name"] and "MoE" in chat["cpu-moe"]["name"]
    for m in CAT["models"]:
        assert m["role"] == "embed" or re.match(r"Qwen3\.[568]", m["name"]), m["id"]


def test_fake_hardware_overrides():
    assert _sh("models_detect_vram_mb", ERI_FAKE_VRAM_MB="16384") == "16384"
    assert _sh("models_have_nvidia_runtime && echo y || echo n", ERI_FAKE_RUNTIMES='{"nvidia":{},"runc":{}}') == "y"
    assert _sh("models_have_nvidia_runtime && echo y || echo n", ERI_FAKE_RUNTIMES='{"runc":{}}') == "n"


def test_install_sh_parses_models_flags():
    src = (ROOT / "install.sh").read_text()
    for flag in ("--with-models", "--models-tier", "--models-no-gpu", "--models-add", "--accept-licence", "--with-voice", "--with-embeddings"):
        assert flag in src
    r = subprocess.run(["bash", str(ROOT / "install.sh"), "--models-tier", "huge"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "Unknown --models-tier" in r.stderr
    r = subprocess.run(["bash", str(ROOT / "install.sh"), "--help"], capture_output=True, text=True, timeout=60)
    assert "--with-models" in r.stdout


def _overlay():
    return yaml.safe_load((ROOT / "docker-compose.models.yml").read_text())


def test_overlay_is_off_by_default_and_hardened():
    svc = _overlay()["services"]
    for name in ("models-init", "models"):
        assert svc[name]["profiles"] == ["models"]
        assert "no-new-privileges:true" in svc[name]["security_opt"]
        assert "ports" not in svc[name], "the model endpoint must not be published"
    assert svc["speaches"]["profiles"] == ["voice"] and "ports" not in svc["speaches"]
    # core services only get an OPTIONAL dependency: the overlay is harmless with the profile off
    for core in ("eri-brain-api", "eri-rag-api", "eri-brain-ingest", "brain-assist"):
        assert svc[core]["depends_on"]["models"]["required"] is False
        assert "profiles" not in svc[core]


def test_overlay_images_are_pinned_and_licences_recorded():
    txt = (ROOT / "docker-compose.models.yml").read_text() + (ROOT / "docker-compose.models-gpu.yml").read_text()
    for img in re.findall(r"image: \$\{[A-Z_]+:-([^}]+)\}", txt):
        if "ghcr.io/enricof64" in img:
            continue
        assert not img.endswith((":latest", ":cpu", ":cuda")) and re.search(r":[\w.-]*\d", img), img
    third = (ROOT / "THIRD_PARTY_NOTICES.md").read_text()
    for name in ("llama.cpp", "llama-swap", "bge-m3", "faster-whisper"):
        assert name in third, f"{name} missing from THIRD_PARTY_NOTICES.md"


def test_embed_only_tier_has_no_chat_model(tmp_path):
    # `--with-embeddings` (SPEC §830.1): the embedder alone, a config llama-swap accepts
    sel = M.selection(CAT, "embed")
    assert [x["role"] for x in sel] == ["embed"] and sel[0]["dims"] == 1024
    cfg = M.gen_config(sel, False)
    assert "bge-m3" in cfg and "  chat:" not in cfg and "members: []" not in cfg
    assert "embed" not in {t["id"] for t in CAT["tiers"]}   # not a hardware tier
