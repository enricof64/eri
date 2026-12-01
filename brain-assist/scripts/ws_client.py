#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Client WebSocket di prova per /v1/assist/ws (SPEC 1.3).

    python3 ws_client.py --url ws://127.0.0.1:8790/v1/assist/ws \
        [--token-file F] [--text "Quali luci sono accese?"] \
        [--say "Che tempo fa domani a Parigi?"] [--cancel-after-audio] [--rounds 2]

--say sintetizza la frase con pocket-tts (TTS_URL), la ricampiona a 16 kHz e
la manda come audio del telefono: e' il percorso voce completo
(STT -> LLM -> TTS). Misura, lato client, dal momento in cui l'"utente ha
finito di parlare" (audio_end) al primo frame audio di risposta.
Richiede il pacchetto `websockets` e `httpx`.
"""
import argparse
import os
import array
import asyncio
import io
import json
import time
import wave
from typing import Optional

import httpx
import websockets

TIMER = {"name": "set_timer", "description": "Avvia un timer sul telefono",
         "parameters": {"type": "object", "properties": {"seconds": {"type": "integer"}},
                        "required": ["seconds"]}, "risk": "low"}


def resample_16k(pcm: bytes, rate: int) -> bytes:
    src = array.array("h", pcm)
    if rate == 16000:
        return pcm
    n = int(len(src) * 16000 / rate)
    out = array.array("h", bytes(2 * n))
    step = rate / 16000
    for i in range(n):
        x = i * step
        j = int(x)
        f = x - j
        a = src[j]
        b = src[j + 1] if j + 1 < len(src) else a
        out[i] = int(a + (b - a) * f)
    return out.tobytes()


async def synth(text: str, tts_url: str) -> bytes:
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post(f"{tts_url}/audio/speech", json={
            "model": "tts-1", "voice": os.environ.get("TTS_VOICE", "giovanni"), "input": text,
            "response_format": "wav"})
        r.raise_for_status()
    w = wave.open(io.BytesIO(r.content))
    return resample_16k(w.readframes(w.getnframes()), w.getframerate())


def speech_end(pcm: bytes, frame: int = 512) -> int:
    """Byte offset just after the last 32 ms window louder than -42 dBFS."""
    import math
    s = array.array("h", pcm[: len(pcm) - len(pcm) % 2])
    end = 0
    for i in range(0, len(s), frame):
        w = s[i:i + frame]
        rms = math.sqrt(sum(x * x for x in w) / max(1, len(w))) / 32768.0
        if rms > 0 and 20 * math.log10(rms) > -42:
            end = (i + len(w)) * 2
    return end


async def _drop(task) -> None:
    """Cancel a pending `ws.recv()` and wait for it, or the next recv fails."""
    task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass


async def phone_audio(ws, pcm: bytes, turn_id: str, early: bool, res: dict,
                      end_ms: int = 640, complete_ms: int = 416, incomplete_ms: int = 960,
                      pause_ms: int = 160) -> float:
    """Like the phone (SPEC §1.3, §161): 32 ms frames in real time, the VAD
    endpoint after `end_ms` of silence; with `early`, `audio_pause` after
    `pause_ms` of silence and the server's `endpoint` hint shortening (or
    lengthening) the wait. Returns the perf_counter of the end of speech."""
    frame = 1024                                     # 512 samples
    voiced = pcm[:speech_end(pcm)]
    await ws.send(json.dumps({"type": "audio_start", "turn_id": turn_id}))
    t = time.perf_counter()
    hint_task = asyncio.ensure_future(ws.recv()) if early else None
    for i in range(0, len(voiced), frame):
        await ws.send(voiced[i:i + frame])
        if hint_task is not None and hint_task.done():      # partials while speaking: dropped
            hint_task = asyncio.ensure_future(ws.recv())
        t += 0.032
        await asyncio.sleep(max(0.0, t - time.perf_counter()))
    t_end = time.perf_counter()
    wait, silence, paused = end_ms, 0, False
    while silence < wait:
        await ws.send(bytes(frame))
        silence += 32
        if early and not paused and silence >= pause_ms:
            await ws.send(json.dumps({"type": "audio_pause", "turn_id": turn_id}))
            paused = True
        if hint_task is not None and hint_task.done():
            m = json.loads(hint_task.result())
            hint_task = asyncio.ensure_future(ws.recv())
            if m.get("type") == "endpoint":
                await _drop(hint_task)
                hint_task = None
                res["hint"] = (m.get("complete"), silence)
                wait = complete_ms if m.get("complete") else incomplete_ms
        t += 0.032
        await asyncio.sleep(max(0.0, t - time.perf_counter()))
    if hint_task is not None:
        await _drop(hint_task)
    res["endpoint_ms"] = round((time.perf_counter() - t_end) * 1000)
    return t_end


async def turn(ws, kind: str, payload, turn_id: str, cancel_after_audio=False,
               action_ok=True, phone: Optional[str] = None) -> dict:
    t0 = time.perf_counter()
    res = {"first_delta": None, "first_audio": None, "audio_bytes": 0, "text": "",
           "transcript": None, "actions": [], "status": []}
    t_speech = None
    if kind == "text":
        await ws.send(json.dumps({"type": "text", "turn_id": turn_id, "text": payload}))
    elif phone:
        t_speech = await phone_audio(ws, payload, turn_id, phone == "early", res)
        t0 = time.perf_counter()
        await ws.send(json.dumps({"type": "audio_end", "turn_id": turn_id}))
    else:
        await ws.send(json.dumps({"type": "audio_start", "turn_id": turn_id}))
        for i in range(0, len(payload), 3200):          # 100 ms frames
            await ws.send(payload[i:i + 3200])
        t0 = time.perf_counter()                         # end of speech
        await ws.send(json.dumps({"type": "audio_end", "turn_id": turn_id}))
    while True:
        m = await asyncio.wait_for(ws.recv(), timeout=60)
        now = round((time.perf_counter() - t0) * 1000)
        if isinstance(m, bytes):
            if res["first_audio"] is None:
                res["first_audio"] = now
                if t_speech is not None:
                    res["speech_end_to_audio"] = round((time.perf_counter() - t_speech) * 1000)
                if cancel_after_audio:
                    await ws.send(json.dumps({"type": "cancel", "turn_id": turn_id}))
                    res["cancel_sent"] = now
            res["audio_bytes"] += len(m)
            continue
        d = json.loads(m)
        ty = d.get("type")
        if ty == "text_delta" and res["first_delta"] is None:
            res["first_delta"] = now
        elif ty == "transcript":
            res["transcript"] = d["text"]
        elif ty == "status":
            res["status"].append(d["text"])
        elif ty == "text_done":
            res["text"] = d["text"]
        elif ty == "device_action":
            res["actions"].append((d["name"], d["args"], now))
            await ws.send(json.dumps({"type": "action_result", "id": d["id"], "ok": action_ok,
                                      "result": {"started": True}}))
        elif ty == "error":
            res.setdefault("errors", []).append(d)
        elif ty == "done":
            res["done"] = now
            res["timings"] = d.get("timings")
            res["cancelled"] = d.get("cancelled")
            if cancel_after_audio:
                # no more audio frames must arrive after the cancel
                try:
                    extra = await asyncio.wait_for(ws.recv(), timeout=1.5)
                    res["after_cancel"] = "bytes" if isinstance(extra, bytes) else json.loads(extra).get("type")
                except asyncio.TimeoutError:
                    res["after_cancel"] = None
            return res


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="ws://127.0.0.1:8790/v1/assist/ws")
    ap.add_argument("--token-file", default=os.getenv("BRAIN_ASSIST_TOKEN_FILE", "test-token"))
    ap.add_argument("--tts-url", default="http://pocket-tts-proxy:8000/v1")
    ap.add_argument("--text", action="append", default=[])
    ap.add_argument("--say", action="append", default=[])
    ap.add_argument("--cancel-after-audio", action="store_true")
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--no-tts", action="store_true")
    ap.add_argument("--think-ms", type=int, default=1500)
    ap.add_argument("--timings", action="store_true", help="print the server's full `timings`")
    ap.add_argument("--partials", action="store_true", help="hello.partials, like the Assist pill (SPEC §91)")
    ap.add_argument("--phone", choices=["legacy", "early"], default=None,
                    help="send --say audio like the phone, in real time with its endpoint: "
                         "`legacy` = fixed 640 ms silence, `early` = SPEC §161 pause + hint")
    a = ap.parse_args()
    import sys
    token = (sys.stdin.read() if a.token_file == "-" else open(a.token_file).read()).strip()
    audios = {s: await synth(s, a.tts_url) for s in a.say}
    async with websockets.connect(a.url, additional_headers={"Authorization": f"Bearer {token}"},
                                  max_size=None) as ws:
        await ws.send(json.dumps({"type": "hello", "device_id": "ws-client", "app_version": "dev",
                                  "lang": "it", "mode": "app", "device_tools": [TIMER],
                                  "tts": not a.no_tts, "audio_format": "pcm16_16k",
                                  "partials": a.partials}))
        print("ready:", json.loads(await ws.recv()))
        # The user opens the Assist and then speaks: in that second and a half the server
        # caches the prompt prefix (prewarm). Without waiting we
        # measure the worst case (turn and prewarm racing on the GPU).
        await asyncio.sleep(a.think_ms / 1000)
        n = 0
        for r in range(a.rounds):
            for t in a.text:
                n += 1
                res = await turn(ws, "text", t, f"t{n}", a.cancel_after_audio)
                show(r, "text", t, res)
            for s in a.say:
                n += 1
                res = await turn(ws, "audio", audios[s], f"t{n}", a.cancel_after_audio, phone=a.phone)
                show(r, "voice", s, res)
                if a.timings:
                    print("      timings=" + json.dumps(res.get("timings"), ensure_ascii=False))


def show(r, kind, q, res):
    t = res.get("timings") or {}
    print(f"[{r}] {kind:5s} {q!r}\n      transcript={res['transcript']!r} first_delta={res['first_delta']}ms "
          f"FIRST_AUDIO={res['first_audio']}ms done={res.get('done')}ms audio={res['audio_bytes'] / 48000:.1f}s "
          f"actions={res['actions']} status={res['status']}\n      server: stt={t.get('stt')} "
          f"llm_first_token={t.get('llm_first_token')} llm={[(x['ms'], x.get('cached_tokens')) for x in t.get('llm', [])]} "
          f"to_action={t.get('to_device_action')} device_rt={t.get('device_roundtrip')} "
          f"tts_first_piece={t.get('tts_first_piece')} tts_first_audio={t.get('tts_first_audio')} total={t.get('total')}\n      text={res['text'][:120]!r}"
          + (f"\n      PHONE endpoint_wait={res.get('endpoint_ms')}ms hint={res.get('hint')} "
             f"SPEECH_END_TO_FIRST_AUDIO={res.get('speech_end_to_audio')}ms" if 'endpoint_ms' in res else "")
          + (f"\n      cancelled={res.get('cancelled')} after_cancel={res.get('after_cancel')}" if 'cancel_sent' in res else "")
          + (f"\n      errors={res['errors']}" if res.get("errors") else ""))


if __name__ == "__main__":
    asyncio.run(main())
