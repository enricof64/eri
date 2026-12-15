#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Renders docs/assets/install-essential.gif: a ~30 s terminal recording of `./install.sh -y` (profile essential).

The text is the REAL output of the installer from an essential smoke test on a throw-away stack
(fake model endpoint, user `alice`, `alice@example.test`, no personal data), shortened to the lines
that matter and re-timed: the real run takes about 45 s with cached images. Regenerate it after the installer's
wording changes (the smoke test in docs/dev lists the steps):

    python3 scripts/make-install-demo.py            # writes docs/assets/install-essential.gif
    python3 scripts/make-install-demo.py --check    # exits 1 if the installer no longer prints these lines

Needs Pillow and DejaVu Sans Mono. Nothing is sent anywhere.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "assets" / "install-essential.gif"
TARGET_S = 30.0
W, H, PAD, LINE = 960, 540, 18, 22
BG, FG, DIM, GREEN, CYAN, YEL = (13, 17, 23), (201, 209, 217), (125, 133, 144), (63, 185, 80), (88, 166, 255), (210, 153, 34)

# (text, colour, seconds to hold after the line is shown)
STORY = [
    ("$ git clone --depth 1 https://github.com/enricof64/eri && cd eri", FG, 1.4),
    ("$ cp .env.essential .env   # fill LLM_BASE_URL, LLM_API_KEY, LLM_MODEL", FG, 1.4),
    ("$ ./install.sh -y", FG, 1.0),
    ("==> 1/6 Checking the machine", CYAN, 0.5),
    ("    ok  docker compose 2.40.3", GREEN, 0.4),
    ("==> 2/6 Configuration (.env, brain-assist.env)", CYAN, 0.6),
    ("    ok  POSTGRES_PASSWORD generated", GREEN, 0.3),
    ("    ok  BRAIN_ADMIN_TOKEN generated", GREEN, 0.3),
    ("    ok  BRAIN_REST_TOKEN generated", GREEN, 0.3),
    ("    ok  connector key generated: secrets/connectors/connector.key (mode 600, never printed)", GREEN, 0.5),
    ("    BACK UP secrets/connectors/connector.key NOW.", YEL, 0.9),
    ("    ok  web chat enabled for this machine (ASSIST_LAN_IDENTITY=1: every port is loopback-only)", GREEN, 0.7),
    ("    chat=fake-chat embeddings=fake-embed  endpoint=http://fake-llm:8000/v1", DIM, 0.6),
    ("==> 3/6 Images", CYAN, 0.8),
    ("==> 4/6 Starting: postgres eri-brain-api eri-rag-api eri-brain-mcp brain-assist eri-brain-dashboard eri-brain-ingest", CYAN, 1.2),
    ("==> 5/6 Waiting for the health checks", CYAN, 1.6),
    ("    ok  all services healthy; brain-assist reaches the model endpoint", GREEN, 0.7),
    ("==> Database schema: applying the 26 migrations of a new database", CYAN, 1.2),
    ("    ok  database schema is up to date", GREEN, 0.6),
    ("==> 6/6 Smoke checks", CYAN, 0.5),
    ("    ok  dashboard /", GREEN, 0.25),
    ("    ok  brain-assist /health/deep: ok", GREEN, 0.25),
    ("    ok  chat model=fake-chat: 'ok'", GREEN, 0.25),
    ("    ok  embeddings model=fake-embed 1024 dims", GREEN, 0.25),
    ("    ok  memory write -> search -> delete (user=alice)", GREEN, 0.7),
    ("==> 7/7 Hardening REST auth (log -> enforce, with probes and automatic rollback)", CYAN, 1.0),
    ("    ok  REST auth is ENFORCED: no token = 401, internal traffic passes with the service token", GREEN, 1.0),
    ("==> Exposure check (what is reachable from the network)", CYAN, 0.5),
    ("    ok  nothing is published beyond loopback; REST auth is enforced.", GREEN, 0.9),
    ("ERI is running  (45 s)", GREEN, 0.9),
    ("  Open           http://localhost:8769        (dashboard and Chat tab)", FG, 0.9),
    ("  Next steps: ask something in the Chat tab, save a memory, add a task.", FG, 3.0),
]

# Lines of the installer's real output that the storyboard quotes: --check fails if one disappears.
QUOTED = [
    "all services healthy; brain-assist reaches the model endpoint",
    "database schema is up to date",
    "memory write",
    "REST auth is ENFORCED",
    "nothing is published beyond loopback",
    "web chat enabled for this machine",
    "ERI is running",
    "BACK UP",
]


def check() -> int:
    text = (ROOT / "install.sh").read_text() + "".join(p.read_text() for p in (ROOT / "install").glob("*.sh")) \
        + "".join(p.read_text() for p in (ROOT / "install").glob("*.py"))
    missing = [q for q in QUOTED if q not in text]
    for q in missing:
        print("not printed by the installer any more:", q)
    return 1 if missing else 0


def render() -> None:
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype("/usr/share/fonts/TTF/DejaVuSansMono.ttf", 15)
    rows = (H - 2 * PAD) // LINE
    holds_total = sum(h for _, _, h in STORY)
    scale = TARGET_S / holds_total
    frames, durations = [], []
    shown = []
    for text, colour, hold in STORY:
        shown.append((text, colour))
        img = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(img)
        for i, (t, c) in enumerate(shown[-rows:]):
            d.text((PAD, PAD + i * LINE), t, font=font, fill=c)
        d.rectangle((0, H - 4, W * len(shown) // len(STORY), H), fill=GREEN)
        frames.append(img.quantize(colors=16, method=Image.Quantize.MEDIANCUT))
        durations.append(int(hold * scale * 1000))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(OUT, save_all=True, append_images=frames[1:], duration=durations, loop=0, optimize=True, disposal=1)
    print(f"{OUT.relative_to(ROOT)}: {len(frames)} frames, {sum(durations) / 1000:.1f} s, {OUT.stat().st_size // 1024} KiB")


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(check())
    render()
