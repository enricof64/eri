# SPDX-License-Identifier: MPL-2.0
"""scripts/voice/make_cue_pack.py: the pack builder (docs/operate/voices.md).

A fake OpenAI-compatible server on loopback stands in for the speech and the
transcription endpoints; the manifest is checked with the server's own reader
(`assist.voice.earcons`), so a pack this script writes is a pack brain-assist serves."""
import hashlib
import importlib.util
import json
import math
import os
import shutil
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SCRIPT = os.path.join(ROOT, "scripts", "voice", "make_cue_pack.py")
LANGS = ("it", "en", "fr", "de", "es")


def _load():
    spec = importlib.util.spec_from_file_location("make_cue_pack", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["make_cue_pack"] = mod          # dataclasses look the module up by name
    spec.loader.exec_module(mod)
    return mod


mcp = _load()


def make_wav(seconds, freq, rate=8000, bogus_header=False):
    n = int(rate * seconds)
    pcm = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / rate))) for i in range(n))
    size = 0x7FFFFFFF if bogus_header else 36 + len(pcm)       # streaming servers write an «unknown length»
    head = (b"RIFF" + struct.pack("<I", size) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
            + b"data" + struct.pack("<I", 0x7FFFFFFF if bogus_header else len(pcm)))
    return head + pcm


class Fake:
    """Speech + transcription on loopback. Take number `good` of every phrase is
    transcribed correctly; the other takes are heard as something else."""

    def __init__(self, good=1, fail=False, bad_transcripts=False):
        self.good, self.fail, self.counts = good, fail, {}
        self.heard = {}                      # audio bytes -> transcript
        self.speech, self.transcriptions, self.auth = 0, 0, []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                outer.auth.append(self.headers.get("Authorization"))
                if outer.fail:
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b"boom")
                    return
                if self.path.endswith("/audio/speech"):
                    outer.speech += 1
                    req = json.loads(body)
                    text = req["input"]
                    k = outer.counts.get(text, 0)
                    outer.counts[text] = k + 1
                    freq = 200 + int(hashlib.md5(text.encode()).hexdigest()[:3], 16) % 600
                    audio = make_wav(0.3 + 0.1 * k, freq, bogus_header=True)
                    outer.heard[audio] = text if k == outer.good else "something else entirely"
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/wav")
                    self.end_headers()
                    self.wfile.write(audio)
                elif self.path.endswith("/audio/transcriptions"):
                    outer.transcriptions += 1
                    # a short take is a prefix of a longer one (same tone, same header): the longest match is it
                    hit = [(len(a), t) for a, t in outer.heard.items() if a in body]
                    text = max(hit)[1] if hit else ""
                    out = json.dumps({"text": text}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(out)
                else:
                    self.send_response(404)
                    self.end_headers()

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def fake():
    made = []

    def make(**kw):
        f = Fake(**kw)
        made.append(f)
        return f

    yield make
    for f in made:
        f.close()


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(mcp, "SLEEP", lambda s: None)


def args(tmp_path, fake_url="", **kw):
    argv = ["--out", str(tmp_path / "pack"), "--lang", "en", "--takes", "3"]
    if fake_url:
        argv += ["--base-url", fake_url]
    for k, v in kw.items():
        argv += [f"--{k.replace('_', '-')}"] + ([] if v is True else [str(v)])
    return mcp.parser().parse_args(argv)


def pack_with_earcons(path, monkeypatch):
    from assist.voice import earcons
    monkeypatch.setenv("EARCONS_DIR", str(path))
    return earcons, earcons.load_pack()


# ── the phrase sets that ship ───────────────────────────────────────────────

@pytest.mark.parametrize("lang", LANGS)
def test_shipped_phrases_are_valid_and_complete(lang):
    pack = mcp.load_phrases(mcp.phrases_path(lang))
    assert pack.lang == lang and pack.name
    assert {c.event for c in pack.cues} == set(mcp.EVENTS)
    assert len({(c.event, c.id) for c in pack.cues}) == len(pack.cues)
    # whatever the hour, some greeting can play; every cue is long enough for the echo filter (SPEC §41.5)
    assert mcp.coverage_warnings(pack.cues) == []


def test_bad_phrase_files_are_refused(tmp_path):
    def attempt(obj):
        p = tmp_path / "p.json"
        p.write_text(json.dumps(obj))
        with pytest.raises(mcp.CueError):
            mcp.load_phrases(str(p))
    attempt({"events": {"party": [{"id": "a", "text": "Hello there."}]}})
    attempt({"events": {"greet": []}})
    attempt({"events": {"greet": [{"id": "../x", "text": "Hello there."}]}})
    attempt({"events": {"greet": [{"id": "a", "text": " "}]}})
    attempt({"events": {"greet": [{"id": "a", "text": "Hello there.", "when": ["brunch"]}]}})
    attempt({"events": {"greet": [{"id": "a", "text": "Hi there."}, {"id": "a", "text": "Hello there."}]}})
    attempt({"nothing": 1})
    with pytest.raises(mcp.CueError):
        mcp.load_phrases(str(tmp_path / "missing.json"))


def test_coverage_warns_about_silent_hours_and_short_cues():
    cues = [mcp.Cue("greet", "m", "Good morning.", ["morning"]), mcp.Cue("ack", "k", "OK.")]
    w = mcp.coverage_warnings(cues)
    assert any("afternoon" in x for x in w) and any("shorter than 8 letters" in x for x in w)


# ── choosing a take ─────────────────────────────────────────────────────────

def test_match_score_ignores_case_accents_and_punctuation():
    assert mcp.match_score("Ho finito.", "ho finito") == 1.0
    assert mcp.match_score("Qualcosa è andato storto.", "qualcosa e andato storto") == 1.0
    assert mcp.match_score("One moment.", "won moment please") < 0.9
    assert mcp.match_score("One moment.", "") == 0.0


def test_pick_take_prefers_the_best_match_then_the_shortest():
    assert mcp.pick_take([0.5, 1.0, 0.7], [1.0, 2.0, 1.0]) == 1
    assert mcp.pick_take([1.0, 0.99, 0.6], [2.0, 1.2, 1.0]) == 1      # near-equal: the shorter one
    # no transcripts: the length closest to the median wins (an outlier is the usual defect)
    assert mcp.pick_take([None, None, None], [1.0, 1.1, 4.0]) == 1
    with pytest.raises(mcp.CueError):
        mcp.pick_take([], [])


def test_wav_seconds_reads_unknown_length_headers():
    data = make_wav(0.5, 300, bogus_header=True)
    assert abs(mcp.wav_seconds(data) - 0.5) < 0.01
    assert abs(mcp.wav_seconds(make_wav(0.25, 300)) - 0.25) < 0.01
    assert mcp.wav_seconds(b"not a wav at all, just some bytes" * 4) is None


# ── a full run against the fake server ──────────────────────────────────────

def test_dry_run_calls_nothing_and_writes_nothing(tmp_path, capsys):
    rc = mcp.main(["--out", str(tmp_path / "pack"), "--lang", "it", "--dry-run", "--takes", "2",
                   "--stt-url", "http://127.0.0.1:1/v1"])
    out = capsys.readouterr().out
    assert rc == 0 and not (tmp_path / "pack").exists()
    assert "[dry run]" in out and "greet_buongiorno" in out and "22 speech requests" in out


def test_base_url_is_required_without_dry_run(tmp_path, capsys):
    assert mcp.main(["--out", str(tmp_path / "pack")]) == 2
    assert "--base-url" in capsys.readouterr().err


def test_run_keeps_the_best_take_and_writes_a_pack_brain_assist_reads(tmp_path, fake, monkeypatch):
    f = fake(good=1)
    key = tmp_path / "key"
    key.write_text("sk-test\n")
    rc = mcp.main(["--out", str(tmp_path / "pack"), "--lang", "en", "--takes", "3", "--base-url", f.url,
                   "--stt-url", f.url, "--no-ffmpeg", "--api-key-file", str(key), "--voice", "alice"])
    assert rc == 0
    n = len(mcp.load_phrases(mcp.phrases_path("en")).cues)
    assert f.speech == n * 3 and f.transcriptions == n * 3
    assert set(f.auth) == {"Bearer sk-test"}
    man = json.loads((tmp_path / "pack" / "earcons.json").read_text())
    assert set(man["events"]) == set(mcp.EVENTS)
    # the kept file is take 2 (index 1): the one the fake transcribed correctly, 0.4 s long
    first = man["events"]["greet"][0]
    audio = (tmp_path / "pack" / first["file"]).read_bytes()
    assert abs(mcp.wav_seconds(audio) - 0.4) < 0.01 and f.heard[audio] == first["text"]
    # the server's own reader accepts the pack: files, texts, time-of-day tags
    earcons, view = pack_with_earcons(tmp_path / "pack", monkeypatch)
    assert view is not None and set(view["events"]) == set(mcp.EVENTS)
    assert "Good morning." in earcons.cue_texts()
    morning = next(x for x in view["events"]["greet"] if x["file"] == first["file"])
    assert morning["when"] == ["morning"]
    assert all("when" not in x for x in view["events"]["ack"])


def test_run_without_a_transcription_endpoint_still_builds_a_pack(tmp_path, fake, monkeypatch):
    f = fake(good=0)
    rc = mcp.main(["--out", str(tmp_path / "pack"), "--lang", "fr", "--takes", "2", "--base-url", f.url,
                   "--no-ffmpeg"])
    assert rc == 0 and f.transcriptions == 0
    _, view = pack_with_earcons(tmp_path / "pack", monkeypatch)
    assert view is not None and len(view["events"]["done"]) == 2


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_run_with_ffmpeg_writes_small_trimmed_mp3(tmp_path, fake, monkeypatch):
    f = fake(good=2)
    rc = mcp.main(["--out", str(tmp_path / "pack"), "--lang", "de", "--takes", "3", "--base-url", f.url,
                   "--stt-url", f.url])
    assert rc == 0
    names = sorted(p.name for p in (tmp_path / "pack").iterdir() if p.suffix == ".mp3")
    assert "greet_guten_morgen.mp3" in names and len(names) == 11
    for p in (tmp_path / "pack").glob("*.mp3"):
        assert 0 < p.stat().st_size < mcp.MAX_FILE_BYTES
    _, view = pack_with_earcons(tmp_path / "pack", monkeypatch)
    assert view is not None and view["events"]["error"][0]["file"].endswith(".mp3")


def test_existing_manifest_needs_force_and_is_backed_up(tmp_path, fake):
    f = fake()
    pack = tmp_path / "pack"
    pack.mkdir()
    (pack / "earcons.json").write_text('{"name": "mine", "events": {}}')
    argv = ["--out", str(pack), "--lang", "es", "--takes", "1", "--base-url", f.url, "--no-ffmpeg"]
    assert mcp.main(argv) == 2 and f.speech == 0
    assert (pack / "earcons.json").read_text() == '{"name": "mine", "events": {}}'
    assert mcp.main(argv + ["--force"]) == 0
    assert list(pack.glob("earcons.json.bak-*")) and json.loads((pack / "earcons.json").read_text())["events"]


def test_server_errors_are_reported_not_raised(tmp_path, fake, capsys):
    f = fake(fail=True)
    rc = mcp.main(["--out", str(tmp_path / "pack"), "--lang", "en", "--takes", "1", "--base-url", f.url, "--no-ffmpeg"])
    assert rc == 2 and "HTTP 500" in capsys.readouterr().err
    assert mcp.main(["--out", str(tmp_path / "p2"), "--base-url", "ftp://nope", "--no-ffmpeg"]) == 2


def test_a_cue_is_never_shown_to_the_phone_as_more_than_the_manifest_says():
    man = mcp.manifest("Pack", [mcp.Cue("ack", "a", "Right away."), mcp.Cue("ack", "b", "One moment.")],
                       {("ack", "a"): "ack_a.mp3"})        # b failed to build: left out
    assert man == {"name": "Pack", "events": {"ack": [{"file": "ack_a.mp3", "text": "Right away."}]}}


def test_loudnorm_measurements_are_read_from_ffmpeg_output():
    out = b'[Parsed_loudnorm_0 @ 0x1] \n{\n\t"input_i" : "-31.20",\n\t"input_tp" : "-12.00",\n\t"input_lra" : "0.80",\n' \
          b'\t"input_thresh" : "-41.50",\n\t"output_i" : "-19.1",\n\t"target_offset" : "0.10"\n}\n'
    m = mcp._measured(out)
    assert m == {"input_i": "-31.20", "input_tp": "-12.00", "input_lra": "0.80", "input_thresh": "-41.50",
                 "target_offset": "0.10"}
    assert mcp._measured(b"no json here") is None
    silent = out.replace(b"-31.20", b"-inf")
    assert mcp._measured(silent) is None          # a silent take is an error, not a pack entry
