# SPDX-License-Identifier: MPL-2.0
"""WebSocket /v1/assist/ws (SPEC 1.3) — the Assist's main path (P1).

One connection = one session. The receive loop never blocks on a turn: the
turn runs in a separate task, so `cancel` (barge-in) and `action_result`
arrive even while the model is speaking.

Voice: the model's text arrives streaming, is cut into sentences and each
sentence goes to synthesis as soon as it is complete (one queue, one worker: the audio comes out
in the right order). Outgoing audio: PCM16 mono 24 kHz in binary frames, between
`audio_start` and `audio_end`. Incoming audio: PCM16 mono 16 kHz.
"""
from __future__ import annotations

import asyncio
import os
import io
import json
import logging
import re
import time
import wave
from typing import Any, Awaitable, Callable, Dict, Optional

from fastapi import WebSocket, WebSocketDisconnect

from .. import __version__, attachments, config, lifecycle, llm, longjob, memory_end, orchestrator, ratelimit, spaces, suspended, turns, vision, warmcache
from . import earcons, live_stt, livebus, lowdata, cue as voice_cue, metrics as voice_metrics, rt as voice_rt
from .. import desktops
from . import speech_text, style as voice_style
from .. import ephemeral
from .. import share as share_mod
from .. import pill_profiles
from ..history import service as history
from ..auth import PROXY_SECRET_HEADER, Principal, cross_site, principal_from_headers, proxy_secret, set_peer, verify_token
from .. import secret_card
from ..errors import ApiError
from ..lang import default_lang

log = logging.getLogger("brain-assist.ws")

IN_RATE = 16000
OUT_RATE = 24000
MAX_AUDIO_BYTES = IN_RATE * 2 * 60          # 60 s of speech
_BOUNDARY = re.compile(r"[.!?…]+[\"'»)]*(?=\s|$)|\n+")
# "Weak" boundaries (colon, semicolon): used only if the piece is
# already long enough to sound natural on its own.
_SOFT = re.compile(r"[:;](?=\s)")
MIN_SOFT = 25
_URLS = re.compile(r"https?://\S+")
_STRIP = re.compile(r"\[\d{1,3}\]|[*_#`>|~]+|https?://\S+")   # [n]: citations (§37.1)
# SPEC §161: announced in `ready.features`; a phone sends these only when listed
# SPEC §224: `first_audio` is the phone telling when the answer's first sample played
FEATURES = ("audio_pause", "played", "first_audio", "ephemeral", "greet")


def pcm_to_wav(pcm: bytes, rate: int = IN_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def split_sentences(buf: str, force_len: int = 90) -> tuple:
    """Returns (complete sentences, remainder). If a boundary is missing but the text is
    already long, cuts at the last comma: the first long sentence must not
    delay the first audio (measured: with the cut at 160 characters the first
    audio of the weather arrived 1 s after the first token)."""
    out = []
    while True:
        if buf.lstrip().startswith("|"):
            # a table row (SPEC §892): only a whole line is a piece, never a cut inside a cell
            nl = buf.find("\n")
            if nl < 0:
                return out, buf
            piece, buf = buf[:nl].strip(), buf[nl + 1:]
            if piece:
                out.append(piece)
            continue
        m = _BOUNDARY.search(buf)
        soft = _SOFT.search(buf)
        if soft and soft.start() >= MIN_SOFT and (not m or soft.start() < m.start()):
            m = soft
        if not m:
            break
        cut = m.end()
        piece = buf[:cut].strip()
        buf = buf[cut:]
        if piece:
            out.append(piece)
    if len(buf) > force_len and "," in buf[40:]:
        cut = buf.rindex(",") + 1
        out.append(buf[:cut].strip())
        buf = buf[cut:]
    return out, buf


class WavStripper:
    """pocket-tts sends a WAV even when streaming: the header is skipped
    (up to the `data` chunk) and samples are kept 2-byte aligned."""

    def __init__(self):
        self.head = b""
        self.done = False
        self.carry = b""

    def feed(self, chunk: bytes) -> bytes:
        if not self.done:
            self.head += chunk
            i = self.head.find(b"data")
            if i < 0 or len(self.head) < i + 8:
                if len(self.head) <= 4096:
                    return b""
                self.done, chunk = True, self.head      # not a WAV: already PCM
            else:
                self.done, chunk = True, self.head[i + 8:]
            self.head = b""
        data = self.carry + chunk
        if len(data) % 2:
            self.carry, data = data[-1:], data[:-1]
        else:
            self.carry = b""
        return data


class Speaker:
    """Coda di frasi -> TTS in streaming -> frame binari al client.

    Writes through the turn (`turns.TurnRun`), not the socket: a chat turn
    can outlive its connection (SPEC §16.8), and then the audio is dropped."""

    def __init__(self, out: "turns.TurnRun", turn_id: str, t0: float, enabled: bool):
        self.out, self.turn_id, self.t0, self.enabled = out, turn_id, t0, enabled
        self.q: asyncio.Queue = asyncio.Queue()
        self.buf = ""
        self.started = False
        self.first_audio_ms: Optional[int] = None
        # SPEC §224: ms from t0 when the model's first text arrived (numbers only)
        self.first_delta_ms: Optional[int] = None
        self.sentences = 0
        # SPEC §161: (text, audio ms) of each piece sent, in order — what the
        # user heard when they talk over the end of the answer (`played`)
        self.pieces: list = []
        self._first = True
        # ms from t0 when the first piece went to the TTS (the breakdown of
        # `tts_first_audio`: text wait vs voice synthesis)
        self.first_piece_ms: Optional[int] = None
        self._label_re: Optional["re.Pattern"] = None
        self.task = asyncio.create_task(self._worker()) if enabled else None

    def hide_labels(self, names: list) -> None:
        """The next text carries «{agent}: » labels (a relayed specialist answer, SPEC §154): shown, never said."""
        names = [n for n in names if n]
        self._label_re = re.compile(r"(?m)^(?:%s): " % "|".join(re.escape(n) for n in names)) if names else None

    def feed(self, delta: str) -> None:
        if self._label_re is not None and delta:
            delta, self._label_re = self._label_re.sub("", delta), None
        if self.first_delta_ms is None and delta:
            self.first_delta_ms = round((time.perf_counter() - self.t0) * 1000)
        if not self.enabled:
            return
        self.buf += delta
        if self._first and not self.buf.lstrip().startswith("|"):
            # SPEC §161: the first piece goes as soon as it can stand alone
            # (the TTS renders a piece whole before its first byte)
            cut = voice_rt.first_piece(self.buf)
            m = _BOUNDARY.search(self.buf)
            if cut is not None and (m is None or m.end() > len(cut[0])):
                self._first = False
                self.q.put_nowait(cut[0])
                self.buf = cut[1]
        parts, self.buf = split_sentences(self.buf)
        if parts:
            self._first = False
        for p in parts:
            self.q.put_nowait(p)

    async def finish(self) -> None:
        if not self.enabled:
            return
        if self.buf.strip():
            self.q.put_nowait(self.buf.strip())
        self.buf = ""
        self.q.put_nowait(None)
        # asyncio.wait, not `await self.task`: a voice cancelled because the
        # client went away must not cancel the turn that is waiting for it.
        await asyncio.wait([self.task])
        if not self.task.cancelled() and self.task.exception() is not None:
            raise self.task.exception()

    def cancel(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()

    async def _synth(self, text: str, out: asyncio.Queue, sem: asyncio.Semaphore,
                     piece: Optional[list] = None) -> None:
        """Sintetizza una frase e mette i pezzi PCM in `out` (None = fine,
        un'eccezione = errore da propagare). `piece` = [text, ms] grows with
        the audio made for it."""
        strip = WavStripper()
        try:
            async for chunk in llm.speech_stream(text, fmt="wav", lang=default_lang()):
                pcm = strip.feed(chunk)
                if pcm:
                    if piece is not None:
                        piece[1] += voice_rt.pcm_ms(len(pcm), OUT_RATE)
                    out.put_nowait(pcm)
            out.put_nowait(None)
        except Exception as e:  # noqa: BLE001 — la consegna al lettore decide
            out.put_nowait(e)
        finally:
            sem.release()

    async def _worker(self) -> None:
        """At most two sentences in synthesis together (the one playing and the
        next): pocket-tts on loaded CPU runs at 0.6-0.7x real time, and
        three sentences in parallel go from 18.8 s to 12.8 s (measured on
        2026-10-06). The audio still comes out in the order of the sentences."""
        sem = asyncio.Semaphore(2)
        order: asyncio.Queue = asyncio.Queue()
        jobs: list = []

        async def put(sent: str) -> None:
            """One piece to the voice."""
            text = _STRIP.sub(" ", sent).strip()
            if not re.search(r"\w", text):
                return
            # SPEC §853.5: the engine gets the spoken form of the RAW piece (a table
            # row, a citation marker, «~» are only recognisable before `_STRIP`)
            spoken = speech_text.speakable(_URLS.sub(" ", sent), default_lang())
            if not re.search(r"\w", spoken):
                return
            self.sentences += 1
            if self.first_piece_ms is None:
                self.first_piece_ms = round((time.perf_counter() - self.t0) * 1000)
            oq: asyncio.Queue = asyncio.Queue()
            await sem.acquire()
            # SPEC §853: `pieces` keeps the WRITTEN text (what is stored and what
            # `heard_until` splits); only the engine gets the spoken form.
            piece = [text, 0]
            self.pieces.append(piece)
            jobs.append(asyncio.create_task(
                self._synth(spoken, oq, sem, piece)))
            order.put_nowait(oq)

        async def feeder() -> None:
            # SPEC §892: the lines of a markdown table arrive one piece each. They are held until the table
            # ends, then spoken as sentences with the header and the separator consumed: read one by one
            # the header would be spoken as if it were a row.
            table: list = []

            async def flush() -> None:
                rows, table[:] = list(table), []
                for line in speech_text.table_sentences(rows, speech_text.table_max_rows()):
                    await put(line)

            while True:
                sent = await self.q.get()
                if sent is not None and speech_text.is_table_line(sent.strip()):
                    table.append(sent.strip())
                    continue
                if table:
                    await flush()
                if sent is None:
                    break
                await put(sent)
            order.put_nowait(None)

        feed = asyncio.create_task(feeder())
        try:
            while True:
                oq = await order.get()
                if oq is None:
                    break
                while True:
                    item = await oq.get()
                    if item is None:
                        break
                    if isinstance(item, Exception):
                        raise item
                    if not self.started:
                        self.started = True
                        self.first_audio_ms = round((time.perf_counter() - self.t0) * 1000)
                        await self.out.emit({"type": "audio_start", "turn_id": self.turn_id,
                                             "sample_rate": OUT_RATE})
                    await self.out.send_bytes(item)
        except ApiError as e:
            await self.out.emit({"type": "error", "turn_id": self.turn_id,
                                 "code": e.code, "message": e.message})
        finally:
            feed.cancel()
            for t in jobs:
                t.cancel()
            if self.started:
                try:
                    await self.out.emit({"type": "audio_end", "turn_id": self.turn_id})
                except Exception:  # noqa: BLE001 — connessione gia' chiusa
                    pass


class Conn:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.lock = asyncio.Lock()
        self.p: Optional[Principal] = None
        self.sess: Optional[orchestrator.Session] = None
        self.tts = True
        self.context: Dict[str, Any] = {}
        self.audio: Optional[bytearray] = None
        self.audio_turn = ""
        # SPEC §91: `hello.partials` — tentative `transcript` (final:false) while speaking
        self.partials = False
        self.live: Optional[live_stt.LivePartials] = None
        # SPEC §161: the early transcript taken at the user's first pause
        # (`audio_pause`): (turn_id, audio bytes it covers, task -> text)
        self.early: Optional[tuple] = None
        # SPEC §161: the last spoken answer, for `played` (barge-in after done)
        self.spoken: Optional[dict] = None
        self.turn_task: Optional[asyncio.Task] = None
        self.turn_id = ""
        self.speaker: Optional[Speaker] = None
        # The turn this connection drives or is attached to (SPEC §16.8).
        self.run: Optional[turns.TurnRun] = None
        self.client = "assist"
        # image (P3) waiting for its turn: (turn_id, TurnImage)
        self.image: Optional[tuple] = None
        # Share with ERI: complete files waiting for the turn, and the one
        # arriving in pieces (file_start/file_chunk/file_end). Memory only.
        self.files: list = []                       # [(turn_id, Attachment)]
        self.upload: Optional[attachments.Upload] = None
        self.prewarm: Optional[asyncio.Task] = None
        # SPEC §224: shadow counters of the partials of the voice turn being
        # spoken; `first_audio` of the phone that came before `done`; the
        # stored answer of the last voice turn, to patch a later `first_audio`
        self.shadow: Optional[voice_metrics.Shadow] = None
        self.first_audio: Dict[str, int] = {}
        self.last_voice: Optional[tuple] = None          # (turn_id, message_id)
        self.endpoint_hint: Optional[tuple] = None       # (turn_id, complete?) sent by start_early
        # Conversation history (SPEC §16): conversation explicitly continued
        # (hello or a `text`/`audio_end` with `conversation_id`).
        self.conversation_id: Optional[str] = None
        # SPEC §26.3: the client is on screen (`view {visible}`), and the
        # approval requests shown here that this client can approve.
        self.viewing = True
        self.shown_approvals: set = set()
        # the spoken opening of a call (`greet`) is given once per connection
        self.greeted = False
        # LOW-DATA profile (spec 1004): `standard` = PCM both ways; `low` = Opus packets, one per binary message.
        # The codecs belong to the CONNECTION (a turn can re-attach to another one), never to the turn.
        self.audio_profile = lowdata.STANDARD
        # the reason of the outbound call this connection answered (spec 1006); "" = none
        self.call_reason = ""
        self.enc: Optional["lowdata.OpusEncoder"] = None
        self.dec: Optional["lowdata.OpusDecoder"] = None

    async def send(self, obj: dict) -> None:
        async with self.lock:
            if self.audio_profile == lowdata.LOW:
                t = obj.get("type")
                if t == "audio_start":
                    # a new answer: a fresh encoder (no state from the last one), and the client is told the codec
                    self._new_encoder()
                    up = lowdata.PROFILES[lowdata.LOW]["down"]
                    obj = {**obj, "codec": up["codec"], "sample_rate": up["rate"], "bitrate": up["bitrate"],
                           "frame_ms": up["frame_ms"]}
                elif t == "audio_end" and self.enc is not None:
                    for pkt in self.enc.flush():        # the tail of the answer, BEFORE the end marker
                        await self.ws.send_bytes(pkt)
                    self.enc = None
            await self.ws.send_text(json.dumps(obj, ensure_ascii=False))

    def _new_encoder(self) -> None:
        d = lowdata.PROFILES[lowdata.LOW]["down"]
        self.enc = lowdata.OpusEncoder(d["rate"], d["bitrate"], d["frame_ms"])

    async def send_bytes(self, data: bytes) -> None:
        async with self.lock:
            if self.audio_profile == lowdata.LOW:
                if self.enc is None:
                    self._new_encoder()
                for pkt in self.enc.feed(data):         # PCM 24 kHz in, one Opus packet per message out
                    await self.ws.send_bytes(pkt)
                return
            await self.ws.send_bytes(data)

    def decode_audio(self, packet: bytes) -> bytes:
        """Incoming binary message -> PCM16 16 kHz for `conn.audio`. `standard`: as it came. `low`: one Opus packet
        (ValueError on a bad one)."""
        if self.audio_profile != lowdata.LOW:
            return packet
        if self.dec is None:
            self.dec = lowdata.OpusDecoder(IN_RATE)
        return self.dec.decode(packet)

    # ── turni ───────────────────────────────────────────────────────────────
    def start(self, turn_id: str, factory: Callable[["turns.TurnRun"], Awaitable[None]],
              user_text: str = "") -> None:
        from .. import research_live
        if research_live.is_research(self.run) and not self.run.finished:
            # SPEC §76.5: a new message does not stop a live Deep Research;
            # it goes on detached and lands in the chat when it ends.
            if self.run.conn is self:
                self.run.detach()
            self.turn_task = None
        self._interrupt_note()
        self.cancel_turn()
        if self.run is not None:
            self.run.pending = None
        self.turn_id = turn_id
        run = turns.TurnRun(turn_id, self.p.user_id if self.p else "", self.client, user_text,
                            person=spaces.person(self.p) if self.p else "",
                            space=spaces.notify_space(self.p) if self.p else None)
        run.conn, run.sess = self, self.sess
        if self.sess is not None and self.sess.ephemeral:
            run.background = False         # SPEC §713: the socket closing cancels the turn, nothing is notified
        self.run = run
        self.turn_task = run.task = asyncio.create_task(self.guard(run, factory))

    def attach(self, run: "turns.TurnRun") -> dict:
        """Take over a turn still running for this user (SPEC §16.8). Returns
        the snapshot to send FIRST: from here on the turn writes here."""
        snap = run.snapshot()
        run.conn = self
        self.run, self.turn_id, self.turn_task, self.speaker = run, run.turn_id, run.task, None
        self.conversation_id = run.conversation_id
        return snap

    def leave(self) -> None:
        """The socket closed. A chat turn carries on detached; any other turn
        (Assist: a disconnect is a barge-in) is cancelled."""
        run = self.run
        if run is not None and run.background and not run.finished:
            if run.conn is self:
                run.detach()
            return
        self._interrupt_note()
        self.cancel_turn()
        self.stop_partials()

    def start_partials(self, turn_id: str) -> None:
        """SPEC §91: tentative transcripts of the voice turn being spoken."""
        self.stop_partials()
        livebus.voice_listening(self.p, turn_id)    # SPEC §221
        ms = config.settings().stt_partials_ms
        if not self.partials or ms <= 0 or self.audio is None:
            return

        async def emit(text: str) -> None:
            if self.audio_turn == turn_id and self.audio is not None:
                if self.shadow is not None:
                    self.shadow.observe(text)
                await self.send({"type": "transcript", "turn_id": turn_id, "text": text, "final": False})

        async def stt(pcm: bytes) -> str:
            return await llm.transcribe_partial(pcm_to_wav(pcm), "partial.wav", default_lang(),
                                                person=spaces.person(self.p) if self.p else None)

        self.live = live_stt.LivePartials(self.audio, emit, stt, interval_s=ms / 1000).start()

    def stop_partials(self) -> Optional[asyncio.Task]:
        """Stops the partials; the returned task (if any) ends when the last
        one in flight is gone, so the final can be sent after it."""
        live, self.live = self.live, None
        return asyncio.create_task(live.stop()) if live is not None else None

    # ── SPEC §161: early transcript at the first pause ─────────────────────
    def start_early(self, turn_id: str) -> None:
        """The phone heard the user pause (`audio_pause`): transcribe what
        arrived so far, now. If nothing but silence follows, it is the final
        transcript (no STT wait at `audio_end`); it also says whether the
        sentence reads as finished (`endpoint`), so the phone can close the
        turn sooner, or wait longer."""
        self.drop_early()
        if self.audio is None or self.audio_turn != turn_id or not config.settings().voice_early_stt:
            return
        n = len(self.audio) - len(self.audio) % 2
        pcm = bytes(self.audio[:n])
        if voice_rt.sound_ms(pcm) < voice_rt.EARLY_MIN_SOUND_MS:
            # SPEC §174: a pause before the user said anything (leading
            # silence, noise): nothing to transcribe yet, the partials go on
            log.info("audio_pause %s ignored: no voice yet in %d ms of audio", turn_id[:40], n // 32)
            return
        # the partials (§91) pause with the user: one transcription at a time
        # on the STT, and this one is the one that matters now
        self.stop_partials()

        async def run() -> str:
            ts = time.perf_counter()
            text = await llm.transcribe_speech(pcm_to_wav(pcm), "turn.wav", default_lang(), "audio/wav",
                                               person=spaces.person(self.p) if self.p else None)
            if self.p is not None:
                text = earcons.strip_cue_echo(self.p, text)
            ms = round((time.perf_counter() - ts) * 1000)
            if self.audio is not None and self.audio_turn == turn_id and self.early and self.early[2] is task:
                if self.partials and text:
                    await self.send({"type": "transcript", "turn_id": turn_id, "text": text, "final": False})
                hint = voice_rt.utterance_complete(text)
                self.endpoint_hint = (turn_id, hint)
                if hint is not None:
                    await self.send({"type": "endpoint", "turn_id": turn_id, "complete": hint, "stt_ms": ms})
            return text

        task = asyncio.create_task(run())
        # an early transcript nobody waits for (dropped, socket closed) must not
        # leave «exception never retrieved» behind
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
        self.early = (turn_id, n, task, time.perf_counter())

    def drop_early(self, turn_id: str = "") -> None:
        early = self.early
        if early is None or (turn_id and early[0] != turn_id):
            return
        self.early = None
        if not early[2].done():
            early[2].cancel()

    def take_early(self, turn_id: str, audio: bytes) -> Optional[tuple]:
        """The early transcript task, when it is still valid for this
        `audio_end`: same turn, and only silence after it (else None)."""
        early, self.early = self.early, None
        if early is None:
            return None
        if early[0] != turn_id or not voice_rt.quiet_after(audio, early[1]):
            if not early[2].done():
                early[2].cancel()
            return None
        return early

    def remember_spoken(self, run: "turns.TurnRun", sp: "Speaker", res: Any) -> None:
        """SPEC §161: what was spoken of this answer, piece by piece, so a
        `played` after `done` can mark the stored answer as interrupted."""
        if not sp.pieces or not res.message_id:
            self.spoken = None
            return
        self.spoken = {"turn_id": run.turn_id, "message_id": res.message_id,
                       "pieces": [(t, ms) for t, ms in sp.pieces], "text": res.text,
                       "sess": run.sess or self.sess}

    def cancel_turn(self) -> bool:
        busy = self.turn_task is not None and not self.turn_task.done()
        if busy:
            self.turn_task.cancel()
        if self.speaker:
            busy = busy or bool(self.speaker.task and not self.speaker.task.done())
            self.speaker.cancel()
        return busy

    def _interrupt_note(self) -> None:
        """SPEC §16.8: a turn PAUSED on a phone action whose connection is
        gone (socket closed, barge-in, explicit cancel) still records its
        request. A running turn takes the same note from its cancel
        (``orchestrator._run_guarded``); never twice."""
        run, sess = self.run, self.sess
        if run is None or run.pending is None or sess is None or sess.pending is None:
            return
        orchestrator.note_interrupted(sess.pending)

    async def wait_stopped(self, timeout: float = 2.0) -> None:
        """After a cancel: waits for the turn and the voice to be really stopped, so that
        `audio_end` reaches the client BEFORE `done`, not after."""
        tasks = [t for t in (self.turn_task, self.speaker.task if self.speaker else None)
                 if t is not None and not t.done()]
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)

    async def guard(self, run: "turns.TurnRun", factory) -> None:
        status, err = "done", None
        if self.sess is not None and self.sess.ephemeral:
            ephemeral.QUIET.set(True)       # SPEC §713.8: this task's logs (the STT lines run before `start_turn`) carry no text
        try:
            await factory(run)
        except asyncio.CancelledError:
            status, err = "error", "cancelled"
            if run.background and lifecycle.draining():
                # SPEC §217: cut by the restart, not by the person: `turn_state`
                # says `interrupted` (the app offers a retry) and no push goes
                status, err, run.notify_detached = "error", "interrupted", False
        except ApiError as e:
            status, err = "error", e.code
            await run.emit({"type": "error", "turn_id": run.turn_id, "code": e.code,
                            "message": e.message})
        except Exception as e:  # noqa: BLE001
            log.exception("turno %s fallito", run.turn_id)
            status, err = "error", "internal"
            await run.emit({"type": "error", "turn_id": run.turn_id, "code": "internal",
                            "message": type(e).__name__})
        if run.pending is None or err is not None:
            run.pending = None
            await turns.finish(run, status, err)

    def take_image(self, turn_id: str) -> Optional["vision.TurnImage"]:
        """The image arrives BEFORE `text`/`audio_end` of the same turn.
        One from another turn has been left orphaned: it is thrown away."""
        pend, self.image = self.image, None
        if pend is None:
            return None
        tid, img = pend
        if tid and turn_id and tid != turn_id:
            log.info("immagine del turno %s scartata (arrivato il turno %s)", tid, turn_id)
            return None
        return img

    def take_files(self, turn_id: str) -> list:
        """Files arrived BEFORE `text`/`audio_end` of the same turn; those
        of another turn are orphans and are thrown away (like the images)."""
        pend, self.files = self.files, []
        keep = [a for tid, a in pend if not (tid and turn_id and tid != turn_id)]
        if len(keep) != len(pend):
            log.info("%d file di un altro turno scartati", len(pend) - len(keep))
        return keep

    async def submit_desktop_result(self, run: "turns.TurnRun", msg: dict) -> None:
        """The answer to a `computer.*` action (from the desktop's socket, a timeout or a lost device) resumes the turn
        exactly like an `action_result` of the phone, with the same duplicate guards."""
        aid = str(msg.get("id", ""))
        if run.finished or run.pending is None or aid in run.acting or aid in run.acted:
            return
        st = getattr(run.sess or self.sess, "pending", None)
        if st is not None and (aid not in st.awaiting or aid in st.results):
            return
        run.acting.add(aid)
        self.turn_task = run.task = asyncio.create_task(self.guard(run, lambda r: self.resume_with(r, msg)))

    async def run_text_turn(self, run: "turns.TurnRun", turn_id: str, text: str, t0: float,
                            stt_ms: Optional[int] = None,
                            image: Optional["vision.TurnImage"] = None,
                            files: Optional[list] = None,
                            parent_id: Optional[str] = None,
                            model: Optional[str] = None,
                            agent_id: Optional[str] = None,
                            ask_answer: Optional[dict] = None,
                            mode: Optional[str] = None,
                            image_model: Optional[str] = None,
                            agent_draft: Optional[dict] = None,
                            thinking: Optional[bool] = None,
                            reasoning_level: Optional[str] = None,
                            share: Optional[dict] = None,
                            reply_to: Optional[str] = None,
                            style: Any = None) -> None:
        assert self.p and self.sess
        # SPEC §165: the share mark is THIS turn's, never the connection's context
        turn_ctx = {**self.context, "share": share} if share is not None else (self.context or None)
        # SPEC §892: a spoken turn of a chat client with the voice on is a LIVE conversation (per turn, never kept)
        from .. import prompt  # function-local: the import-cycle ratchet
        if stt_ms is not None and self.tts and voice_style.mode_of(
                run.client, "voice", True, prompt.style_for(run.client)) == voice_style.LIVE:
            turn_ctx = {**(turn_ctx or {}), voice_style.CONTEXT_KEY: True}
        sp = Speaker(run, turn_id, t0, self.tts and run.conn is not None)
        self.speaker = run.speaker = sp

        async def on_delta(d: str) -> None:
            await run.emit({"type": "text_delta", "turn_id": turn_id, "delta": d})
            sp.feed(d)

        async def on_status(s: str) -> None:
            await run.emit({"type": "status", "turn_id": turn_id, "text": s})

        on_delta.relayed = sp.hide_labels  # type: ignore[attr-defined]

        # SPEC §189.30: the dialer's pill — closed server set, phone tools only
        prof = pill_profiles.of(turn_ctx)
        async with self.sess.lock:
            res = await orchestrator.start_turn(
                self.p, self.sess, text, turn_ctx, model=model, on_delta=on_delta,
                allowed_tools=prof.server_tools if prof else None,
                device_allowed=prof.device_tools if prof else None,
                on_status=on_status, turn_id=turn_id, t0=t0,
                extra_timings=_stt_timings(run, stt_ms), image=image,
                files=files, conversation_id=self.conversation_id, parent_id=parent_id,
                input_kind="voice" if stt_ms is not None else "text", agent_id=agent_id,
                client=run.client,
                on_event=run.emit, ask_answer=ask_answer, mode=mode, image_model=image_model,
                agent_draft=agent_draft,
                thinking=thinking, reasoning_level=reasoning_level, reply_to=reply_to, style=style)
        await self._after(run, res, sp, on_delta, on_status)

    async def _after(self, run: "turns.TurnRun", res, sp: Speaker, on_delta, on_status) -> None:
        turn_id = run.turn_id
        if res.device_actions:
            # il turno resta sospeso: riprende in resume_with() (set BEFORE
            # sending: a reply may arrive while the next one is being sent)
            run.pending = (sp, on_delta, on_status)
            for a in res.device_actions:
                if desktops.is_computer(a.get("name", "")):
                    # the person's computer answers on its own socket (desktops.py), never on this one
                    await desktops.dispatch(self, run, a)
                    continue
                await run.emit({"type": "device_action", **a, "turn_id": turn_id})
            return
        # SPEC §893: the pill's answer that deserves the full chat gets the `handoff` object and, on the wire only
        # (shown and spoken once, never stored, never in the prompt), one short suggestion line
        from .. import chat_handoff  # function-local: the import-cycle ratchet
        handoff = None
        shown = res.text
        if run.client == chat_handoff.PILL_CLIENT:
            handoff = chat_handoff.build(res.conversation_id, res.text, run.user_text, res.artifacts, res.steps)
            if (handoff and handoff["suggest"] and chat_handoff.enabled() and res.text.strip()
                    and not res.ask and not res.confirm and not res.secret_card and not res.mail_card):
                line = chat_handoff.hint(self.p)
                shown = f"{res.text.rstrip()}\n\n{line}"
                handoff["hint"] = line
                await on_delta(f"\n\n{line}")
        await run.emit({"type": "text_done", "turn_id": turn_id, "text": shown})
        await sp.finish()
        if handoff and handoff.get("hint"):
            # the stored answer has no hint: its spoken pieces must not either (`played` splits the stored text)
            hint_text = handoff["hint"]
            while sp.pieces and sp.pieces[-1][0] in hint_text:
                sp.pieces.pop()
        self.remember_spoken(run, sp, res)
        t = dict(res.timings)
        t["tts_first_audio"] = sp.first_audio_ms
        t["tts_first_piece"] = sp.first_piece_ms
        t["tts_sentences"] = sp.sentences
        t["total"] = round((time.perf_counter() - sp.t0) * 1000)
        if self.sess:
            self.sess.last_timings = t
        done = {"type": "done", "turn_id": turn_id,
                "expect_followup": res.text.rstrip().endswith("?") or bool(res.confirm),
                "timings": t}
        if res.conversation_id:
            done["conversation_id"] = res.conversation_id
        if handoff:
            done["handoff"] = handoff
        if res.message_id:                  # a temporary chat's answer has a session-local id (`e-…`, SPEC §713.15)
            done["message_id"] = res.message_id
        if res.confirm:
            done["confirm"] = res.confirm
        if res.artifacts:
            done["artifacts"] = res.artifacts
        if res.citations:
            done["citations"] = res.citations
        if res.sources:             # SPEC §37.1
            done["sources"] = res.sources
        if res.ask:
            done["ask"] = res.ask
            done["expect_followup"] = True
        if res.mail_card:           # SPEC §263: the editable email card (with its nonce, for the client)
            done["mail_card"] = res.mail_card
        if res.secret_card:         # the secure setup card (id + nonce, for the client only)
            done["secret_card"] = res.secret_card
            done["expect_followup"] = True
        if res.timers:
            done["timers"] = res.timers
        if res.context:             # SPEC §34: context usage for the ring
            done["context"] = res.context
        await run.emit(done)
        self.record_voice(run, res, sp, t)

    def record_voice(self, run: "turns.TurnRun", res, sp: Speaker, t: dict) -> None:
        """SPEC §224: the timeline of a voice turn, numbers only, on the stored
        answer (`meta.voice`). Best effort: never touches the turn."""
        try:
            extra = getattr(run, "voice", None) or {}
            voice_metrics.persist_speaker(getattr(res, "conversation_id", None), run.turn_id, extra.get("speaker"))
            shadow = extra.pop("shadow_obj", None)      # once: a resumed turn comes back here
            if shadow is not None:
                extra["shadow"] = shadow.finish(run.user_text, extra.get("t0")) or None
            if "stt" not in t or not res.message_id or not voice_metrics.enabled():
                return
            voice = voice_metrics.record(
                t, first_delta_ms=sp.first_delta_ms, first_piece_ms=sp.first_piece_ms,
                first_audio_ms=sp.first_audio_ms, vad_tail_ms=extra.get("vad_tail_ms"),
                stt_end_ms=extra.get("stt_end_ms"), endpoint_hint=extra.get("endpoint_hint"),
                client_first_audio_ms=self.first_audio.pop(run.turn_id, None),
                shadow=extra.get("shadow"))
            self.last_voice = (run.turn_id, res.message_id)
            voice_metrics.persist(res.message_id, voice)
        except Exception:  # noqa: BLE001
            log.exception("voice metrics not recorded")

    async def resume_persisted(self, run: "turns.TurnRun", rec: dict, msg: dict) -> None:
        """SPEC §219: the turn a restart suspended, rebuilt from its stored record
        and continued with the phone's answer. Chat/API clients only (nothing is
        spoken); the stream goes to this socket like any turn."""
        assert self.p and self.sess
        sess = self.sess
        run.sess = sess
        cid = str((rec.get("binding") or {}).get("conversation_id") or "")
        sp = Speaker(run, run.turn_id, time.perf_counter(), False)
        self.speaker = run.speaker = sp

        async def on_delta(d: str) -> None:
            await run.emit({"type": "text_delta", "turn_id": run.turn_id, "delta": d})

        async def on_status(s: str) -> None:
            await run.emit({"type": "status", "turn_id": run.turn_id, "text": s})

        st = suspended.rebuild(rec, self.p, sess, run.emit)
        if cid:
            turns.reserve(cid, run)
            await run.emit({"type": "turn_started", "turn_id": run.turn_id, "conversation_id": cid})
        aid = str(msg.get("id", ""))
        sess.pending = st
        run.pending = (sp, on_delta, on_status)
        run.acting.add(aid)
        try:
            async with sess.lock:
                res = await orchestrator.resume_turn(
                    sess, aid, bool(msg.get("ok")), msg.get("result"), msg.get("error"),
                    on_delta=on_delta, on_status=on_status)
        finally:
            run.acting.discard(aid)
            run.acted.add(aid)
        if res.awaiting and not res.device_actions:
            return                                 # more answers to come: the in-memory path now
        run.pending = None
        # the session was born with this turn: the next one reloads its context
        # from the store (prepare_turn does, whenever the history is empty)
        sess.history = []
        await self._after(run, res, sp, on_delta, on_status)

    async def resume_with(self, run: "turns.TurnRun", msg: dict) -> None:
        sess = run.sess or self.sess
        assert sess
        if not run.pending:
            raise ApiError(409, "action.unexpected", "no pending device action")
        sp, on_delta, on_status = run.pending
        aid = str(msg.get("id", ""))
        try:
            async with sess.lock:
                res = await orchestrator.resume_turn(
                    sess, aid, bool(msg.get("ok")), msg.get("result"),
                    msg.get("error"), on_delta=on_delta, on_status=on_status)
        finally:
            run.acting.discard(aid)
            run.acted.add(aid)
        if res.awaiting and not res.device_actions:
            return                                 # mancano altri action_result
        run.pending = None
        await self._after(run, res, sp, on_delta, on_status)


def _stt_timings(run: "turns.TurnRun", stt_ms: Optional[int]) -> Optional[dict]:
    if stt_ms is None:
        return None
    out: Dict[str, Any] = {"stt": stt_ms}
    if run.early_stt_ms is not None:
        out["stt_early"] = run.early_stt_ms     # SPEC §161: head start of the transcript
    return out


async def _voice_extras(conn: Conn, run: "turns.TurnRun", text: str, audio: bytes,
                        shadow: Optional[voice_metrics.Shadow], t0: float) -> None:
    """SPEC §224, before the model starts: how long the phone's VAD waited
    (the silence at the end of the audio), the shadow counters of the partials
    against this final transcript, and the optional `ack_hint` for a turn the
    router knows will call a slow tool. Each part is best effort."""
    try:
        if voice_metrics.enabled():
            ex: Dict[str, Any] = {"vad_tail_ms": voice_metrics.trailing_silence_ms(audio),
                                  "stt_end_ms": round((time.perf_counter() - t0) * 1000)}
            eh = conn.endpoint_hint
            if eh is not None and eh[0] == run.turn_id:
                ex["endpoint_hint"] = eh[1]
            if shadow is not None:      # compared with the final AFTER `done`, off the critical path
                ex["shadow_obj"], ex["t0"] = shadow, t0
            run.voice = ex
    except Exception:  # noqa: BLE001
        log.exception("voice metrics: pre-turn part failed")
    try:
        if voice_cue.enabled() and text.strip() and conn.sess is not None:
            prof = pill_profiles.of(conn.context or None)
            tool = voice_cue.predicted_slow_tool(
                text, list(conn.sess.device_tools),
                prof.server_tools if prof else None, prof.device_tools if prof else None)
            if tool:
                surface = voice_cue.surface_of(run.client, str((conn.context or {}).get("mode") or ""))
                await run.emit({"type": "ack_hint", "turn_id": run.turn_id,
                                "after_ms": voice_cue.after_ms(surface), "tool": tool})
    except Exception:  # noqa: BLE001
        log.exception("ack hint not sent")


async def _first_audio(conn: Conn, turn_id: str, msg: dict) -> None:
    """SPEC §224: `first_audio {turn_id, speech_end_to_first_sample_ms}` — the
    phone measured, with its own clock, from the end of the user's speech to the
    first sample of this turn's answer. Optional: nothing is sent back, an
    unknown turn or a bad number is ignored. It may arrive before `done`
    (kept for `record_voice`) or after (the stored answer is patched)."""
    try:
        n = int(round(float(msg.get("speech_end_to_first_sample_ms"))))
    except (TypeError, ValueError, OverflowError):  # 1e999 / Infinity
        return
    if not (0 <= n <= voice_metrics.MAX_MS) or not turn_id or not voice_metrics.enabled():
        return
    lv = conn.last_voice
    if lv is not None and lv[0] == turn_id:
        voice_metrics.persist(lv[1], {"client_first_audio_ms": n})
    elif conn.run is not None and conn.run.turn_id == turn_id:
        if len(conn.first_audio) > 8:
            conn.first_audio.clear()
        conn.first_audio[turn_id] = n


async def _played(conn: Conn, turn_id: str, msg: dict) -> None:
    """SPEC §161: `played {turn_id, played_ms}` — the user talked over the end
    of an answer the server had already finished: only the first `played_ms`
    of its voice were heard. The stored answer and the session keep what was
    heard and a note that the rest was not, so the next turn does not assume
    the user knows it. Nothing is sent back."""
    sp = conn.spoken
    try:
        played = int(msg.get("played_ms"))
    except (TypeError, ValueError, OverflowError):  # 1e999 / Infinity
        return
    if sp is None or sp["turn_id"] != turn_id or played < 0:
        return
    conn.spoken = None
    cut = voice_rt.heard_until(sp["pieces"], played)
    if cut is None:
        return
    heard, rest = cut
    try:
        history.mark_interrupted(sp["message_id"], heard, rest, played)
    except Exception:  # noqa: BLE001 — a note, never a failure of the socket
        log.exception("played: answer not marked as interrupted")
    sess = sp.get("sess")
    if sess is not None:
        for m in reversed(sess.history):
            if m.get("role") == "assistant" and m.get("_mid") == sp["message_id"]:
                m["content"] = voice_rt.interrupted_text(heard, rest)
                break
    log.info("turn %s: voice interrupted after %d ms (%d of %d chars heard)", turn_id[:40], played,
             len(heard), len(heard) + len(rest))


# Open sockets per person and per address (audit 2026-11-29): a socket costs a session, a task and memory. The per-address
# cap is high on purpose: behind the dashboard's nginx every web user shares the proxy's address.
_OPEN_BY_USER: Dict[str, int] = {}
_OPEN_BY_IP: Dict[str, int] = {}


def _cap(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name) or default))
    except ValueError:
        return default


def _peer(ws: WebSocket) -> str:
    return (ws.client.host if ws.client else "") or "?"


def _take(table: Dict[str, int], key: str, cap: int) -> bool:
    if table.get(key, 0) >= cap:
        return False
    table[key] = table.get(key, 0) + 1
    return True


def _release(table: Dict[str, int], key: str) -> None:
    n = table.get(key, 0) - 1
    if n > 0:
        table[key] = n
    else:
        table.pop(key, None)


async def _hello(ws: WebSocket, header_p: Optional[Principal]) -> tuple:
    raw = await asyncio.wait_for(ws.receive_text(), timeout=15)
    msg = json.loads(raw)
    if not isinstance(msg, dict) or msg.get("type") != "hello":
        raise ApiError(400, "ws.hello_required", "first message must be 'hello'")
    if header_p is None:
        set_peer(ws)
    p = header_p or await verify_token(str(msg.get("token") or ""))
    return p, msg


def _proxied(headers) -> bool:
    """The handshake came through the dashboard's nginx (cookie identity)."""
    return bool(proxy_secret() and headers.get(PROXY_SECRET_HEADER))


async def assist_ws(websocket: WebSocket):
    set_peer(websocket)
    if _proxied(websocket.headers) and cross_site(websocket.headers):
        # SPEC §39.6: a page of another site opening the chat's WebSocket with
        # the user's cookie (no CORS for WebSockets). Refused at the handshake.
        log.warning("ws: cross-site handshake refused (origin %r)",
                    (websocket.headers.get("origin") or "")[:100])
        await websocket.close(code=1008)
        return
    peer = _peer(websocket)
    if not _take(_OPEN_BY_IP, peer, _cap("ASSIST_WS_MAX_PER_IP", 200)):
        log.warning("ws: too many open sockets from one address")
        await websocket.close(code=1013)
        return
    await websocket.accept()
    conn = Conn(websocket)
    user_key = ""
    try:
        # Bearer at the handshake, or the trusted-proxy identity of the web
        # chat (auth.principal_from_headers); else the `hello` token.
        header_p = await principal_from_headers(websocket.headers)
        conn.p, hello = await _hello(websocket, header_p)
        user_key = conn.p.user_id
        if not _take(_OPEN_BY_USER, user_key, _cap("ASSIST_WS_MAX_PER_USER", 20)):
            user_key = ""
            raise ApiError(429, "ws.too_many_connections", "too many open connections for this profile")
        if hello.get("space_id"):
            # SPEC §53: the apps choose the space in `hello` (the web chat in
            # the header); a work space narrows the connection's principal.
            conn.p = await spaces.apply(conn.p, str(hello.get("space_id")))
        # The assistant speaks under the PERSON's own name for the whole connection (the tasks it starts inherit this).
        config.use_person(spaces.person(conn.p))
        eph = hello.get("ephemeral") is True
        if eph:
            # SPEC §713: a temporary chat. A fresh session nobody can name; no conversation, no phone tools. A `space_id`
            # is fine (the apps' sockets add the active one themselves): it only narrows who is asking, as above, and
            # nothing of the chat is written in the space either
            if hello.get("conversation_id"):
                raise ApiError(400, "ephemeral.unsupported", "a temporary chat takes no conversation id")
            # a network drop: the same temporary session may be taken up again while it lives (EPHEMERAL_TTL_S, 5 minutes);
            # `get_session` refuses (404/409) one that is gone or is not temporary, the client then ends the chat
            conn.sess = (orchestrator.get_session(conn.p, str(hello["session_id"]), create=False, ephemeral=True)
                         if hello.get("session_id") else orchestrator.new_ephemeral_session(conn.p))
            # SPEC §713.9: the phone tools the client declares (the client asks the person before it runs one); a resume re-declares them
            orchestrator.set_device_tools(conn.sess, hello.get("device_tools") or [])
        else:
            conn.sess = orchestrator.get_session(conn.p, hello.get("session_id"))
            orchestrator.set_device_tools(conn.sess, hello.get("device_tools") or [])
        # Declared client (`assist`, `chat`, `car`...): the channel of the
        # conversations this connection creates. Default: the side-key Assist.
        client = str(hello.get("client") or "assist").strip().lower()
        conn.sess.client = client if history.CHANNEL_RE.match(client) else "assist"
        conn.client = conn.sess.client
        # SPEC §263: the cards this client can draw (an unknown name is dropped)
        # A temporary chat draws no email card, but may draw the secure setup card (its row lives in memory only).
        conn.sess.cards = tuple(c for c in (hello.get("cards") or []) if c in orchestrator.CARD_KINDS
                                and (not eph or c == "secret"))[:4] \
            if isinstance(hello.get("cards"), list) else ()
        conn.sess.setup = bool(eph and hello.get("setup") is True)
        if hello.get("conversation_id"):
            cid = str(hello["conversation_id"])
            if not turns.owned_by(cid, conn.p.user_id, spaces.person(conn.p)):   # first turn of a new chat
                await history.readable(cid, conn.p)        # 404 if not visible
            conn.conversation_id = cid
        conn.tts = bool(hello.get("tts", True))
        conn.partials = hello.get("partials") is True
        if hello.get("mode"):
            conn.context["mode"] = hello["mode"]
        if (hello.get("audio_format") or "pcm16_16k") != "pcm16_16k":
            raise ApiError(400, "ws.audio_format", "only pcm16_16k is supported")
        # spec 1004: `hello.profile` = "low" asks for the Opus profile; the answer is `ready.audio` (an old client sends
        # nothing, an old server ignores the field: both stay on PCM)
        conn.audio_profile = lowdata.choose(hello.get("profile"))
        # spec 1006: the phone answered an outbound call of the assistant: `hello.call_id` is checked (this person's, still
        # ringing, not expired) and the reason opens the call
        if hello.get("call_id"):
            from .. import assistant_call           # function-local: the import-cycle ratchet
            conn.call_reason = assistant_call.claim(conn.p.user_id, hello.get("call_id")).get("reason") or ""
        if not eph:
            # Prefisso in cache mentre l'utente parla (in background, best effort).
            conn.prewarm = asyncio.create_task(orchestrator.prewarm(
                conn.p, conn.sess, car=conn.context.get("mode") == "car"))
            if conn.tts or conn.partials:       # a voice surface (SPEC §224): warm the calendar reads
                warmcache.warm(conn.p, conn.sess, lambda: orchestrator._exec_tool)
        await conn.send({"type": "ready", "session_id": conn.sess.id,
                         # SPEC §713: the client sends nothing before it reads `ephemeral: true` here. A server that
                         # does not know the flag ignores it and would SAVE the chat: it never says this
                         **({"ephemeral": True} if eph else {}),
                         "conversation_id": conn.conversation_id or conn.sess.conversation_id,
                         "profile": {"user_id": conn.p.user_id,
                                     "display_name": conn.p.display_name},
                         **({"space": conn.p.space.as_dict()} if conn.p.space is not None else {}),
                         "server_version": __version__,
                         # SPEC §161: client messages this server understands beyond §1.3
                         "audio": lowdata.ready_block(conn.audio_profile),
                         "features": (list(FEATURES) + (["secret_card"] if secret_card.enabled() else [])
                                      + (["low_data"] if lowdata.offered() else []))})
        if not eph:
            # SPEC §713: a temporary chat is not «showing» any conversation: no pushes suppressed for the
            # person's other chats, no `turn_state`/`conversation_updated`, no approval cards of another chat
            turns.add_conn(conn)
            await _replay_approvals(conn)
    except (ApiError, asyncio.TimeoutError, ValueError, WebSocketDisconnect) as e:
        if isinstance(e, ApiError):
            try:
                await conn.send({"type": "error", "code": e.code, "message": e.message})
            except Exception:  # noqa: BLE001
                pass
        auth_fail = isinstance(e, ApiError) and e.status_code in (401, 403, 503)
        if conn.sess is not None and conn.sess.ephemeral:
            orchestrator.drop_session(conn.sess.id)
        if user_key:
            _release(_OPEN_BY_USER, user_key)
        _release(_OPEN_BY_IP, peer)
        await _close(websocket, 4401 if auth_fail else 4400)
        return

    try:
        while True:
            m = await websocket.receive()
            if m.get("type") == "websocket.disconnect":
                break
            if conn.sess is not None and conn.sess.ephemeral:
                conn.sess.last = time.time()          # an open temporary chat does not expire while it is used or idle
            if m.get("bytes") is not None:
                if conn.audio is not None:
                    try:
                        chunk = conn.decode_audio(m["bytes"])
                    except ValueError:
                        # one bad packet is dropped, the turn goes on (TCP delivers whole messages: it is not loss)
                        await conn.send({"type": "error", "turn_id": conn.audio_turn,
                                         "code": "audio.bad_packet", "message": "invalid Opus packet"})
                        continue
                    if len(conn.audio) + len(chunk) > MAX_AUDIO_BYTES:
                        conn.audio = None
                        conn.stop_partials()
                        await conn.send({"type": "error", "turn_id": conn.audio_turn,
                                         "code": "audio.too_long", "message": "max 60 s"})
                    else:
                        conn.audio.extend(chunk)
                continue
            try:
                msg = json.loads(m.get("text") or "{}")
            except ValueError:
                await conn.send({"type": "error", "code": "ws.bad_json", "message": "invalid JSON"})
                continue
            if not isinstance(msg, dict):
                await conn.send({"type": "error", "code": "ws.bad_json", "message": "a message must be a JSON object"})
                continue
            await dispatch(conn, msg)
    except WebSocketDisconnect:
        pass
    finally:
        if user_key:
            _release(_OPEN_BY_USER, user_key)
        _release(_OPEN_BY_IP, peer)
        turns.drop_conn(conn)
        conn.leave()
        if conn.sess is not None and conn.sess.ephemeral:
            # SPEC §713: the session outlives the socket by EPHEMERAL_TTL_S (a network drop can be resumed); `last` counts from now
            conn.sess.last = time.time()
        await _approvals_viewer_changed(conn)


async def dispatch(conn: Conn, msg: dict) -> None:
    t = msg.get("type")
    turn_id = str(msg.get("turn_id") or "")
    if lifecycle.draining() and t in ("text", "audio_start", "audio_end"):
        # SPEC §217: a new turn would die with the process. uvicorn closes the
        # sockets with 1012 at SIGTERM; one that races in gets the same code,
        # and the client reconnects (and re-sends) to the new container.
        await conn.send({"type": "error", "turn_id": turn_id, "code": "server.restarting",
                         "message": "the server is restarting: reconnect and retry"})
        await _close(conn.ws, 1012)
        return
    if conn.sess is not None and conn.sess.ephemeral and _ephemeral_refuses(t, msg):
        await conn.send({"type": "error", "turn_id": turn_id, "code": "ephemeral.unsupported",
                         "message": "a temporary chat does not support this"})
        return
    if t in ("text", "audio_end") and conn.p is not None:
        # SPEC §909: this socket never passes `require_principal`, so the per-person budget is counted here, one hit
        # per turn (a spoken turn costs a transcription and a model turn)
        try:
            ratelimit.check("voice", conn.p.user_id)
        except ApiError as e:
            if t == "audio_end":
                conn.audio = None
                conn.stop_partials()
            await conn.send({"type": "error", "turn_id": turn_id, "code": e.code, "message": e.message})
            return
    if t == "ping":
        await conn.send({"type": "pong"})
    elif t == "context":
        # SPEC §189.30: a pill profile belongs to the context message that names it
        pill_profiles.merge_context(conn.context, msg)
    elif t == "text":
        cid = str(msg.get("conversation_id") or "")
        if conn.p is not None and turns.seen(cid, turn_id, conn.p.user_id):
            # SPEC §16.8.1: a re-sent message the server already has is never
            # answered twice: the sender attaches to it (or reloads it)
            log.info("text %s already received: attach instead of a new turn", turn_id[:40])
            conn.take_image(turn_id)
            conn.take_files(turn_id)
            _switch_conversation(conn, msg)
            await _attach(conn, cid)
            return
        t0 = time.perf_counter()
        text = str(msg.get("text") or "")
        if isinstance(msg.get("secret_card_id"), str) and conn.p is not None:
            # The outcome of a secure setup card: the text is BUILT HERE from the card row; the client only names
            # the card (it cannot assert «connected»), and the person must own it.
            try:
                text = secret_card.note_text(secret_card.require_person(conn.p), msg["secret_card_id"]) or text
            except ApiError:
                pass
        img = conn.take_image(turn_id)
        files = conn.take_files(turn_id)
        _switch_conversation(conn, msg)
        parent = str(msg["parent_id"]) if msg.get("parent_id") else None
        model = _turn_model(msg)
        agent = _turn_agent(msg)
        # SPEC §22: answer to a question card (the server rewrites the text from it)
        answer = msg.get("ask_answer") if isinstance(msg.get("ask_answer"), dict) else None
        mode = _turn_mode(msg)
        image_model = _turn_image_model(msg)
        # SPEC §17.7: the Agent Studio's test chat sends the unsaved agent
        draft = msg.get("agent_draft") if isinstance(msg.get("agent_draft"), dict) else None
        thinking, reasoning_level = _turn_thinking(msg)
        shared = share_mod.mark(msg.get("share"))
        reply = str(msg["reply_to"])[:64] if isinstance(msg.get("reply_to"), str) else None
        if conn.p is not None:
            suspended.discard(suspended.scope_of(conn.p), turn_id, cid or None)   # SPEC §219: a re-send supersedes it
        conn.start(turn_id, lambda run: conn.run_text_turn(run, turn_id, text, t0, image=img,
                                                           files=files, parent_id=parent,
                                                           model=model, agent_id=agent,
                                                           ask_answer=answer, mode=mode,
                                                           image_model=image_model, agent_draft=draft, thinking=thinking,
                                                           reasoning_level=reasoning_level,
                                                           share=shared, reply_to=reply, style=msg.get("style")),
                   user_text=text)
    elif t == "greet":
        await _greet(conn, msg, turn_id)
    elif t == "audio_start":
        conn.cancel_turn()          # parlare sopra ERI = barge-in implicito
        conn.drop_early()
        conn.audio, conn.audio_turn = bytearray(), turn_id
        conn.dec = None                    # a new utterance: a fresh Opus decoder (low-data profile, spec 1004)
        conn.shadow = (voice_metrics.Shadow(list(conn.sess.device_tools) if conn.sess else ())
                       if voice_metrics.shadow_enabled() else None)
        if conn.p is not None and conn.sess is not None:
            warmcache.warm(conn.p, conn.sess, lambda: orchestrator._exec_tool)   # SPEC §224: refresh if expired
        conn.start_partials(turn_id)
    elif t == "audio_pause":
        # SPEC §161: the user paused; transcribe now (and hint the endpoint)
        conn.start_early(turn_id)
    elif t == "audio_resume":
        conn.drop_early(turn_id)    # they went on talking: that transcript is stale
        if conn.audio is not None and conn.audio_turn == turn_id and conn.live is None:
            conn.start_partials(turn_id)
    elif t == "played":
        await _played(conn, turn_id, msg)
    elif t == "first_audio":
        await _first_audio(conn, turn_id, msg)
    elif t == "audio_end":
        audio, conn.audio = conn.audio, None
        stopping = conn.stop_partials()
        if audio is None:
            conn.drop_early()
            await conn.send({"type": "error", "turn_id": turn_id, "code": "audio.no_start",
                             "message": "audio_end without audio_start"})
            return
        early = conn.take_early(turn_id, bytes(audio))
        t0 = time.perf_counter()
        img = conn.take_image(turn_id)
        files = conn.take_files(turn_id)
        _switch_conversation(conn, msg)
        parent = str(msg["parent_id"]) if msg.get("parent_id") else None
        model = _turn_model(msg)
        agent = _turn_agent(msg)
        thinking, reasoning_level = _turn_thinking(msg)
        shadow, conn.shadow = conn.shadow, None
        # the phone's speaker check on this turn (absent on older clients = unknown)
        speaker = str(msg.get("speaker") or "").strip().lower()
        speaker = speaker if speaker in ("user", "other") else "unknown"

        async def _voice(run: turns.TurnRun):
            if stopping is not None:
                await stopping          # no partial after the final (SPEC §91)
            ts = time.perf_counter()
            text = None
            if early is not None:
                # SPEC §161: transcribed at the pause, only silence since then
                try:
                    text = await early[2]
                    run.early_stt_ms = round((ts - early[3]) * 1000)
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001 — the normal path below decides
                    log.info("early transcript failed (%s): transcribing again", type(e).__name__)
                if text is not None and not text.strip():
                    # SPEC §174: an empty early transcript (Whisper's line on
                    # silence, discarded) never ends the turn: the whole audio
                    # is transcribed fresh
                    text = None
                    run.early_stt_ms = None
            if text is None:
                text = await llm.transcribe_speech(pcm_to_wav(bytes(audio)), "turn.wav", default_lang(), "audio/wav",
                                                   person=spaces.person(conn.p) if conn.p is not None else None)
                if conn.p is not None:
                    # SPEC §41.3: the phone's own cue heard as the user's words
                    text = earcons.strip_cue_echo(conn.p, text)
            stt_ms = round((time.perf_counter() - ts) * 1000)
            run.user_text = text
            await run.emit({"type": "transcript", "turn_id": turn_id, "text": text, "final": True})
            await _voice_extras(conn, run, text, bytes(audio), shadow, t0)
            run.voice["speaker"] = speaker
            if not text.strip() and img is None and not files:
                await run.emit({"type": "done", "turn_id": turn_id, "expect_followup": False,
                                "timings": {"stt": stt_ms, "total": stt_ms}, "empty": True})
                return
            await conn.run_text_turn(run, turn_id, text, t0, stt_ms, image=img, files=files,
                                     parent_id=parent, model=model, agent_id=agent, thinking=thinking,
                                     reasoning_level=reasoning_level, style=msg.get("style"))
        conn.start(turn_id, _voice)
    elif t == "action_result":
        run = conn.run
        if run is not None and str(msg.get("id", "")) in run.acted:
            log.info("action_result %s gia' gestito: ignorato", str(msg.get("id", ""))[:40])
            return
        if run is None or run.pending is None or run.finished:
            # SPEC §219 (flag): a suspension written before a restart (or a kill -9)
            # is claimed once and resumed here, on this socket
            # only on a socket with no live turn (a running one is never cancelled by a
            # late answer) and of a client whose turns outlive the socket (never voice)
            if (conn.p is not None and conn.sess is not None and (run is None or run.finished)
                    and conn.client in turns.BACKGROUND_CLIENTS):
                got = suspended.claim(conn.p, str(msg.get("id", "")), conn.conversation_id)
                if got is not None:
                    lifecycle.bump("suspended_resumed")
                    conn.start(got.turn_id, lambda r: conn.resume_persisted(r, got.record, msg),
                               user_text=str(got.record.get("user_compact") or ""))
                    return
            # SPEC §217: the gate for persisting suspended turns (design 2026-11-15)
            lifecycle.bump("action_result_without_pending")
            await conn.send({"type": "error", "turn_id": conn.turn_id, "code": "action.unexpected",
                             "message": "no pending device action"})
            return
        # B9: a phone that sends the same result twice (retry after a slow
        # network) must not start a second resume: it would get a 409 and
        # mark a turn that is going fine as failed.
        aid = str(msg.get("id", ""))
        st = getattr(run.sess or conn.sess, "pending", None)
        if aid in run.acting or (st is not None and (aid not in st.awaiting or aid in st.results)):
            log.info("action_result %s duplicato o inatteso: ignorato (turno %s)", aid[:40], run.turn_id)
            return
        run.acting.add(aid)
        conn.turn_task = run.task = asyncio.create_task(
            conn.guard(run, lambda r: conn.resume_with(r, msg)))
    elif t == "attach":
        await _attach(conn, str(msg.get("conversation_id") or ""))
        await _replay_approvals(conn, str(msg.get("conversation_id") or "") or None)
    elif t == "view":
        # SPEC §26.3: what the client shows. `visible:false` (app in
        # background, screen left) or another conversation: approvals shown
        # here go to the phone as a push.
        before, was_viewing = conn.conversation_id, conn.viewing
        conn.viewing = bool(msg.get("visible", True))
        if "conversation_id" in msg:
            cid = msg.get("conversation_id")
            conn.conversation_id = str(cid) if cid else None
        log.info("view: visible=%s conversation=%s (was visible=%s conversation=%s)", conn.viewing,
                 (conn.conversation_id or "-")[:8], was_viewing, (before or "-")[:8])
        await _approvals_viewer_changed(conn)
        # Back on screen (also on the SAME conversation): a request asked while the client
        # was away went to the phone as a push and its card never reached this chat
        # (2026-12-11: the card showed only after the next send).
        if conn.viewing and conn.conversation_id and (conn.conversation_id != before or not was_viewing):
            await _replay_approvals(conn)
    elif t == "cancel":
        if conn.audio is not None and (not turn_id or turn_id == conn.audio_turn):
            # voice turn discarded by the phone before `audio_end` (noise
            # only, see SpeechEvidence): the collected audio is no longer needed
            conn.audio = None
            conn.stop_partials()
            conn.drop_early()
        # SPEC §109: «Ferma» on a long job's subtask stops the whole job (first:
        # the job must know before its turn is cancelled)
        stopped_job = longjob.cancel_from(conn, str(turn_id or ""))
        was = conn.cancel_turn() or stopped_job
        if not was:
            # SPEC §76.5: «Ferma» on a live Deep Search this chat is showing
            from .. import research_live
            was = research_live.cancel_from(conn, str(turn_id or ""))
        await conn.wait_stopped()
        conn._interrupt_note()
        run = conn.run
        if run is not None:
            sess = run.sess or conn.sess
            if sess:
                if sess.pending is not None:
                    suspended.discard(suspended.scope_of(sess.pending.ctx.principal), sess.pending.turn_id)
                sess.pending = None
            if run.pending is not None:         # suspended on a device action: nothing to cancel
                await desktops.cancel_run(run)  # ... except what the person's computer still holds
                run.pending = None
                await turns.finish(run, "error", "cancelled")
        elif conn.sess:
            if conn.sess.pending is not None:
                suspended.discard(suspended.scope_of(conn.sess.pending.ctx.principal), conn.sess.pending.turn_id)
            conn.sess.pending = None
        await conn.send({"type": "done", "turn_id": turn_id or conn.turn_id,
                         "expect_followup": False, "cancelled": was, "timings": {}})
    elif t == "screenshot":
        # P3: validated immediately (structured error if it fails) and kept in
        # memory until the `text`/`audio_end` of the same turn. Never on disk.
        conn.image = None
        try:
            # in a thread: the Pillow downscale costs CPU and must not
            # block the loop (the order holds: the next message is read afterwards)
            img = await asyncio.to_thread(vision.from_b64, str(msg.get("data_b64") or ""),
                                          msg.get("mime"), msg.get("source"))
        except ApiError as e:
            await conn.send({"type": "error", "turn_id": turn_id, "code": e.code,
                             "message": e.message})
            return
        conn.image = (turn_id, img)
    elif t in ("file", "file_start", "file_chunk", "file_end"):
        await _file_message(conn, t, turn_id, msg)
    elif t == "end_session" and conn.sess is not None and conn.sess.ephemeral:
        # SPEC §713: «End» on a temporary chat: nothing is kept, not even for a resume
        orchestrator.drop_session(conn.sess.id)
        await conn.send({"type": "session_ended", "memory_queued": False})
    elif t == "end_session":
        # P9: «Nuova conversazione» -> the end-of-conversation memory starts
        # immediately instead of waiting for inactivity.
        queued = False
        if conn.sess and conn.p:
            queued = memory_end.end_session(conn.sess.id, conn.p.user_id, conn.p.token_name, "app")
            conn.sess.history = []      # what comes next is another conversation
            conn.sess.summary, conn.sess.summary_cid = "", None
            conn.sess.conversation_id, conn.sess.conversation_new = None, False
        conn.conversation_id = None
        await conn.send({"type": "session_ended", "memory_queued": queued})
    elif t == "hello":
        await conn.send({"type": "error", "code": "ws.hello_twice", "message": "already greeted"})
    else:
        await conn.send({"type": "error", "turn_id": turn_id, "code": "ws.unknown_type",
                         "message": f"unknown message type {t!r}"})


_EPHEMERAL_NO = ("attach",)
_EPHEMERAL_NO_KEYS = ("conversation_id", "agent_draft", "reply_to", "share")


def _greeting_line(conn: Conn, msg: dict) -> Optional[str]:
    """The opening line of a call for this person (None = say nothing): their `call_greeting` style or own phrase."""
    from .. import call_greeting  # function-local: the import-cycle ratchet
    hour = msg.get("hour")
    line = call_greeting.line_for(conn.p, hour if isinstance(hour, int) and not isinstance(hour, bool) else None)
    if conn.call_reason:                    # the assistant called: it says why, whatever the greeting style
        return f"{line or ''} {conn.call_reason}".strip()
    return line


async def _greet(conn: Conn, msg: dict, turn_id: str) -> None:
    """`greet`: the client opened a voice call and asks for the spoken opening. Answered like a turn (`audio_start`,
    voice frames, `audio_end`, `done`), so every client plays it with the code it has; the line is not stored in any
    conversation. A second `greet` on the same connection, an ephemeral chat, or a style of `off` gets a bare `done`
    (nothing to play), which the client takes as «ready to listen»."""
    assert conn.p is not None
    line = None
    if not conn.greeted and conn.sess is not None and not conn.sess.ephemeral and conn.tts:
        try:
            line = _greeting_line(conn, msg)
        except Exception:  # noqa: BLE001 — a greeting must never break the call
            log.exception("greeting not built")
    conn.greeted = True

    async def run_greeting(run: "turns.TurnRun") -> None:
        t0 = time.perf_counter()
        if line:
            sp = Speaker(run, turn_id, t0, run.conn is not None)
            conn.speaker = run.speaker = sp
            sp.feed(line)
            await run.emit({"type": "text_done", "turn_id": turn_id, "text": line})
            await sp.finish()
        await run.emit({"type": "done", "turn_id": turn_id, "expect_followup": False, "greeting": bool(line),
                        "timings": {"total": round((time.perf_counter() - t0) * 1000)}})

    conn.start(turn_id, run_greeting)


def _ephemeral_refuses(t: Any, msg: dict) -> bool:
    if t == "text" and msg.get("mode") not in (None, "", "image", "deep_research"):
        return True
    """SPEC §713: what a temporary chat does not take: attaching to a stored conversation, and every key that names one."""
    if t in _EPHEMERAL_NO:
        return True
    return t == "text" and any(msg.get(k) for k in _EPHEMERAL_NO_KEYS)


async def _attach(conn: Conn, cid: str) -> None:
    """`attach {conversation_id}` (SPEC §16.8): re-attach to a turn still
    running for this user, or learn how the last one ended (`turn_state`)."""
    assert conn.p
    run = turns.running(cid)
    if run is not None and run.user_id == conn.p.user_id and run.person == spaces.person(conn.p):
        if run.conn is not None and run.conn is not conn:
            log.info("turn %s moves to a newer connection", run.turn_id)
        await conn.send(conn.attach(run))
        for ev in list(run.events):
            # a replayed step must not clear the text the snapshot just gave (SPEC §23)
            await conn.send({**ev, "replay": True} if ev.get("type") == "step" else ev)
        return
    try:
        await history.readable(cid, conn.p)
    except ApiError as e:
        await conn.send({"type": "error", "code": e.code, "message": e.message})
        return
    # attaching = showing that conversation (no push for it while on screen)
    conn.conversation_id = cid
    await conn.send(turns.state(cid) if run is None else
                    {"type": "turn_state", "conversation_id": cid, "status": "none"})


def _turn_model(msg: dict) -> Optional[str]:
    """Optional `model` of a `text`/`audio_end` (e.g. the chat app's "Reason"
    toggle). Same rule as REST: honoured only if in `models_allowed`
    (`orchestrator._pick_model`), otherwise the router decides."""
    m = msg.get("model")
    return str(m)[:64] if isinstance(m, str) and m.strip() else None


def _turn_mode(msg: dict) -> Optional[str]:
    """Optional `mode` of a `text` (SPEC §29.1): `"deep_research"` = the chat
    composer's «Deep Search» toggle. Unknown values are ignored."""
    m = msg.get("mode")
    return m if m in ("deep_research", "image") else None


def _turn_image_model(msg: dict) -> Optional[str]:
    """Optional `image_model` of a `text` in `mode: "image"` (SPEC §712): the alias the person chose
    in the composer. Only a hint: `generate_image` accepts it only if it is in the installation's list."""
    m = msg.get("image_model")
    return m.strip()[:120] if isinstance(m, str) and m.strip() else None


def _turn_agent(msg: dict) -> Optional[str]:
    """Optional `agent_id` of a `text`/`audio_end` (SPEC §17): overrides the
    conversation's agent for this turn; "none" = plain ERI."""
    a = msg.get("agent_id")
    return str(a)[:64] if isinstance(a, str) else None


def _turn_thinking(msg: dict) -> tuple:
    """Optional `thinking` (bool) and `reasoning_level` (str) of a `text`/`audio_end`
    (SPEC §37.3.1). Returns (thinking, level) tuple; invalid values are None."""
    from ..model_registry import LEVEL_RX
    thinking = msg.get("thinking")
    thinking = thinking if isinstance(thinking, bool) else None
    level = msg.get("reasoning_level")
    level = level.strip().lower() if isinstance(level, str) else ""
    return thinking, (level if LEVEL_RX.match(level) else None)


_REPLAYS: "set[asyncio.Task]" = set()


def _switch_conversation(conn: Conn, msg: dict) -> None:
    """A turn may name the conversation it continues (the chat app switching
    chat on the same connection). Ownership is checked by the turn itself."""
    cid = msg.get("conversation_id")
    if cid:
        changed = conn.conversation_id != str(cid)
        was_viewing = conn.viewing
        conn.conversation_id = str(cid)
        conn.viewing = True
        if changed and conn.shown_approvals:
            asyncio.create_task(_approvals_viewer_changed(conn))
        if not was_viewing:
            # a send brings the client back on screen: cards pushed while it was away come to the chat
            t = asyncio.create_task(_replay_approvals(conn))
            _REPLAYS.add(t)                    # kept: a bare task may be collected before it runs
            t.add_done_callback(_REPLAYS.discard)


async def _replay_approvals(conn: Conn, cid: Optional[str] = None) -> None:
    from .. import approvals
    try:
        await approvals.replay_pending(conn, cid)
    except Exception:  # noqa: BLE001 — never break the socket for this
        log.exception("approvals: replay failed")


async def _approvals_viewer_changed(conn: Conn) -> None:
    from .. import approvals
    try:
        await approvals.viewer_changed(conn)
    except Exception:  # noqa: BLE001
        log.exception("approvals: deferred push failed")


async def _close(ws: WebSocket, code: int) -> None:
    try:
        await ws.close(code=code)
    except Exception:  # noqa: BLE001
        pass


async def _file_message(conn: Conn, t: str, turn_id: str, msg: dict) -> None:
    """Share with ERI on the WebSocket. A small file in one go:
    `file {turn_id, name, mime, data_b64}`; a large one in pieces:
    `file_start {turn_id, name, mime, size}` → `file_chunk {turn_id, data_b64}`
    (≤ 1 MB decoded each) → `file_end {turn_id}`. Always BEFORE
    `text`/`audio_end` of the same turn. No reply on
    success; structured `file.*` errors. Memory only, never disk."""
    try:
        if t == "file":
            if len(conn.files) >= attachments.max_count():
                raise ApiError(413, "file.too_many", "too many files for this turn")
            att = await asyncio.to_thread(attachments.from_b64, str(msg.get("data_b64") or ""),
                                          msg.get("name"), msg.get("mime"))
            conn.files.append((turn_id, att))
        elif t == "file_start":
            if len(conn.files) >= attachments.max_count():
                raise ApiError(413, "file.too_many", "too many files for this turn")
            size = msg.get("size")
            conn.upload = attachments.Upload(turn_id, str(msg.get("name") or ""),
                                             str(msg.get("mime") or ""),
                                             int(size) if isinstance(size, (int, float)) else None)
        elif t == "file_chunk":
            if conn.upload is None or (turn_id and conn.upload.turn_id != turn_id):
                raise ApiError(409, "file.no_start", "file_chunk without file_start")
            conn.upload.add_b64(str(msg.get("data_b64") or ""))
        else:  # file_end
            up, conn.upload = conn.upload, None
            if up is None or (turn_id and up.turn_id != turn_id):
                raise ApiError(409, "file.no_start", "file_end without file_start")
            conn.files.append((up.turn_id, await asyncio.to_thread(up.finish)))
    except ApiError as e:
        if t in ("file_start", "file_chunk"):
            conn.upload = None          # one bad piece invalidates the whole file
        await conn.send({"type": "error", "turn_id": turn_id, "code": e.code, "message": e.message})
