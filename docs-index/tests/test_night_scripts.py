# SPDX-License-Identifier: AGPL-3.0-only
"""night-run.sh and install-7zip.sh: planned, refused and locked correctly, without running anything heavy."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NIGHT, SEVEN = str(ROOT / "deploy" / "night-run.sh"), str(ROOT / "deploy" / "install-7zip.sh")


def env_file(tmp: Path, **over) -> dict:
    d = {"DOCS_PYTHON": "/bin/false", "DOCS_PYTHONPATH": "", "DOCS_RAW_DIR": str(tmp / "raw"), "DOCS_SRC_DIR": str(tmp / "src"),
         "DOCS_INDEX_DIR": str(tmp / "idx"), "DOCS_STAGING_DIR": str(tmp / "stage"), "DOCS_LOG_DIR": str(tmp / "logs"),
         "DOCS_ZIM_DIR": str(tmp / "zim"), "EMBED_BASE_URL": "http://127.0.0.1:9/v1", "EMBED_MODEL": "bge-m3", "SEVENZIP_DIR": str(tmp / "bin")}
    d.update(over)
    for k in ("raw", "src", "idx", "stage", "zim", "bin"):
        (tmp / k).mkdir(exist_ok=True)
    f = tmp / "night.env"
    f.write_text("".join(f"{k}='{v}'\n" for k, v in d.items()))
    return {"PATH": "/usr/bin:/bin", "DOCS_NIGHT_ENV": str(f)}


def run(script, env, *args):
    return subprocess.run(["bash", script, *args], capture_output=True, text=True, env=env, timeout=60)


def test_dry_run_prints_the_plan_and_touches_nothing(tmp_path):
    env = env_file(tmp_path, MIN_FREE_RAW_GB="1", MIN_FREE_FAST_GB="1")
    r = run(NIGHT, env, "--dry-run")
    assert r.returncode == 0, r.stdout + r.stderr
    for s in ("PLAN", "acquire  : stackoverflow-dump python-docs rfc rust-book go-docs", "about 22 GB", "staging", "GPU minutes", "DISK now", "7zz is missing"):
        assert s in r.stdout, s
    assert not (tmp_path / "logs").exists()                       # not even the log folder: a dry run writes nothing


def test_refuses_when_there_is_not_enough_disk(tmp_path):
    env = env_file(tmp_path, MIN_FREE_RAW_GB="99999999", MIN_FREE_FAST_GB="1")
    r = run(NIGHT, env, "--dry-run")
    assert r.returncode == 3 and "WOULD REFUSE: raw disk" in r.stdout
    r = run(NIGHT, env, "--only", "acquire")                      # the real run refuses before any download
    assert r.returncode == 3 and "REFUSED: raw disk" in r.stdout
    assert not (tmp_path / "raw" / "stackoverflow").exists()


def test_bad_setup_and_unknown_arguments(tmp_path):
    env = env_file(tmp_path)
    assert run(NIGHT, {"PATH": env["PATH"]}).returncode == 2
    assert run(NIGHT, env, "--bogus").returncode == 2
    f = Path(env["DOCS_NIGHT_ENV"])
    f.write_text("".join(l for l in f.read_text().splitlines(True) if not l.startswith("EMBED_MODEL")))
    r = run(NIGHT, env, "--dry-run")
    assert r.returncode == 2 and "EMBED_MODEL" in r.stdout


def test_only_one_night_run_at_a_time(tmp_path):
    env = env_file(tmp_path, MIN_FREE_RAW_GB="1", MIN_FREE_FAST_GB="1", ACQUIRE_IDS="python-docs")
    (tmp_path / "logs").mkdir()
    holder = subprocess.Popen(["bash", "-c", f"exec 9>{tmp_path}/logs/night.lock; flock -n 9; sleep 5"])
    try:
        import time; time.sleep(0.5)
        r = run(NIGHT, env, "--only", "acquire")
        assert r.returncode == 4 and "another night run is active" in r.stdout
    finally:
        holder.kill()


def test_passes_need_7zip_and_the_dump(tmp_path):
    env = env_file(tmp_path, MIN_FREE_RAW_GB="1", MIN_FREE_FAST_GB="1")
    r = run(NIGHT, env, "--only", "passes")
    assert r.returncode == 2 and "7zz missing" in r.stdout
    (tmp_path / "bin" / "7zz").write_text("#!/bin/sh\n"); os.chmod(tmp_path / "bin" / "7zz", 0o755)
    r = run(NIGHT, env, "--only", "passes")
    assert r.returncode == 75 and "acquire step is not finished" in r.stdout


def test_install_7zip_never_installs_without_the_hash(tmp_path):
    base = {"PATH": "/usr/bin:/bin"}
    assert run(SEVEN, base).returncode != 0                                                    # version required
    assert "SEVENZIP_DEST" in run(SEVEN, {**base, "SEVENZIP_VERSION": "9999"}).stderr
    text = Path(SEVEN).read_text()
    assert text.index("downloaded SHA-256") < text.index("install -m 0755") and "exit 3" in text and "DOES NOT MATCH" in text
