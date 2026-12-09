#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Build a cue pack (SPEC §41) with YOUR voice, in any language.

A cue pack is the set of short spoken phrases the assistant pill plays on the
phone («Good morning.», «One moment.», «All done.», «That didn't work.»). It is a
directory of audio files plus an `earcons.json` manifest, served by brain-assist
from `EARCONS_DIR` (see docs/operate/voices.md).

This script renders the phrases through any OpenAI-compatible speech endpoint
(`POST {base-url}/audio/speech`), so the voice is whatever your server speaks
with. For each phrase it renders several takes, optionally listens to each take
with an OpenAI-compatible transcription endpoint
(`POST {stt-url}/audio/transcriptions`) and keeps the take that says the phrase
best, trims the silence at both ends, normalises the loudness with `ffmpeg`
(mp3 out) and writes the manifest, with the `text` of every cue so that the
server can strip a cue that leaks into a voice turn (SPEC §41.5).

    python3 make_cue_pack.py --base-url http://localhost:8000/v1 --voice alice \\
        --lang en --out ./my-cues --takes 4 --stt-url http://localhost:8000/v1

    python3 make_cue_pack.py ... --dry-run            # print the plan, call nothing

Phrases come from `cue-phrases/<lang>.json` (it, en, fr, de, es ship with the
repo) or from `--phrases FILE`: copy one and change the sentences.

Standard library only; `ffmpeg` is used when it is on the PATH (without it the
best take is kept as it is, as a .wav, and the script says so).
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
PHRASES_DIR = os.path.join(HERE, "cue-phrases")

# The pack format of brain-assist/assist/earcons.py (SPEC §41.1).
EVENTS: Tuple[str, ...] = ("greet", "ack", "done", "error")
DAY_PARTS: Tuple[str, ...] = ("morning", "afternoon", "evening", "night")
FILE_PREFIX = {"greet": "greet", "ack": "ack", "done": "done", "error": "error"}
MAX_FILE_BYTES = 2 * 1024 * 1024        # the server drops a bigger file
MAX_TEXT = 200                           # the server keeps 200 characters of a cue's text
MANIFEST = "earcons.json"
SAFE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
# Silence below this level is trimmed at both ends. Loudness is normalised in two
# passes (measure, then a linear gain): the one-pass mode misjudges a clip this
# short (measured: some cues came out 20 LU too quiet).
TRIM = "silenceremove=start_periods=1:start_silence=0.03:start_threshold=-50dB:detection=peak"
TRIMMED = f"{TRIM},areverse,{TRIM},areverse"
TARGET = "I=-19:TP=-2:LRA=7"     # a little under normal speech: the phone plays cues at 35% by default

SLEEP = time.sleep                       # a test replaces it


class CueError(Exception):
    """A problem the person running the script can fix (bad file, server error)."""


@dataclass
class Cue:
    event: str
    id: str
    text: str
    when: List[str] = field(default_factory=list)

    @property
    def stem(self) -> str:
        return f"{FILE_PREFIX[self.event]}_{self.id}"


@dataclass
class Pack:
    lang: str
    name: str
    cues: List[Cue]


# ── phrases ─────────────────────────────────────────────────────────────────

def phrases_path(lang: str) -> str:
    return os.path.join(PHRASES_DIR, f"{lang.lower()}.json")


def load_phrases(path: str) -> Pack:
    """Read and validate a phrase file. Raises CueError with the reason."""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        raise CueError(f"phrase file not found: {path}")
    except (OSError, ValueError) as e:
        raise CueError(f"phrase file unreadable ({path}): {e}")
    if not isinstance(raw, dict) or not isinstance(raw.get("events"), dict):
        raise CueError(f"{path}: expected an object with an 'events' object")
    cues: List[Cue] = []
    seen: set = set()
    for event, items in raw["events"].items():
        if event not in EVENTS:
            raise CueError(f"{path}: unknown event {event!r} (use {', '.join(EVENTS)})")
        if not isinstance(items, list) or not items:
            raise CueError(f"{path}: event {event!r} needs a non-empty list")
        for item in items:
            if not isinstance(item, dict):
                raise CueError(f"{path}: every cue of {event!r} must be an object")
            cid, text = item.get("id"), item.get("text")
            if not isinstance(cid, str) or not SAFE_ID.match(cid):
                raise CueError(f"{path}: bad cue id {cid!r} (lowercase letters, digits, _ and -)")
            if not isinstance(text, str) or not text.strip():
                raise CueError(f"{path}: cue {event}/{cid} has no text")
            text = text.strip()
            if len(text) > MAX_TEXT:
                raise CueError(f"{path}: cue {event}/{cid} is longer than {MAX_TEXT} characters")
            when = item.get("when", [])
            if isinstance(when, str):
                when = [when]
            if not isinstance(when, list) or any(w not in DAY_PARTS for w in when):
                raise CueError(f"{path}: cue {event}/{cid}: 'when' takes {', '.join(DAY_PARTS)}")
            if (event, cid) in seen:
                raise CueError(f"{path}: duplicate cue {event}/{cid}")
            seen.add((event, cid))
            cues.append(Cue(event, cid, text, list(dict.fromkeys(when))))
    if not cues:
        raise CueError(f"{path}: no cues")
    lang = raw.get("lang") if isinstance(raw.get("lang"), str) else ""
    name = raw.get("name") if isinstance(raw.get("name"), str) else ""
    return Pack(lang or os.path.splitext(os.path.basename(path))[0], name, cues)


# ── HTTP ────────────────────────────────────────────────────────────────────

def _check_url(url: str, what: str) -> str:
    parts = urllib.parse.urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise CueError(f"{what} must be an http(s) URL, got {url!r}")
    return url.rstrip("/")


def _post(url: str, data: bytes, headers: Dict[str, str], timeout: float, retries: int = 2) -> bytes:
    last = ""
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            body = e.read()[:200].decode("utf-8", "replace")
            last = f"HTTP {e.code} {body}"
            if 400 <= e.code < 500 and e.code != 429:      # our mistake: retrying will not help
                break
        except (urllib.error.URLError, OSError, ValueError) as e:
            last = f"{type(e).__name__}: {e}"
        if attempt < retries:
            SLEEP(min(2.0 * (attempt + 1), 6.0))
    raise CueError(f"{url}: {last}")


def _auth(api_key: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def speak(base_url: str, api_key: str, model: str, voice: str, text: str, timeout: float) -> bytes:
    """One take: the audio (wav) the server says `text` with."""
    body = json.dumps({"model": model, "voice": voice, "input": text, "response_format": "wav"}).encode()
    headers = {"Content-Type": "application/json", **_auth(api_key)}
    data = _post(f"{base_url}/audio/speech", body, headers, timeout)
    if len(data) < 64:
        raise CueError(f"{base_url}/audio/speech returned {len(data)} bytes: not audio")
    return data


def transcribe(stt_url: str, api_key: str, model: str, lang: str, audio: bytes, timeout: float) -> str:
    """What the transcription endpoint hears in `audio`."""
    boundary = uuid.uuid4().hex
    parts: List[bytes] = []
    fields = {"model": model, "response_format": "json"}
    if lang:
        fields["language"] = lang.split("-")[0].lower()
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="take.wav"\r\n'
                  f"Content-Type: audio/wav\r\n\r\n").encode() + audio + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}", **_auth(api_key)}
    raw = _post(f"{stt_url}/audio/transcriptions", b"".join(parts), headers, timeout)
    try:
        text = json.loads(raw).get("text", "")
    except ValueError:
        raise CueError(f"{stt_url}/audio/transcriptions did not return JSON")
    return text if isinstance(text, str) else ""


# ── choosing a take ─────────────────────────────────────────────────────────

def _norm(text: str) -> str:
    """Lowercase, no accents, only letters and digits: what a listener would call equal."""
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w\s]|_", " ", text).split())


def match_score(expected: str, heard: str) -> float:
    """0..1: how much of `expected` was heard, word for word, in order."""
    a, b = _norm(expected), _norm(heard)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def wav_seconds(data: bytes) -> Optional[float]:
    """Length of a PCM wav, tolerant of the «unknown length» headers streaming
    servers write (the sizes in the header are then bogus, the bytes are not)."""
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    pos, rate, channels, bits = 12, 0, 0, 0
    while pos + 8 <= len(data):
        cid = data[pos:pos + 4]
        size = struct.unpack("<I", data[pos + 4:pos + 8])[0]
        if cid == b"fmt " and pos + 24 <= len(data):
            channels, rate = struct.unpack("<HI", data[pos + 10:pos + 16])
            bits = struct.unpack("<H", data[pos + 22:pos + 24])[0]
        elif cid == b"data":
            if not (rate and channels and bits):
                return None
            return (len(data) - (pos + 8)) / float(rate * channels * (bits // 8))
        pos += 8 + size + (size & 1)
    return None


def pick_take(scores: Sequence[Optional[float]], seconds: Sequence[Optional[float]]) -> int:
    """The index of the take to keep.

    With transcripts: the best match; among takes within 0.02 of it, the
    shortest (a stray word or a long tail is the usual defect of a bad take).
    Without: the take whose length is closest to the median length (an outlier
    is the usual defect)."""
    n = len(seconds)
    if n == 0:
        raise CueError("no takes")
    secs = [s if s is not None else float("inf") for s in seconds]
    if all(s is not None for s in scores):
        best = max(scores)                                        # type: ignore[type-var]
        close = [i for i, s in enumerate(scores) if s >= best - 0.02]   # type: ignore[operator]
        return min(close, key=lambda i: (secs[i], i))
    known = [s for s in seconds if s is not None]
    if not known:
        return 0
    med = statistics.median(known)
    return min(range(n), key=lambda i: (abs(secs[i] - med) if seconds[i] is not None else float("inf"), i))


# ── ffmpeg ──────────────────────────────────────────────────────────────────

def _ffmpeg(ffmpeg: str, wav: bytes, af: str, dest: str) -> "subprocess.CompletedProcess[bytes]":
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-y", "-i", "pipe:0", "-af", af]
    cmd += ["-ac", "1", "-c:a", "libmp3lame", "-b:a", "96k", dest] if dest else ["-f", "null", "-"]
    try:
        return subprocess.run(cmd, input=wav, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise CueError(f"ffmpeg failed to start: {e}")


def _measured(stderr: bytes) -> Optional[Dict[str, str]]:
    """The numbers loudnorm prints (as JSON) at the end of its first pass."""
    text = stderr.decode("utf-8", "replace")
    start = text.rfind("{")
    if start < 0:
        return None
    try:
        m = json.loads(text[start:text.index("}", start) + 1])
    except ValueError:
        return None
    keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if not all(k in m for k in keys) or any(str(m[k]).strip("-").lower() in ("inf", "nan") for k in keys):
        return None
    return {k: str(m[k]) for k in keys}


def encode(ffmpeg: str, wav: bytes, dest: str) -> None:
    """Trim both ends, normalise the loudness (two passes), mono mp3."""
    first = _ffmpeg(ffmpeg, wav, f"{TRIMMED},loudnorm={TARGET}:print_format=json", "")
    m = _measured(first.stderr) if first.returncode == 0 else None
    if m is None:
        raise CueError("the take is silent or ffmpeg could not measure it: "
                       + first.stderr.decode("utf-8", "replace").strip()[-200:])
    norm = (f"loudnorm={TARGET}:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
            f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:"
            f"offset={m['target_offset']}:linear=true")
    r = _ffmpeg(ffmpeg, wav, f"{TRIMMED},{norm},apad=pad_dur=0.05", dest)
    if r.returncode != 0 or not os.path.isfile(dest) or os.path.getsize(dest) == 0:
        raise CueError("ffmpeg failed: " + r.stderr.decode("utf-8", "replace").strip()[-300:])


# ── the pack ────────────────────────────────────────────────────────────────

def manifest(name: str, cues: Sequence[Cue], files: Dict[Tuple[str, str], str]) -> Dict[str, Any]:
    """The `earcons.json` of the cues that were built (a cue without a file is left out)."""
    events: Dict[str, List[Dict[str, Any]]] = {}
    for ev in EVENTS:
        for c in cues:
            name_ = files.get((c.event, c.id))
            if c.event != ev or not name_:
                continue
            entry: Dict[str, Any] = {"file": name_, "text": c.text}
            if c.when:
                entry["when"] = c.when
            events.setdefault(ev, []).append(entry)
    return {"name": name[:80], "events": events}


def coverage_warnings(cues: Sequence[Cue]) -> List[str]:
    """Things that make a pack play less than the person expects (SPEC §41.1, §41.5)."""
    out: List[str] = []
    greet = [c for c in cues if c.event == "greet"]
    if greet:
        for part in DAY_PARTS:
            if not any((not c.when) or part in c.when for c in greet):
                out.append(f"no greeting for the {part}: the pill stays silent when it opens then")
    for c in cues:
        if len(_norm(c.text).replace(" ", "")) < 8:
            out.append(f"{c.event}/{c.id} ({c.text!r}) is shorter than 8 letters: the server cannot "
                       "strip it from a transcript if it leaks into the microphone")
    return out


def run(args: argparse.Namespace, out=print) -> int:
    pack = load_phrases(args.phrases or phrases_path(args.lang))
    cues = pack.cues
    ffmpeg = None if args.no_ffmpeg else shutil.which("ffmpeg")
    name = args.name or pack.name or f"Cues ({pack.lang})"
    takes = max(1, args.takes)
    stt = bool(args.stt_url)
    dest = os.path.abspath(args.out)
    for w in coverage_warnings(cues):
        out(f"warning: {w}")

    if args.dry_run:
        out(f"[dry run] pack {name!r}, language {args.lang}, voice {args.voice!r}, output {dest}")
        out(f"[dry run] {len(cues)} cues x {takes} takes = {len(cues) * takes} speech requests"
            + (f", {len(cues) * takes} transcription requests" if stt else ", no transcription (no --stt-url)"))
        out("[dry run] " + (f"ffmpeg: {ffmpeg} (trim + loudness + mp3)" if ffmpeg
                            else "ffmpeg not used: the best take is kept as .wav, untrimmed"))
        for c in cues:
            tag = f" when={','.join(c.when)}" if c.when else ""
            out(f"[dry run] {c.stem}.{'mp3' if ffmpeg else 'wav'}  {c.text!r}{tag}")
        if os.path.exists(os.path.join(dest, MANIFEST)):
            out(f"[dry run] {MANIFEST} exists there: --force would be needed (the old one is kept as a backup)")
        return 0

    base = _check_url(args.base_url, "--base-url")
    stt_url = _check_url(args.stt_url, "--stt-url") if stt else ""
    key = _read_key(args)
    stt_key = key
    old = os.path.join(dest, MANIFEST)
    if os.path.exists(old):
        if not args.force:
            raise CueError(f"{old} already exists: pick another --out, or pass --force "
                           "(the old manifest is kept as a backup)")
        shutil.copy2(old, f"{old}.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    os.makedirs(dest, exist_ok=True)
    if ffmpeg is None:
        out("warning: no ffmpeg: keeping the best take as .wav, without trimming or loudness "
            "normalisation (install ffmpeg for a better pack)")

    files: Dict[Tuple[str, str], str] = {}
    for i, c in enumerate(cues, 1):
        audios: List[bytes] = []
        scores: List[Optional[float]] = []
        for t in range(takes):
            audio = speak(base, key, args.tts_model, args.voice, c.text, args.timeout)
            audios.append(audio)
            if stt:
                heard = transcribe(stt_url, stt_key, args.stt_model, args.lang, audio, args.timeout)
                scores.append(match_score(c.text, heard))
            else:
                scores.append(None)
        secs = [wav_seconds(a) for a in audios]
        k = pick_take(scores, secs)
        fname = f"{c.stem}.{'mp3' if ffmpeg else 'wav'}"
        path = os.path.join(dest, fname)
        if ffmpeg:
            encode(ffmpeg, audios[k], path)
        else:
            with open(path, "wb") as f:
                f.write(audios[k])
        size = os.path.getsize(path)
        if size > MAX_FILE_BYTES:
            os.remove(path)
            out(f"[{i}/{len(cues)}] {fname}: {size} bytes is over the {MAX_FILE_BYTES} limit of a cue, skipped")
            continue
        files[(c.event, c.id)] = fname
        shown = ", ".join("-" if s is None else f"{s:.2f}" for s in scores)
        out(f"[{i}/{len(cues)}] {fname}  take {k + 1}/{takes}  match [{shown}]  {c.text!r}")
    man = manifest(name, cues, files)
    with open(os.path.join(dest, MANIFEST), "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=2)
        f.write("\n")
    built = sum(len(v) for v in man["events"].values())
    out(f"wrote {built} cues and {MANIFEST} to {dest}")
    if built < len(cues):
        return 1
    return 0


def _read_key(args: argparse.Namespace) -> str:
    if args.api_key_file:
        try:
            with open(args.api_key_file, encoding="utf-8") as f:
                return f.read().strip()
        except OSError as e:
            raise CueError(f"--api-key-file unreadable: {e}")
    return args.api_key or ""


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Render a cue pack (SPEC §41) with your own voice through an OpenAI-compatible speech endpoint.")
    p.add_argument("--base-url", default="", help="speech endpoint base, e.g. http://localhost:8000/v1 (required unless --dry-run)")
    p.add_argument("--api-key", default="", help="bearer token, if the endpoint wants one (visible in the process list: prefer --api-key-file)")
    p.add_argument("--api-key-file", default="", help="file holding the bearer token")
    p.add_argument("--voice", default="alloy", help="the voice name the endpoint knows (default: alloy)")
    p.add_argument("--tts-model", default="tts-1", help="speech model name sent to the endpoint (default: tts-1)")
    p.add_argument("--lang", default="en", help="language of the phrases (it, en, fr, de, es ship with the repo); also the transcription hint")
    p.add_argument("--phrases", default="", help="your own phrase file (JSON, see cue-phrases/en.json); default: cue-phrases/<lang>.json")
    p.add_argument("--takes", type=int, default=3, help="takes per phrase (default 3)")
    p.add_argument("--stt-url", default="", help="transcription endpoint base: the take that says the phrase best is kept")
    p.add_argument("--stt-model", default="whisper-1", help="transcription model name (default: whisper-1)")
    p.add_argument("--out", required=True, help="directory to write the pack to (NOT your live EARCONS_DIR until you have listened)")
    p.add_argument("--name", default="", help="pack name shown in the app (default: from the phrase file)")
    p.add_argument("--timeout", type=float, default=120.0, help="seconds per request (default 120)")
    p.add_argument("--no-ffmpeg", action="store_true", help="do not use ffmpeg even if it is installed (keeps .wav)")
    p.add_argument("--force", action="store_true", help="write into a directory that already has an earcons.json (the old one is backed up)")
    p.add_argument("--dry-run", action="store_true", help="print what would be done, call nothing, write nothing")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parser().parse_args(argv)
    if not args.dry_run and not args.base_url:
        print("error: --base-url is required (or use --dry-run)", file=sys.stderr)
        return 2
    try:
        return run(args)
    except CueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
