# SPDX-License-Identifier: AGPL-3.0-only
# Bundled models (compose profile `models`): hardware detection and tier
# choice, sourced by install.sh. POSIX sh + bash 3.2 compatible (no arrays).
#
# Tier rule (mirrored from models/catalog.json "tiers", checked by a test):
#   budget_gb = VRAM of the biggest NVIDIA GPU, or (no GPU) RAM - 4 GB
#   no GPU: RAM <12 -> tiny, 12-27 -> cpu, >=28 -> cpu-moe (MoE, 3B active)
#   GPU:    <8 -> tiny, 8-15 -> 8gb, 16-21 -> 16gb, 22-29 -> 24gb, >=30 -> 32gb
#
# Overrides for tests / odd machines: ERI_FAKE_VRAM_MB, ERI_FAKE_RAM_MB,
# ERI_FAKE_RUNTIMES (text of `docker info` runtimes).

# prints the VRAM in MB of the largest NVIDIA GPU, 0 if none/unknown
models_detect_vram_mb() {
  if [ -n "${ERI_FAKE_VRAM_MB:-}" ]; then echo "$ERI_FAKE_VRAM_MB"; return 0; fi
  command -v nvidia-smi >/dev/null 2>&1 || { echo 0; return 0; }
  nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null \
    | awk 'BEGIN{m=0} {v=$1+0; if (v>m) m=v} END{print m}'
}

# 0 when Docker has the nvidia runtime (NVIDIA Container Toolkit)
models_have_nvidia_runtime() {
  _rt="${ERI_FAKE_RUNTIMES:-}"
  [ -n "$_rt" ] || _rt="$(docker info --format '{{json .Runtimes}}' 2>/dev/null || true)"
  case "$_rt" in *nvidia*) return 0 ;; *) return 1 ;; esac
}

# RAM in MB: Docker's view (what the containers can use)
models_detect_ram_mb() {
  if [ -n "${ERI_FAKE_RAM_MB:-}" ]; then echo "$ERI_FAKE_RAM_MB"; return 0; fi
  _b="$(docker info --format '{{.MemTotal}}' 2>/dev/null || echo 0)"
  echo $(( ${_b:-0} / 1024 / 1024 ))
}

# models_pick_tier GPU(0|1) VRAM_MB RAM_MB -> tier id
models_pick_tier() {
  _gpu="$1"; _vram=$(( $2 / 1024 )); _ram=$(( $3 / 1024 ))
  if [ "$_gpu" = 1 ]; then
    if [ "$_vram" -ge 30 ]; then echo 32gb
    elif [ "$_vram" -ge 22 ]; then echo 24gb
    elif [ "$_vram" -ge 16 ]; then echo 16gb
    elif [ "$_vram" -ge 8 ]; then echo 8gb
    else echo tiny; fi
  else
    if [ "$_ram" -ge 28 ]; then echo cpu-moe
    elif [ "$_ram" -ge 12 ]; then echo cpu
    else echo tiny; fi
  fi
}

# models_need_gb TIER -> approximate download size in GB (chat + embedder), rounded up
models_need_gb() {
  case "$1" in embed) echo 1 ;; tiny) echo 4 ;; cpu) echo 7 ;; cpu-moe) echo 22 ;; 8gb) echo 7 ;; 16gb) echo 13 ;; 24gb) echo 19 ;; 32gb) echo 23 ;; *) echo 23 ;; esac
}

# models_free_gb PATH -> free GB on the filesystem of PATH (portable df -k)
models_free_gb() {
  [ -n "${ERI_FAKE_FREE_GB:-}" ] && { echo "$ERI_FAKE_FREE_GB"; return 0; }
  df -k "$1" 2>/dev/null | awk 'NR==2{print int($4/1024/1024)}'
}
